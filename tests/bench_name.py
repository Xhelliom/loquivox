"""
False wakes and misses of ``[companion] name_anywhere``, on SYNTHETIC speech.

A Piper voice reads French sentences (from this repo's French documents, plus
traps that sound like the name) into the real listening chain: Presence's VAD,
Smart Turn, whisper.cpp, the name matcher. Everything is local. It is NOT a
measure of a real office (one synthetic voice, no distance, no overlap).

    python tests/bench_name.py                  # 1 h of audio without the name
    python tests/bench_name.py --hours 0.1      # quick
    python tests/bench_name.py --lang ""        # whisper's language detection
    python tests/bench_name.py --names Toto     # [companion] names (comma separated)

Needs piper, a French voice, whisper-cli and its ggml model (--voice, --model).
Exit 1 above 0.5 false wake per hour.
"""
from __future__ import annotations

import os
from pathlib import Path

REAL_HOME = Path.home()
import _hermetic  # noqa: F401,E402  (defaults, never the machine's config)

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import random  # noqa: E402
import re  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TRAPS = (
    "L'eau qui vole retombe toujours.", "Il est plutôt loquace ce matin.",
    "La boîte vocale est pleine.", "Le kiwi et la voix.", "Lucky Luke tire plus vite que son ombre.",
    "Le coq y voit clair.", "On loue qui voudra venir.", "La loupe qui vaut dix euros.",
    "Il y a une équivoque dans ta phrase.", "Le lobby vote la loi demain.",
    "Une locomotive passe sous le pont.", "C'est la logique qui veut ça.",
    "Il parle à voix basse dans le couloir.", "L'eau qui vaut de l'or, c'est celle du désert.",
    "Un lot qui vaut le coup.", "Tu as vu le colis qui vient d'arriver ?",
    # short names: « Toto », « Alex »
    "Il a mis son manteau tôt ce matin.", "Il est parti tout à l'heure, trop tôt.",
    "Alexandre arrive à midi.", "On va à l'exposition dimanche.",
)
WITH_NAME = (
    "Rappelle-moi ça demain, {n}.", "{n}, quelle heure est-il ?", "Dis {n}, tu m'entends ?",
    "{n}.", "Ajoute ça à la liste, {n}, s'il te plaît.", "Hé {n} !", "Tu en penses quoi, {n} ?",
    "Est-ce que {n} peut me lire le dernier message ?", "Note ça pour moi {n} avant la réunion.",
    "Bon, {n}, on reprend où on en était.",
)


