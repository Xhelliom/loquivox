"""
Active listening: is this sentence, heard by the open microphone, meant for us?

Everything here stays on the machine — this is what decides whether anything is
sent to the cloud at all. Two judges, measured by ``tests/bench_listen.py``:

- a small local model (``[companion] listen_model``, a GGUF file) served by the
  system's own ``llama-server`` on 127.0.0.1, started with the mode and stopped
  with it;
- French wording rules, when no model is set or it cannot run.

The sentence and the exchange are never printed.
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import atexit
import json
import math
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import unicodedata
import urllib.request
from typing import Optional, Tuple

#: probability of "A" (meant for the assistant) the model must reach
THRESHOLD: float = 0.8
TIMEOUT: float = 5.0

_PROMPT = (
    "Classe la phrase entendue par un micro de bureau. Réponds A ou B.\n"
    "A : une demande à un assistant vocal (question de savoir, heure, météo, rappel, texte "
    "à écrire ou traduire, fichier, projet, carte, calcul).\n"
    "B : tout le reste : parole à un collègue ou un proche, repas, objets à passer, "
    "commentaire, exclamation, salutation, téléphone.\n")

# ------------------------------------------------------------------ rules
# Matched on lower-case text without accents.
_PERSON = re.compile(   # someone else is being talked to, or the sentence is about one
    r"\b(cheri|cherie|maman|papa|les enfants|vous|nous|on|elle|il m|il a)\b|"
    r"\b(salut|bonjour|merci|allo|au revoir|bonne (journee|soiree))\b")
_VOCATIVE = re.compile(r"^(?!(est|qu|dis|ecris|peux)\b)[A-Z][a-zé]+, |, [A-Z][a-zé]+ ?[?!.]*$")
_ASK = re.compile(   # a request or a question a desk assistant can take
    r"^(non,? )?(et )?(dis|donne|montre|ecris|envoie|cherche|trouve|lance|ouvre|ferme|ajoute|"
    r"note|retiens|rappelle|resume|traduis|explique|relis|lis|mets|marque|arrete|compare|"
    r"calcule|corrige|reformule|redige)(s)?\b(?! de )|"
    r"\b(peux[- ]tu|tu (peux|pourrais)|pourrais[- ]tu|j'aimerais que tu|j'ai besoin d)|"
    r"^(non,? )?(quel|quelle|quels|quelles|combien|comment|pourquoi|qu'est|c'est quoi|"
    r"est-ce que (la|le|les|je|tu peux)|ou (en )?(est|sont)|qui )|"
    r"\b(ca|cela) (fait|veut dire)\b|\bplus (court|long|simple)\b|^tu m'entends")
_OBJECT = re.compile(r"\b(sel|cafe|fenetre|telephone|telecommande|porte|cles|gateau|linge)\b")
_FOLLOW = re.compile(r"^(et|qui|non|plutot|il faudra|elle|envoie|relis)\b")


def _plain(text: str) -> str:
    return unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode().strip()


def rules(text: str, last: str = "") -> Tuple[bool, str]:
    plain = _plain(text)
    if len(plain.split()) < 2:
        return False, "trop court"
    if last and _FOLLOW.match(plain) and (plain.endswith("?") or len(plain.split()) <= 6):
        return True, "continuité"
    if _VOCATIVE.search(text.strip()) or _PERSON.search(plain) or _OBJECT.search(plain):
        return False, "pour quelqu'un d'autre"
    if _ASK.search(plain):
        return True, "demande ou question"
    return False, "pas une demande"


# ------------------------------------------------------------- local model
_lock = threading.Lock()
_proc: Optional[subprocess.Popen] = None
_url = ""
_ready = False


def start(model: str) -> None:
    """Bring the local judge up (returns at once). Without a model file or
    ``llama-server``: one line, and the rules judge."""
    global _proc, _url, _ready
    stop()
    if not model:
        print("👂 Listening: judged by the wording rules (no local model set)")
        return
    model, binary = os.path.expanduser(model), shutil.which("llama-server")
    if not binary or not os.path.isfile(model):
        missing = "llama-server not found" if not binary else "model file not found"
        print(f"⚠️  Listening: {missing} — judged by the wording rules")
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # dies with us even when we are killed or leave by os._exit (no atexit then)
    leash = shutil.which("setpriv")
    with _lock:
        _proc = subprocess.Popen(
            ([leash, "--pdeathsig", "TERM"] if leash else []) + [binary, "-m", model, "--host", "127.0.0.1", "--port", str(port), "-c", "2048",
             "-ngl", "99"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)   # its log quotes prompts
        _url, _ready = f"http://127.0.0.1:{port}", False
    threading.Thread(target=_await_ready, args=(_proc,), daemon=True).start()


def stop() -> None:
    global _proc, _ready
    with _lock:
        proc, _proc, _ready = _proc, None, False
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()


atexit.register(stop)


def _open(path: str, body: Optional[dict] = None):
    # no proxy, whatever the environment says: the sentence stays on this machine
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(_url + path, data, {"Content-Type": "application/json"})
    with opener.open(request, timeout=TIMEOUT) as r:
        return json.load(r)


def _await_ready(proc) -> None:
    global _ready
    deadline = time.monotonic() + 180
    while proc is _proc and proc.poll() is None and time.monotonic() < deadline:
        try:
            _open("/health")
            _ready = True
            print("👂 Listening: local judge ready")
            return
        except OSError:
            time.sleep(0.5)
    if proc is _proc:
        print("⚠️  Listening: the local judge did not start — judged by the wording rules")
        stop()


def _ask(text: str, last: str) -> float:
    said = (f"Échange précédent avec l'assistant :\n{last}\n" if last else "") + f"Phrase : « {text} »"
    answer = _open("/v1/chat/completions", {
        "messages": [{"role": "system", "content": _PROMPT}, {"role": "user", "content": said}],
        "max_tokens": 1, "temperature": 0, "logprobs": True, "top_logprobs": 20,
        "cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False}})
    top = answer["choices"][0]["logprobs"]["content"][0]["top_logprobs"]
    p = {"A": 0.0, "B": 0.0}
    for t in top:
        key = t["token"].strip()
        if key in p:
            p[key] += math.exp(t["logprob"])
    return p["A"] / (p["A"] + p["B"]) if p["A"] + p["B"] else 0.0


def judge(text: str, last: str = "") -> Tuple[bool, str]:
    """(meant for the assistant?, a reason that never quotes the sentence)."""
    from loquivox.services.talk import user_said_stop
    if not text.strip() or user_said_stop(text):
        return False, "rien ou phrase d'arrêt"
    if _proc is None:
        return rules(text, last)
    if not _ready:
        return False, "juge en chargement"
    try:
        score = _ask(text, last)
    except Exception as e:
        return False, f"juge en erreur ({type(e).__name__})"
    return score >= THRESHOLD, f"modèle {score:.2f}"


if __name__ == "__main__":
    assert rules("Quelle heure est-il ?")[0] and not rules("Paul, tu peux fermer la fenêtre ?")[0]
    assert judge("", "")[0] is False
    print("✓ addressee")
