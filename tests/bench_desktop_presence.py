"""
The cursor through a whole task, on a real surface: a request of three gestures in
the text editor of a private niri, with the real agent loop, plugin, driver and
cursor. Only the model is scripted: no token.

    python tests/bench_desktop_presence.py --tools DIR --out DIR             # and a GIF (ffmpeg)
    python tests/bench_desktop_presence.py --out DIR --unknown               # the window's place cannot be told
    python tests/bench_desktop_presence.py --out DIR --src OTHER/src         # another version, to compare

The companion's bubble is on that screen too. It checks that the cursor never
leaves the screen from the first tool to the end but for a capture (``captures_ms``:
how long each time), that nothing of it is left afterwards (window, timer), that a
question brings none, and prints how long each gesture took (no recording meanwhile).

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
CAPTURE_MAX = 0.6   # s off the screen for one capture, on a loaded machine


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
            {**({} if name == "desktop_windows" else {"app": b.EDITOR}), **args,
             **({} if name in ("desktop_read", "desktop_windows") else
                                         {"user_doubt": "", "spoken_action": "geste"})})})
        return ""
    return complete


TASK = [("desktop_windows", {"for_action": True}), ("desktop_read", {"for_action": True}), ("desktop_click", {"row": 'button "Nouvel onglet"'}),
        ("desktop_type", {"text": "rendez-vous Noël à 14 h"}), ("desktop_keys", {"keys": ["ctrl", "a"]})]


class Recorder(stop.Recorder):
    """The windows and the bubble, small: more frames a second."""
    AREA = ("-g", "0,0 1920x800", "-s", "0.5")


def scenario(s, out: Path, report: dict, unknown: bool, rounds: int) -> None:
    from loquivox.services import desktop
    from loquivox.services.ai import AIService
    from loquivox.services.talk import TalkSession
    from loquivox.state import STATE
    cursor = desktop.make_cursor()
    b.offer()
    told = "for_action" in desktop.TOOLS["desktop_read"][3]
    steps = [(name, {k: v for k, v in args.items() if told or k != "for_action"}) for name, args in TASK]
    if unknown:
        desktop.window_origin = lambda *_a: (None, "not told, for this bench")
        gestures: list = []             # what is asked of the cursor: never a place in the window
        act = cursor.act
        cursor.act = lambda at, gesture, text, **kw: gestures.append(gesture) or act(at, gesture, text, **kw)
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

    def timed_show(*args, **kw):             # its share: the search of the window, then the flight
        began = time.monotonic()
        try:
            return show(*args, **kw)
        finally:
            times.setdefault(f"  pointer, {args[3]}", []).append(time.monotonic() - began)
    desktop.PILOT._show = timed_show

    def ask(thinking: float, steps=steps) -> None:
        STATE.talk_session = session = TalkSession(write=False)
        AIService.complete = staticmethod(scripted(steps, thinking))
        try:
            assert session.reply("ouvre un onglet, écris le rendez-vous et sélectionne-le").text == "C'est fait."
        finally:
            session.desks.close()

    # 1. the times, with nothing recorded
    for _ in range(rounds):
        ask(0.6)
        time.sleep(0.3)
    report["seconds"] = {k: {"median": round(statistics.median(v), 3), "all": [round(x, 3) for x in v]}
                         for k, v in times.items()}
    time.sleep(2.5)
    # 2. on screen from the first tool to the end; a question first, that shows nothing
    seen: list = []             # (time, visible) each time it changes
    over = threading.Event()

    def watch() -> None:
        while not over.wait(0.004):
            now = cursor._win is not None
            if not seen or seen[-1][1] != now:
                seen.append((time.monotonic(), now))
    threading.Thread(target=watch, daemon=True).start()
    if told:
        ask(0.3, [("desktop_read", {})])
        time.sleep(0.6)
        report["question_shows_nothing"] = not any(v for _t, v in seen)
    rec = Recorder(s, out / "frames")
    time.sleep(0.6)
    began = time.monotonic()
    ask(1.5)
    ended = time.monotonic()
    time.sleep(1.5)
    rec.close()
    shown = list(seen)
    # 3. the window's place searched for again before every call: a capture each time
    if told and not unknown:
        since = len(seen)

        def forgets(steps, thinking):
            plain = scripted(steps, thinking)

            def complete(messages, **k):
                if desktop.PILOT.task:
                    desktop.PILOT.task.placed = None
                return plain(messages, **k)
            return complete
        STATE.talk_session = session = TalkSession(write=False)
        AIService.complete = staticmethod(forgets(steps, 0.6))
        session.reply("encore")
        session.desks.close()
        time.sleep(1.5)
        later = seen[since:]
        report["recaptured_ms"] = [round(1000 * (y[0] - x[0])) for x, y in zip(later, later[1:]) if not x[1]]
    over.set()
    report["visible"] = [(round(t - began, 3), v) for t, v in shown]
    report["task_seconds"] = round(ended - began, 2)
    changes = [(t, v) for t, v in shown if began <= t]
    away = [after[0] - before[0] for before, after in zip(changes, changes[1:]) if not before[1]]
    report["captures_ms"] = [round(1000 * a) for a in away]
    report["unbroken"] = bool(changes) and max(away, default=0) < CAPTURE_MAX and changes[-1][0] > ended
    if unknown:
        report["pointed_at_nothing"] = set(gestures) == {"label"}
    report["nothing_left"] = cursor._win is None and cursor._timer == 0
    print(json.dumps(report, ensure_ascii=False))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path, default=ns.DEFAULT_TOOLS)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--unknown", action="store_true", help="the window's place cannot be told")
    ap.add_argument("--rounds", type=int, default=ROUNDS, help="for the times; 1 when only the GIF is wanted")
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
                          "--out", str(out), "--src", str(src), "--rounds", str(opts.rounds)] + ["--unknown"] * opts.unknown, tools, read_only, [out])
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
        from loquivox.ui.companion_bubble import CompanionBubble
        bubble = CompanionBubble()          # noqa: F841  (kept: the cursor leaves from it)
        from gi.repository import GLib, Gtk

        def work() -> None:
            try:
                with contextlib.suppress(BrokenPipeError):
                    scenario(s, out, report, opts.unknown, opts.rounds)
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
    return 0 if "error" not in report and all(report.get(k, True) for k in (
        "unbroken", "nothing_left", "question_shows_nothing", "pointed_at_nothing")) else 1


if __name__ == "__main__":
    sys.exit(main())