def corpus(names: tuple) -> list:
    """French sentences of the repo, without any that says one of the names."""
    said = re.compile(r"\b(%s)\b|loqui" % "|".join(map(re.escape, names)), re.I)
    out = []
    for path in sorted((ROOT / "docs").rglob("*.md")):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = re.sub(r"\[([^\]]*)\]\([^)]*\)|[*`#>|_]", r"\1", line)
            for s in re.split(r"(?<=[.!?…])\s+", line):
                s = s.strip(" -")
                if (4 <= len(s.split()) <= 25 and not said.search(s) and "http" not in s
                        and re.search(r"\b(le|la|les|une|est|des|pas|pour)\b", s)):
                    out.append(s)
    return list(dict.fromkeys(out))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hours", type=float, default=1.0)
    ap.add_argument("--lang", default=None)
    ap.add_argument("--names", default="Loquivox")
    ap.add_argument("--voice", default=str(REAL_HOME / ".cache/loquivox/piper/fr_FR-siwis-medium.onnx"))
    ap.add_argument("--model", default=str(REAL_HOME / ".local/share/loquivox/models/ggml-base.bin"))
    args = ap.parse_args()

    from piper import PiperVoice, SynthesisConfig

    import loquivox.config as config_module
    from loquivox.handlers import companion
    from loquivox.services import presence, turn_detector
    from loquivox.transcription.util import to_mono_16k

    names = tuple(n.strip() for n in args.names.split(",") if n.strip())
    cfg = dataclasses.replace(config_module.CFG, COMPANION_NAME_ANYWHERE=True,
                              COMPANION_NAMES=names, WHISPERCPP_MODEL=args.model)
    if args.lang is not None:
        cfg = dataclasses.replace(cfg, WHISPER_LANGUAGE=args.lang)
    config_module.CFG = cfg
    turn_detector.MODEL_DIR = REAL_HOME / ".cache" / "loquivox"
    smart = turn_detector.get_turn_detector() is not None
    voice = PiperVoice.load(args.voice)
    rng = random.Random(0)
    noise = np.random.default_rng(0)

    class Silent:
        def predict(self, frame): return {}
        def reset(self): pass

    heard: list = []
    p = presence.Presence(lambda: None, model=Silent())
    p.on_utterance, p.keep_all = heard.append, lambda: True
    # utterances are judged here, in order, not on a thread
    presence.threading = type("Inline", (), {"Thread": staticmethod(
        lambda target, args=(), **_: type("T", (), {"start": lambda self: target(*args)})()),
        "Lock": __import__("threading").Lock})

    def play(text: str) -> tuple:
        """One sentence and its pause through the chain: (transcripts, seconds of audio, CPU-side wait)."""
        chunks = list(voice.synthesize(text, SynthesisConfig(length_scale=rng.choice((0.85, 1.0, 1.15)))))
        pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, np.int16) for c in chunks])
        speech = to_mono_16k(pcm.astype("float32") / 32768, chunks[0].sample_rate) * rng.uniform(0.4, 1.0)
        audio = np.concatenate([np.zeros(presence.RATE // 2), speech,
                                np.zeros(int(presence.RATE * rng.uniform(1.5, 3.0)))]).astype("float32")
        audio += noise.normal(0, 0.002, len(audio)).astype("float32")
        heard.clear()
        for i in range(0, len(audio) - presence.BLOCK + 1, presence.BLOCK):
            p._side(audio[i:i + presence.BLOCK])
        t0, texts = time.monotonic(), []
        for utt in heard:
            texts.append(companion._transcribe_locally(np.concatenate(utt)))
        return texts, len(audio) / presence.RATE, time.monotonic() - t0

    misses = []
    for name in names:
        for template in WITH_NAME:
            for _ in range(3):
                text = template.format(n=name)
                texts, _s, _w = play(text)
                if not any(map(companion.heard_name, texts)):
                    misses.append((text, texts))
    total = 3 * len(WITH_NAME) * len(names)

    # its own seed: the audio without a name is the same whatever the names
    rng.seed(1)
    noise = np.random.default_rng(1)
    sentences = corpus(names)
    rng.shuffle(sentences)
    sentences = list(TRAPS) * 3 + sentences
    seconds = wait = 0.0
    false, utterances, n = [], 0, 0
    while seconds < args.hours * 3600:
        text = sentences[n % len(sentences)]
        n += 1
        texts, s, w = play(text)
        seconds, wait, utterances = seconds + s, wait + w, utterances + len(texts)
        false += [(text, t) for t in texts if companion.heard_name(t)]
        if n % 200 == 0:
            print(f"… {seconds / 3600:.2f} h, {len(false)} false wake(s)", flush=True)

    rate = len(false) / (seconds / 3600)
    print(f"names {', '.join(names)}")
    print(f"synthetic voice, Smart Turn {'on' if smart else 'OFF'}, whisper {Path(args.model).name}, "
          f"language {cfg.WHISPER_LANGUAGE!r}")
    print(f"without the name: {seconds / 3600:.2f} h, {n} sentences ({min(n, len(sentences))} distinct), "
          f"{utterances} utterances, {wait / max(utterances, 1):.2f} s per transcription")
    trapped = sum(text in TRAPS for text, _got in false)
    print(f"false wakes: {len(false)} → {rate:.2f} per hour ({trapped} on the sound-alike traps, "
          f"{len(false) - trapped} on ordinary sentences)")
    for text, got in false:
        print(f"   ✗ {got!r} ← {text}")
    print(f"with the name: {total - len(misses)}/{total} woke")
    for text, got in misses:
        print(f"   ✗ missed {text!r} → {got}")
    return 1 if rate > 0.5 else 0


if __name__ == "__main__":
    sys.exit(main())
