"""
Desktop bench, where the pointer goes: tiles of one size under a gradient focus
ring, on a 3840×2160 private niri, with the real plugin, driver and cursor.

    python tests/bench_desktop_pointer.py --tools DIR --out DIR

No model and no token. niri gives no position for a tiled window, so the plugin
finds it in a capture: here two, then three, columns look alike. A picture of
each gesture is taken with the pointer down, before anything is sent.

Exit code: 0 the pointer was in the focused window every time, 1 not, 3 something
is missing.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import niri_session as ns  # noqa: E402

LAYOUT = """\
layout {{
  gaps 10
  default-column-width {{ proportion 0.5; }}
  focus-ring {{
    width 4
    active-gradient from="#ee87ca" to="#57cce5" angle=45 in="oklch longer hue" relative-to="workspace-view"
    inactive-color "#505050"
  }}
}}
window-rule {{
  geometry-corner-radius 20
  clip-to-geometry true
}}
include "noctalia.kdl"
"""
#: included after the layout, as the shell does: its plain colour replaces the gradient
THEME = """\
layout {
  focus-ring { active-color "#226296"; inactive-color "#f8f9fe"; }
}
"""
WIDTH = 1905        # two such tiles and three gaps of 10 fill the screen


class Session(ns.NiriSession):
    """With the shell's colours, a file the config includes."""

    def _start(self) -> None:
        self.run.mkdir(mode=0o700, parents=True)
        (self.run / "noctalia.kdl").write_text(THEME)
        super()._start()


def scenario(s, out: Path, report: list) -> None:
    from loquivox.services import desktop, interrupt
    pointed: dict = {}
    cursor = desktop.make_cursor()
    act = cursor.act

    def spy(point, gesture, text, **kw):
        pointed.update(point=point, gesture=gesture)
        return act(point, gesture, text, **kw)
    cursor.act = spy
    show = desktop.PILOT._show

    def shown(*a, **k):
        result = show(*a, **k)
        s.screenshot(out / f"{pointed['name']}.png")       # the pointer is down, nothing sent yet
        return result
    desktop.PILOT._show = shown

    def gesture(name: str, tool: str, args: dict, left: int) -> None:
        """``left``: where the focused tile starts on screen."""
        pointed.clear()
        pointed["name"] = name
        interrupt.spoke()
        interrupt.user_turn("vas-y")
        if tool == "desktop_click":
            tree = b.run_tool("desktop_read", {"app": args["app"]})
            args = {**args, "row": next(int(line[1:line.index("]")]) for line in tree.splitlines()
                                        if 'button "Nouvel onglet"' in line)}
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            b.run_tool(tool, args)
        line = next(l for l in log.getvalue().splitlines() if "🖱️" in l)
        x = pointed["point"][0]
        ok = pointed["gesture"] != "label" and left <= x < left + WIDTH
        report.append({"name": name, "point": pointed["point"], "journal": line, "ok": ok})
        print(f"{'✓' if ok else '✗'} {name:34} x={x:6.0f} in [{left}, {left + WIDTH})  {line}")

    def column(n: int) -> None:
        s.niri("action", "focus-column", str(n))
        time.sleep(1.0)

    time.sleep(1.0)
    gesture("2-columns-right", "desktop_focus", {"app": b.FILES}, 1925)
    column(1)
    gesture("2-columns-left", "desktop_click", {"app": b.EDITOR}, 10)
    s.spawn(sys.executable, str(b.DRAWING_APP))
    ns.wait_for(lambda: s.window(b.DRAWING), 40)
    time.sleep(2.0)
    s.niri("action", "move-column-to-last")               # Files is now the middle column
    column(1)
    column(2)                                              # the middle one, shown on the right
    gesture("3-columns-middle-on-the-right", "desktop_focus", {"app": b.FILES}, 1925)
    column(3)
    column(2)                                              # the same column, shown on the left
    gesture("3-columns-middle-on-the-left", "desktop_focus", {"app": b.FILES}, 10)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path, default=ns.DEFAULT_TOOLS)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dock", type=int, default=900, help="width of the dock over the windows, 0: none")
    ap.add_argument("--wallpaper", type=Path, help="a picture to stand behind the windows (copied to --out)")
    opts = ap.parse_args(argv)
    out, tools = opts.out.resolve(), opts.tools.resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix} if not Path(p).is_relative_to("/usr")]
        more = ["--dock", str(opts.dock)]
        if opts.wallpaper:                  # /home does not exist in there
            shutil.copy(opts.wallpaper, out / "wallpaper.jpg")
            more += ["--wallpaper", str(out / "wallpaper.jpg")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out), *more], tools, read_only, [out])
    ns.NIRI_CONFIG += LAYOUT
    report: list = []
    run = Path("/tmp/s0")

    with Session(run, "3840x2160") as s:
        shell = [sys.executable, str(ROOT / "tests" / "bench_desktop_shell.py"), "--dock", str(opts.dock)]
        s.spawn(*shell, *(["--wallpaper", str(opts.wallpaper)] if opts.wallpaper else []))
        time.sleep(3.0)
        for argv_, app in ((("gnome-text-editor",), b.EDITOR), (("nautilus",), b.FILES)):
            s.spawn(*argv_)
            if not ns.wait_for(lambda: s.window(app), 40):
                raise ns.SessionError(f"{app} did not open a window")
            time.sleep(2.0)
        b.CURSOR = True                     # drawn for real, below
        b.configure(s, (b.EDITOR, b.FILES))
        from loquivox.services import desktop
        from loquivox.ui.companion_cursor import CompanionCursor
        desktop.make_cursor = lambda cursor=CompanionCursor(): cursor
        import loquivox.state
        loquivox.state.STATE.talk_session = None
        from gi.repository import GLib, Gtk

        def work() -> None:
            try:
                scenario(s, out, report)
            finally:
                desktop.shutdown()
                GLib.idle_add(Gtk.main_quit)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        Gtk.main()
        worker.join()
    (out / "pointer.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if len(report) == 4 and all(r["ok"] for r in report) else 1


if __name__ == "__main__":
    sys.exit(main())
