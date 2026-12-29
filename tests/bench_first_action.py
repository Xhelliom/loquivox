"""
How long from the end of a spoken request to the first visible action: the REAL
Gemini Live (consult), the real agent loop and desktop plugin, in a private niri
(tests/niri_session.py), with a synthesized French voice as the microphone and
the pointer's real cost (never drawn). Costs tokens; needs GEMINI_API_KEY,
OPENAI_API_KEY, the agent's key, ``.[gemini]``, scipy and
tests/fetch_desktop_tools.sh.

    python tests/bench_first_action.py open [--runs 10] [--src DIR]
    python tests/bench_first_action.py app | composed | folder [--runs 10] [--audio DIR]
    python tests/bench_first_action.py files          # no model, no token

``--audio``: keep the synthesized sentences there and play the same ones again,
so that two versions hear the same signal.

``open``: « Ouvre Fichiers ». ``app``: « Ouvre l'application Fichiers ». ``composed``: the same, then something to do in it
(judged on the disk, and on how many windows were opened). ``folder``: « Crée le
dossier vacances » (the files plugin), judged on the disk; ``files``: its six
actions by hand in the private session (real trash, a real window for « open »).
``--src``: another
checkout's ``src``, to compare a version. Each run is a new Live session, Files
closed before it; a first run, not counted, warms the process up.

Times are from the last audible sample fed to the model: the function call, the
launch sent to niri, the window on screen, the end of the work.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]


def _arg(argv: list, name: str, default: str = "") -> str:
    return argv[argv.index(name) + 1] if name in argv else default


SRC = Path(_arg(sys.argv, "--src") or ROOT / "src").resolve()
sys.path[:0] = [str(SRC), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import niri_session as ns  # noqa: E402

sys.path.insert(0, str(SRC))        # bench_desktop put this checkout's back in front

ORDERS = {"open": "Ouvre Fichiers.",
          "app": "Ouvre l'application Fichiers.",
          "composed": "Ouvre Fichiers et crée un dossier Vacances dans Documents.",
          "folder": "Crée le dossier vacances."}


def outside(argv: list) -> None:
    from loquivox.secrets import load_secrets
    from loquivox.services.ai import AIService
    load_secrets()
    provider, model = AIService.agent_target()
    env = ns.sandbox_env(ns.DEFAULT_TOOLS)
    env.update({k: os.environ[k] for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                                           "GROQ_API_KEY") if os.environ.get(k)})
    env.update(LANG="fr_FR.UTF-8", BENCH_PROVIDER=provider, BENCH_MODEL=model)
    read_only = [ROOT, SRC, ns.DEFAULT_TOOLS] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                                                 if not Path(p).is_relative_to("/usr")]
    writable = []
    if "--audio" in argv:
        audio = Path(_arg(argv, "--audio")).resolve()
        audio.mkdir(parents=True, exist_ok=True)
        argv[argv.index("--audio") + 1] = str(audio)
        writable = [audio]
    ns.require(ns.DEFAULT_TOOLS)
    cmd = ns.sandbox_argv(read_only, writable) + [
        "--chdir", "/tmp", "--", sys.executable, str(Path(__file__).resolve()), *argv]
    os.execve("/usr/bin/bwrap", cmd, env)


def offer_files() -> bool:
    """The files tools beside the desktop's, when this ``src`` has them."""
    try:
        from loquivox.services import files, plugins
    except ImportError:
        return False
    for tool in files.TOOLS:
        plugins.register(files._plugin(tool))
    return True


