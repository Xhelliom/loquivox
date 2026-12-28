"""
Manual bench of what is said while a task runs: the REAL Gemini Live (consult),
the real agent loop and desktop plugin, in a private niri (tests/niri_session.py),
with a synthesized French voice (OpenAI TTS) as the microphone. Prints a
timestamped transcript. Costs tokens; needs GEMINI_API_KEY, OPENAI_API_KEY, the
agent's key, ``.[gemini]`` and tests/fetch_desktop_tools.sh.

    python tests/bench_gemini_progress.py long|short|cut [--out DIR] [--openai]

``--openai``: gpt-live-1 with client delegation instead of Gemini.

``long`` a task of several steps, ``short`` one gesture (nothing but its result
should be said), ``cut`` the long one with the user speaking in the middle.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import niri_session as ns  # noqa: E402

ORDERS = {
    "long": "Dans Fichiers, crée un dossier Factures dans Documents. Ensuite, dans l'éditeur de "
            "texte, ajoute beurre à la fin de la liste de courses et enregistre.",
    "short": "Mets l'éditeur de texte au premier plan.",
}
ORDERS["cut"] = ORDERS["long"]
INTERJECTION = "Au fait, prends ton temps, rien ne presse."


def outside(argv: list) -> None:
    from loquivox.secrets import load_secrets
    from loquivox.services.ai import AIService
    load_secrets()
    provider, model = AIService.agent_target()
    env = ns.sandbox_env(ns.DEFAULT_TOOLS)
    env.update({k: os.environ[k] for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                                           "GROQ_API_KEY") if os.environ.get(k)})
    env.update(LANG="fr_FR.UTF-8", BENCH_PROVIDER=provider, BENCH_MODEL=model)
    writable = []
    if "--out" in argv:
        out = Path(argv[argv.index("--out") + 1]).resolve()
        out.mkdir(parents=True, exist_ok=True)
        argv[argv.index("--out") + 1] = str(out)
        writable = [out]
    read_only = [ROOT, ns.DEFAULT_TOOLS] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                                            if not Path(p).is_relative_to("/usr")]
    ns.require(ns.DEFAULT_TOOLS)
    cmd = ns.sandbox_argv(read_only, writable) + [
        "--chdir", "/tmp", "--", sys.executable, str(Path(__file__).resolve()), *argv]
    os.execve("/usr/bin/bwrap", cmd, env)


T0 = time.monotonic()


def log(*a):
    print(f"[{time.monotonic() - T0:6.1f} s]", *a, flush=True)


def inside(scenario: str, out: str, openai: bool = False) -> None:
    import numpy as np
    from openai import OpenAI
    from scipy.signal import resample_poly

    import loquivox.config as config_module
    import loquivox.managers.chat as cm
    from loquivox.services.gemini_live import GeminiLive
    from loquivox.services.talk import TalkSession
    from loquivox.state import STATE

    from loquivox import i18n
    i18n.set_language("fr")
    cm.ChatManager.add_message = staticmethod(lambda *a, **k: None)
    cm.ChatManager.stream = staticmethod(lambda *a, **k: None)
    STATE.ai_agent_provider, STATE.ai_agent_model = os.environ["BENCH_PROVIDER"], os.environ["BENCH_MODEL"]

    def tts(text):
        r = OpenAI().audio.speech.create(model="gpt-4o-mini-tts", voice="alloy",
                                         input=text, response_format="pcm")
        pcm = np.frombuffer(r.read(), dtype=np.int16).astype(np.float32) / 32768
        return pcm if openai else resample_poly(pcm, 2, 3).astype(np.float32)

    rate = 24000 if openai else 16000
    order, aside = tts(ORDERS[scenario]), tts(INTERJECTION) if scenario == "cut" else None
    with ns.NiriSession(Path("/tmp/s0")) as s:
        b.set_the_scene(s, b.Task("p", "", (b.FILES, b.EDITOR), lambda s: False, []))
        b.configure(s, (b.FILES, b.EDITOR))
        config_module.CFG = replace(config_module.CFG, TALK_GEMINI_DELEGATION="consult")
        b.offer()
        STATE.talk_session = session = TalkSession(write=False, instructions="Réponds en français.")
        if openai:
            from loquivox.services.live_talk import LiveTalk
            talk = LiveTalk(session, delegation="client")
        else:
            talk = GeminiLive(session, voice="Leda")
        talk._thread = threading.Thread(target=talk._run, daemon=True)
        talk._thread.start()
        talk._ready.wait(20)
        assert talk.error is None, talk.error
        log(f"session ouverte : {talk._model}, agent {os.environ['BENCH_MODEL']}")

        said: list = []                 # [début, texte] de chaque réplique
        real_handle = talk._handle

        def handle(m):
            sc = getattr(m, "server_content", None)
            text = getattr(getattr(sc, "output_transcription", None), "text", "")
            if text:
                if not said or said[-1][1] is None:
                    said[-1:] = [[time.monotonic() - T0, text]]
                else:
                    said[-1][1] += text
            real_handle(m)
            if sc is not None and (getattr(sc, "turn_complete", False) or getattr(sc, "interrupted", False)):
                if said and said[-1][1] is not None:
                    at, line = said[-1]
                    log(f"VOIX (depuis {at:.1f} s) : {line}"
                        + ("  [coupée]" if getattr(sc, "interrupted", False) else ""))
                    said.append([0, None])
        if openai:
            real_said = talk._on_assistant_said

            def on_said(text):
                said.append([time.monotonic() - T0, None])
                log("VOIX :", text)
                real_said(text)
            talk._on_assistant_said = on_said
            real_call = talk._consult
        else:
            talk._handle = handle
            real_call = talk._call

        def call(c):
            log("tâche confiée à l'agent")
            real_call(c)
            log("résultat de la tâche rendu à la voix")
        if openai:
            talk._consult = call
        else:
            talk._call = call

        from loquivox.services import desktop
        real_perform = desktop.perform

        def perform(name, args):
            began = time.monotonic()
            result = real_perform(name, args)
            log(f"geste {name} ({time.monotonic() - began:.1f} s)"
                + (" ÉCHEC" if result.startswith("FAILED") else ""))
            return result
        desktop.perform = perform

        stop, feed = threading.Event(), []

        def play():
            buf = bytearray(2048)
            while not stop.is_set():
                talk._on_play(buf, 1024, None, None)
                time.sleep(1024 / 24000)

        def mic():
            while not stop.is_set():
                time.sleep(rate / 50 / rate)
                chunk = feed.pop(0) if feed else np.zeros(rate // 50, np.float32)
                talk._on_audio(chunk.reshape(-1, 1), len(chunk), None, None)

        def say(signal, text):
            log("OPÉRATEUR :", text)
            block = rate // 50
            feed.extend(np.pad(signal, (0, (-len(signal)) % block)).reshape(-1, block))

        threading.Thread(target=play, daemon=True).start()
        threading.Thread(target=mic, daemon=True).start()
        time.sleep(2)
        say(order, ORDERS[scenario])
        began, done_at, interjected = time.monotonic(), None, False
        while time.monotonic() - began < 240:
            talk.tick()
            talk.push_result()          # as _talk_converse_server does
            talk.push_progress()
            if aside is not None and not interjected and session.narrator is not None \
                    and time.monotonic() - session.narrator.started > 7:
                interjected = True
                say(aside, INTERJECTION)
            busy = feed or talk._working or not talk._quiet() or session.desks.coming()
            done_at = None if busy or not said else done_at or time.monotonic()
            if done_at and time.monotonic() - done_at > 8:
                break
            time.sleep(0.05)
        if said and said[-1][1] is not None:
            log(f"VOIX (depuis {said[-1][0]:.1f} s) : {said[-1][1]}")
        log("documents à la fin :", b.docs(s))
        if out:
            s.screenshot(Path(out) / f"{scenario}.png")
        stop.set()
        talk.close()
        session.desks.close()
        desktop.shutdown()


if __name__ == "__main__":
    args = sys.argv[1:]
    if not ns.in_sandbox():
        outside(args)
    inside(args[0] if args else "long", args[args.index("--out") + 1] if "--out" in args else "",
           "--openai" in args)
