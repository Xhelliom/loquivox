"""
The cursor through a whole task, on a real surface: a request of three gestures in
the text editor of a private niri, with the real agent loop, plugin, driver and
cursor. Only the model is scripted: no token.

    python tests/bench_desktop_presence.py --tools DIR --out DIR             # and a GIF (ffmpeg)
    python tests/bench_desktop_presence.py --out DIR --src OTHER/src         # another version, to compare

It checks that the cursor never leaves the screen from the first tool to the end,
that nothing of it is left afterwards (window, timer), and prints how long each
gesture took (no recording meanwhile).

Exit code: 0 all good, 1 not, 3 something is missing.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import bench_desktop_stop as stop  # noqa: E402
import niri_session as ns  # noqa: E402

ROUNDS = 4          # of three gestures, for the times


def scripted(steps, thinking: float):
    """A model that calls the tools in order, then answers. ``row``: found in the reading."""
    left = list(steps)

    def complete(messages, tool_calls_out=None, **_k):
        if tool_calls_out is None:
            return "OK"
        time.sleep(thinking)
        if not left:
            return "C'est fait."
        name, args = left.pop(0)
        if "row" in args:
            read = next(m["content"] for m in reversed(messages) if m.get("role") == "tool")
            args = {**args, "row": next(int(line[1:line.index("]")]) for line in read.splitlines()
                                        if line.startswith("[") and args["row"] in line)}
        tool_calls_out.append({"id": f"c{len(left)}", "name": name, "arguments": json.dumps(
            {"app": b.EDITOR, **args, **({} if name == "desktop_read" else
                                         {"user_doubt": "", "spoken_action": "geste"})})})
        return ""
    return complete


TASK = [("desktop_read", {}), ("desktop_click", {"row": 'button "Nouvel onglet"'}),
        ("desktop_type", {"text": "rendez-vous Noël à 14 h"}), ("desktop_keys", {"keys": ["ctrl", "a"]})]


class Recorder(stop.Recorder):
    """The editor's half of the screen alone: more frames a second."""
    AREA = ("-g", "0,0 960x640", "-s", "0.75")


def scenario(s, out: Path, report: dict) -> None:
    from loquivox.services import desktop
    from loquivox.services.ai import AIService
    from loquivox.services.talk import TalkSession
    from loquivox.state import STATE
    cursor = desktop.make_cursor()
    b.offer()
    times: dict = {}
    real = desktop.perform

    def timed(name, args):
        began = time.monotonic()
        result = real(name, args)
        times.setdefault(name, []).append(time.monotonic() - began)
        if result.startswith("ÉCHEC"):
            raise ns.SessionError(result)
        return result
    desktop.perform = timed
    show = desktop.PILOT._show

    def shown(*args, **kw):             # its share: the search of the window, then the flight
        began = time.monotonic()
        try:
            return show(*args, **kw)
        finally:
            times.setdefault(f"  pointer, {args[3]}", []).append(time.monotonic() - began)
    desktop.PILOT._show = shown

    def ask(thinking: float) -> None:
        STATE.talk_session = session = TalkSession(write=False)
        AIService.complete = staticmethod(scripted(TASK, thinking))
        try:
            assert session.reply("ouvre un onglet, écris le rendez-vous et sélectionne-le").text == "C'est fait."
        finally:
            session.desks.close()

    # 1. the times, with nothing recorded
    for _ in range(ROUNDS):
        ask(0.6)
        time.sleep(0.3)
    report["seconds"] = {k: {"median": round(statistics.median(v), 3), "all": [round(x, 3) for x in v]}
                         for k, v in times.items()}
    time.sleep(2.5)
    # 2. on screen from the first tool to the end
    seen: list = []             # (time, visible) each time it changes
    over = threading.Event()

    def watch() -> None:
        while not over.wait(0.004):
            now = cursor._win is not None
            if not seen or seen[-1][1] != now:
                seen.append((time.monotonic(), now))
    threading.Thread(target=watch, daemon=True).start()
    rec = Recorder(s, out / "frames")
    time.sleep(0.6)
    began = time.monotonic()
    ask(1.5)
    ended = time.monotonic()
    time.sleep(1.5)
    rec.close()
    over.set()
    report["visible"] = [(round(t - began, 3), v) for t, v in seen]
    report["task_seconds"] = round(ended - began, 2)
    changes = [v for t, v in seen if began <= t]
    report["unbroken"] = changes == [True, False] and seen[-1][0] > ended
    report["nothing_left"] = cursor._win is None and cursor._timer == 0
    print(json.dumps(report, ensure_ascii=False))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path, default=ns.DEFAULT_TOOLS)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--src", type=Path, default=ROOT / "src", help="the version to run")
    opts = ap.parse_args(argv)
    out, tools, src = opts.out.resolve(), opts.tools.resolve(), opts.src.resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT, src] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                                   if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out), "--src", str(src)], tools, read_only, [out])
    sys.path.insert(0, str(src))
    report: dict = {}
    with ns.NiriSession(Path("/tmp/s0")) as s:
        b.set_the_scene(s, b.TASKS[0])
        b.CURSOR = True
        b.configure(s, (b.EDITOR,))
        import loquivox.config as config_module
        from loquivox.i18n import set_language
        from loquivox.services import desktop
        from loquivox.ui.companion_cursor import CompanionCursor
        assert Path(desktop.__file__).is_relative_to(src), desktop.__file__
        set_language("fr")
        config_module.CFG = b.replace(config_module.CFG, DESKTOP_CONFIRM="never")
        desktop.make_cursor = lambda cursor=CompanionCursor(): cursor
        from gi.repository import GLib, Gtk

        def work() -> None:
            try:
                with contextlib.suppress(BrokenPipeError):
                    scenario(s, out, report)
            except BaseException as e:
                import traceback
                traceback.print_exc()
                report["error"] = f"{type(e).__name__}: {e}"
            finally:
                desktop.shutdown()
                GLib.idle_add(Gtk.main_quit)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        Gtk.main()
        worker.join()
    (out / "presence.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-i", str(out / "frames/frames.txt"),
                    "-vf", "fps=20,split[a][b];[a]palettegen[p];[b][p]paletteuse",
                    str(out / "curseur-tache.gif")], check=False)
    return 0 if "error" not in report and report.get("unbroken") and report.get("nothing_left") else 1


if __name__ == "__main__":
    sys.exit(main())