def by_hand() -> None:
    """The six actions in the private session, past the model and the question."""
    import loquivox.config as config_module
    from loquivox import i18n
    from loquivox.services import files

    i18n.set_language("fr")
    with ns.NiriSession(Path("/tmp/s0")) as s:
        b.configure(s, (b.FILES,))
        config_module.CFG = replace(config_module.CFG, DESKTOP_MODE="except")   # the default
        docs = s.home / "Documents"
        docs.mkdir(exist_ok=True)
        (docs / "rapport.txt").write_text("un rapport")

        def do(planner, **args):
            began = time.monotonic()
            said = files._attempt(planner(args)[1])
            print(f"  {time.monotonic() - began:6.2f} s  {said}", flush=True)
            assert not said.startswith(files.FAILED), said

        do(files.plan_create, name="vacances")
        do(files.plan_copy, name="rapport", place="Documents", to="vacances")
        do(files.plan_rename, name="rapport", place="vacances", new_name="bilan")
        do(files.plan_move, name="bilan", place="vacances", to="Documents")
        do(files.plan_open, name="bilan", place="Documents")
        print("  windows:", [(w["app_id"], w["title"]) for w in s.windows()])
        do(files.plan_open, name="vacances")
        print("  windows:", [(w["app_id"], w["title"]) for w in s.windows()])
        do(files.plan_trash, name="bilan", place="Documents")
        listed = s.output("gio", "trash", "--list")
        print("  gio trash --list:", listed.strip())
        assert "bilan.txt" in listed
        s.output("gio", "trash", "--restore", listed.split()[0])
        assert (docs / "bilan.txt").read_text() == "un rapport", "not restored"
        print("✓ restored from the desktop's trash")


