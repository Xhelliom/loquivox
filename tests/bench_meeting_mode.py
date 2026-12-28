"""
Meeting mode as a person sees it: the real panel, bubble and capture code in a
private niri, recorders that write zeros, a picture of each step.

    python tests/bench_meeting_mode.py --out DIR [--tools DIR]

It clicks the panel's own buttons (their « clicked » signal) and checks on the
pictures that the red dot is there while recorders run and at no other moment,
also above a full-screen window and after the panel's window was destroyed.
No microphone, no sound server: the sandbox has neither.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import niri_session as ns  # noqa: E402


def red(path: Path) -> int:
    """Pixels of the witness's dot, at the top of the screen."""
    import cairo
    import numpy as np
    image = cairo.ImageSurface.create_from_png(str(path))
    a = np.ndarray((image.get_height(), image.get_width(), 4), np.uint8, image.get_data(),
                   strides=(image.get_stride(), 4, 1))[:90, 600:1320].astype(int)
    return int(((a[..., 2] > 230) & (abs(a[..., 1] - 77) < 25) & (abs(a[..., 0] - 79) < 25)).sum())


def scenario(s, out: Path, report: dict) -> None:
    import test_meeting_mode as t
    from gi.repository import GLib, Gtk
    from loquivox.handlers import companion as comp, meeting as mm
    from loquivox.state import STATE
    from loquivox.ui.companion_bubble import CompanionBubble
    from loquivox.ui.meeting_panel import MeetingPanel

    def on_gtk(fn):
        box, there = [], threading.Event()
        GLib.idle_add(lambda: (box.append(fn()), there.set())[0] and False)
        assert there.wait(5)
        return box[0]

    def step(name: str) -> None:
        time.sleep(0.8)
        s.screenshot(out / f"{name}.png")
        report[name] = dict(red=red(out / f"{name}.png"), recorders=t.running(), state=STATE.meeting)

    def press(text: str) -> None:
        def walk(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label() == text:
                widget.clicked()
                return True
            return isinstance(widget, Gtk.Container) and any(walk(c) for c in widget.get_children())
        assert on_gtk(lambda: walk(panel._win)), text
        time.sleep(0.2)
        mode.settle()

    _m, c, _ = t.make()
    c.bubble = on_gtk(CompanionBubble)
    panel = MeetingPanel(lambda: mode.confirm(), lambda: mode.stop(), lambda: mode.resume())
    mode = mm._mode = mm.MeetingMode(panel, watch=False)
    mode.toggle()
    mode.settle()
    step("1-prevenir")
    press("Copier la phrase")
    press("Ils sont prévenus : enregistrer")
    step("2-enregistrement")
    full = on_gtk(lambda: Gtk.Window(title="visio"))
    on_gtk(lambda: (full.fullscreen(), full.show_all()))
    step("3-plein-ecran")
    on_gtk(lambda: (full.destroy(), panel._win.destroy()))
    time.sleep(1.2)
    step("4-fenetre-detruite-puis-remise")
    c.toggle_silence()
    step("5-touche-silence-refusee")
    mode.away("lock", True)
    mode.settle()
    step("6-pause-verrouillage")
    press("Reprendre")
    step("7-reprise")
    press("Terminer")
    step("8-terminee")
    want = {"2": 1, "3": 1, "4": 1, "5": 1, "7": 1}
    report["ok"] = all((v["red"] > 20) == (v["recorders"] == 2) == (k[0] in want)
                       and v["recorders"] in (0, 2) for k, v in report.items())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    opts = ap.parse_args()
    out, tools = opts.out.resolve(), (opts.tools or ns.DEFAULT_TOOLS).resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                              if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out)], tools, read_only, [out])
    report: dict = {}
    with ns.NiriSession(Path("/tmp/s0")) as s:
        os.environ.update(s.env)
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk
        Gtk.init([])
        from loquivox.i18n import set_language
        set_language("fr")

        def work() -> None:
            try:
                scenario(s, out, report)
            except BaseException:
                import traceback
                traceback.print_exc()
            finally:
                GLib.idle_add(Gtk.main_quit)
        threading.Thread(target=work, daemon=True).start()
        Gtk.main()
    print(json.dumps(report, indent=1))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