def inside(scenario: str, runs: int, audio: str) -> None:
    import numpy as np
    from openai import OpenAI
    from scipy.signal import resample_poly

    import loquivox
    import loquivox.config as config_module
    import loquivox.managers.chat as cm
    from loquivox import i18n
    from loquivox.services import desktop
    from loquivox.services.gemini_live import GeminiLive
    from loquivox.services.talk import TalkSession
    from loquivox.state import STATE

    assert Path(loquivox.__file__).is_relative_to(SRC), loquivox.__file__
    i18n.set_language("fr")
    cm.ChatManager.add_message = staticmethod(lambda *a, **k: None)
    cm.ChatManager.stream = staticmethod(lambda *a, **k: None)
    STATE.ai_agent_provider, STATE.ai_agent_model = os.environ["BENCH_PROVIDER"], os.environ["BENCH_MODEL"]
    kept = Path(audio) / f"{scenario}.pcm" if audio else None
    if kept and kept.exists():
        raw = kept.read_bytes()
    else:
        raw = OpenAI().audio.speech.create(
            model="gpt-4o-mini-tts", voice="alloy", input=ORDERS[scenario], response_format="pcm",
            instructions="Parle français d'une traite, sans aucune pause entre les mots.").read()
        if kept:
            kept.write_bytes(raw)
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    signal = resample_poly(pcm, 2, 3).astype(np.float32)
    signal = signal[:np.nonzero(np.abs(signal) > 0.015)[0][-1] + 1]     # no trailing silence
    block = 320
    b.CURSOR = True

    t: dict = {}
    real_niri = desktop.niri

    def niri(*args):
        if args[:2] == ("action", "spawn"):
            t.setdefault("launch", time.monotonic())
            t["launches"] = t.get("launches", 0) + 1
        return real_niri(*args)
    desktop.niri = niri

    rows = []
    with ns.NiriSession(Path("/tmp/s0")) as s:
        b.set_the_scene(s, b.Task("p", "", (), lambda s: False, []))
        b.configure(s, (b.FILES,))
        overrides = {"TALK_GEMINI_DELEGATION": "consult"}
        config_module.CFG = replace(config_module.CFG, **overrides)
        b.offer()
        offer_files()
        for run in range(runs + 1):
            t.clear()
            STATE.talk_session = session = TalkSession(write=False, instructions="Réponds en français.")
            talk = GeminiLive(session, voice="Leda")
            talk._thread = threading.Thread(target=talk._run, daemon=True)
            talk._thread.start()
            talk._ready.wait(20)
            assert talk.error is None, talk.error
            getattr(talk, "prepare", lambda: None)()
            real_handle = talk._handle
            said: list = []
            heard: list = []

            def handle(m, real_handle=real_handle):
                for c in getattr(getattr(m, "tool_call", None), "function_calls", None) or []:
                    t.setdefault("call", time.monotonic())
                    t.setdefault("names", []).append(c.name)
                sc = getattr(m, "server_content", None)
                text = getattr(getattr(sc, "output_transcription", None), "text", "")
                if text:
                    said.append(text)
                    if "done" in t:
                        t.setdefault("voice", time.monotonic())
                got = getattr(getattr(sc, "input_transcription", None), "text", "")
                if got:
                    heard.append(got)
                real_handle(m)
            talk._handle = handle
            stop, feed = threading.Event(), []

            def play(talk=talk, stop=stop):
                buf = bytearray(2048)
                while not stop.is_set():
                    talk._on_play(buf, 1024, None, None)
                    time.sleep(1024 / 24000)

            def mic(talk=talk, stop=stop, feed=feed):
                due = time.monotonic()
                while not stop.is_set():
                    due += block / 16000
                    time.sleep(max(0.0, due - time.monotonic()))
                    chunk = feed.pop(0) if feed else None
                    talk._on_audio((np.zeros(block, np.float32) if chunk is None else chunk)
                                   .reshape(-1, 1), block, None, None)
                    if chunk is not None and not feed:
                        t["eos"] = time.monotonic()

            real_call = talk._call

            def call(c, real_call=real_call):
                real_call(c)
                t["done"] = time.monotonic()
            talk._call = call

            def watch(stop=stop):
                while not stop.is_set():
                    if "folder" not in t and "eos" in t and (s.home / "vacances").is_dir():
                        t["folder"] = time.monotonic()
                    if "voice" not in t and "done" in t and t.get("voice_at", 0) > t["done"]:
                        t["voice"] = t["voice_at"]
                    if "window" not in t and "eos" in t and s.window(b.FILES):
                        t["window"] = time.monotonic()
                    time.sleep(0.05)

            for job in (play, mic, watch):
                threading.Thread(target=job, daemon=True).start()
            time.sleep(1.5)
            feed.extend(np.pad(signal, (0, (-len(signal)) % block)).reshape(-1, block))
            began, quiet = time.monotonic(), None
            while time.monotonic() - began < 150:
                talk.tick()
                talk.push_result()
                busy = feed or talk._working or not talk._quiet() or session.desks.coming()
                if busy:
                    quiet = None
                elif "done" in t:
                    quiet = quiet or time.monotonic()
                    if time.monotonic() - quiet > 6:
                        break
                elif said and time.monotonic() - began > 15:
                    break               # answered without doing anything
                time.sleep(0.05)
            row = {k: round(t[k] - t["eos"], 2) for k in ("call", "launch", "window", "folder", "done", "voice")
                   if k in t and "eos" in t}
            row.update(names=t.get("names", []), launches=t.get("launches", 0),
                       windows=len(s.windows()), made=(s.home / "vacances").is_dir() if scenario == "folder"
                       else any("acances" in k for k in b.docs(s)))
            print(f"--- run {run}{' (warm-up, not counted)' if not run else ''}: {row}", flush=True)
            print(f"    heard: {''.join(heard).strip()[:120]!r}")
            print(f"    voice: {''.join(said).strip()[:240]!r}", flush=True)
            if run:
                rows.append(row)
            stop.set()
            talk.close()
            session.desks.close()
            desktop.PILOT.end()
            desktop.PILOT.halted = ""
            for w in s.windows():
                os.kill(w["pid"], 15)
            ns.wait_for(lambda: not s.windows(), 15)
            for path in [*(s.home / "Documents").glob("*acances*"), *s.home.glob("vacances")]:
                path.rmdir()
            time.sleep(1)
        desktop.shutdown()
    print(f"\n=== {scenario}, {len(rows)} runs, src {SRC}")
    for key in ("call", "launch", "window", "folder", "done", "voice"):
        got = [r[key] for r in rows if key in r]
        if got:
            print(f"  speech → {key:7s} median {median(got):5.2f} s   min {min(got):5.2f}   "
                  f"max {max(got):5.2f}   ({len(got)}/{len(rows)})")
    if scenario in ("composed", "folder"):
        print(f"  folder made {sum(r['made'] for r in rows)}/{len(rows)}, launches per run "
              f"{[r['launches'] for r in rows]}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not ns.in_sandbox():
        outside(args)
    if args[:1] == ["files"]:
        by_hand()
        raise SystemExit
    inside(args[0] if args and not args[0].startswith("-") else "open",
           int(_arg(args, "--runs", "10")), _arg(args, "--audio"))
