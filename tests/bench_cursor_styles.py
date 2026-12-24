"""
The cursor styles on a real surface, and their pictures.

    python tests/bench_cursor_styles.py --render --out DIR      # one GIF per style + a board (ffmpeg)
    python tests/bench_cursor_styles.py --tools DIR --out DIR   # in a private niri

In the private niri, for every style, what the screen shows is compared with the
drawing alone (the point is where it was aimed, nothing is cut or moved by the
compositor), a real click is sent through the cursor to the window under it, the
timers are looked at once it has left, a stop is timed, and it leaves from and
returns to a bubble. No model, no token.

Exit code: 0 all good, 1 not, 3 something is missing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import niri_session as ns  # noqa: E402  (first: it finds the tools in the real HOME)
import _hermetic  # noqa: E402,F401  (the defaults, not this machine's config)

import cairo  # noqa: E402

DARK, LIGHT = (0.09, 0.10, 0.14), (0.95, 0.95, 0.93)


# ---------------------------------------------------------------- the pictures
def _label(cr, x: float, y: float, text: str, dark: bool, size: float = 15) -> None:
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(size)
    cr.set_source_rgb(*((0.85, 0.88, 0.95) if dark else (0.15, 0.17, 0.22)))
    cr.move_to(x, y)
    cr.show_text(text)


def film(name: str, out: Path) -> None:
    """One style playing every gesture, on dark and on light, as a GIF."""
    from loquivox.i18n import _, set_language
    from loquivox.ui import companion_cursor as cc
    from loquivox.ui import companion_cursor_styles as looks
    set_language("fr")
    color, size = cc.theme_color(), looks.SIZE_DEFAULT
    words = {"click": "clic", "double_click": "double clic", "type": "frappe", "wait": "attente"}
    w, h = 420, 300
    demo = cc.Demo(w, h)
    with subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
                           "-s", f"{2 * w}x{h}", "-framerate", "50", "-i", "-", "-vf",
                           "split[a][b];[a]palettegen[p];[b][p]paletteuse",
                           str(out / f"curseur-{name}.gif")], stdin=subprocess.PIPE) as ffmpeg:
        while not demo.loop_end:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2 * w, h)
            cr = cairo.Context(surf)
            for k, back in enumerate((DARK, LIGHT)):
                cr.save()
                cr.translate(k * w, 0)
                cr.rectangle(0, 0, w, h)
                cr.clip()
                cr.set_source_rgb(*back)
                cr.paint()
                demo.paint(cr, name, size, color)
                _label(cr, 10, h - 12, f"{_(looks.style(name).label)} · {words[demo.gesture]}", k == 0)
                cr.restore()
            surf.flush()
            ffmpeg.stdin.write(bytes(surf.get_data()))
            demo.step(1 / 50)
    if ffmpeg.returncode:
        raise SystemExit(f"ffmpeg failed on {name}")


def render(out: Path) -> None:
    from loquivox.i18n import set_language
    from loquivox.ui import companion_cursor as cc
    from loquivox.ui import companion_cursor_styles as looks
    set_language("fr")
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:      # a style each
        list(pool.map(film, looks.STYLES, [out] * len(looks.STYLES)))
    board(out / "curseurs-planche.png", cc.theme_color())


def board(path: Path, color) -> None:
    """Every style at rest, in flight, clicking, typing, waiting, and its three sizes."""
    from loquivox.i18n import _
    from loquivox.ui import companion_cursor_styles as looks
    size = looks.SIZE_DEFAULT
    columns = (("au repos", dict()),
               ("en course", dict(heading=-0.25, speed=5000.0)),
               ("clic", dict(kind="click", since=0.2)),
               ("double clic", dict(kind="double_click", since=0.29)),
               ("frappe", dict(kind="type", since=1.0, busy=1.0)),
               ("attente", dict(kind="wait", since=0.75, busy=1.0)),
               (f"{looks.SIZE_MIN} px", dict(size=looks.SIZE_MIN)),
               (f"{looks.SIZE_MAX} px", dict(size=looks.SIZE_MAX)))
    cell, row, names, head = 170, 150, 170, 40
    width, block = names + cell * len(columns), head + row * len(looks.STYLES)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, 2 * block)
    cr = cairo.Context(surf)
    for half, back in enumerate((DARK, LIGHT)):
        cr.save()
        cr.translate(0, half * block)
        cr.set_source_rgb(*back)
        cr.rectangle(0, 0, width, block)
        cr.fill()
        dark = half == 0
        for c, (title, _state) in enumerate(columns):
            _label(cr, names + c * cell + 20, 26, title, dark)
        for r, (name, st) in enumerate(looks.STYLES.items()):
            _label(cr, 16, head + r * row + row / 2, _(st.label), dark, 16)
            for c, (_title, state) in enumerate(columns):
                cr.save()
                cr.rectangle(names + c * cell, head + r * row, cell, row)
                cr.clip()
                state = dict(state)
                looks.paint(cr, (names + c * cell + (125 if "speed" in state else 60), head + r * row + 55), name=name,
                            size=state.pop("size", size), color=color, **state)
                cr.restore()
        cr.restore()
    surf.write_to_png(str(path))


# ---------------------------------------------------------- on a real surface
def scenario(s, out: Path, report: dict) -> None:
    import numpy as np
    from gi.repository import GLib

    from loquivox import config
    from loquivox.services import desktop
    from loquivox.ui import companion_bubble as cb
    from loquivox.ui import companion_cursor as cc
    from loquivox.ui import companion_cursor_styles as looks

    clicks: list = report["clicks_seen"]
    cursor = cc.CompanionCursor()
    color = cc.theme_color()

    def on_gtk(fn):
        done, box = threading.Event(), []

        def run() -> bool:
            box.append(fn())
            done.set()
            return False
        GLib.idle_add(run)
        done.wait(5)
        return box[0] if box else None

    def choose(name: str, size: int, from_bubble: bool = False) -> None:
        config.CFG = replace(config.CFG, COMPANION_CURSOR_STYLE=name, COMPANION_CURSOR_SIZE=size,
                             COMPANION_CURSOR_FROM_BUBBLE=from_bubble)

    def shot(path: Path):
        s.screenshot(path)
        surf = cairo.ImageSurface.create_from_png(str(path))
        data = np.frombuffer(bytes(surf.get_data()), np.uint8)
        return data.reshape(surf.get_height(), surf.get_stride() // 4, 4)[..., :3].astype(int)

    def expected(screen, name: str, size: int, point, heading: float = looks.REST):
        """The bare screen with the drawing alone on ``point``."""
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, screen.shape[1], screen.shape[0])
        cr = cairo.Context(surf)
        cr.set_source_rgb(*DARK)
        cr.paint()
        cr.set_source_rgb(*LIGHT)
        cr.rectangle(screen.shape[1] / 2, 0, screen.shape[1] / 2, screen.shape[0])
        cr.fill()
        if name:
            looks.paint(cr, point, name=name, size=size, color=color, heading=heading, kind="click", since=10.0)
        surf.flush()
        data = np.frombuffer(bytes(surf.get_data()), np.uint8)
        return data.reshape(screen.shape[0], surf.get_stride() // 4, 4)[..., :3].astype(int)

    width, height = 1920, 1080
    time.sleep(2.0)
    bare = shot(out / "bare.png")
    assert np.abs(bare - expected(bare, "", 0, (0, 0))).max() <= 3, "the backdrop is not as drawn"
    driver = desktop.Driver(lambda: None)
    try:
        points = ((600, 500), (1300, 500), (2, 2), (width - 3, height - 3), (width - 3, 2))
        for name in report["wanted"]:
            result = report["styles"][name] = {}
            # 1. on screen: exactly the drawing, the point where aimed, at both ends of the sizes
            worst = 0
            for size in (looks.SIZE_MIN, looks.SIZE_MAX):
                choose(name, size)
                for point in points:
                    handle = cursor.act(point, "click")
                    assert handle.wait(3) == "posed", (name, size, point, handle.outcome)
                    time.sleep(0.7)                     # the ripple is over, it lingers
                    seen = shot(out / "seen.png")
                    off = int((np.abs(seen - expected(seen, name, size, point, cursor._motion.heading)).max(axis=2) > 24).sum())
                    worst = max(worst, off)
                    if point == points[0] and size == looks.SIZE_MAX:
                        shutil.copy(out / "seen.png", out / f"screen-{name}.png")
                    cursor.erase()
            result["pixels_off"] = worst
            # 1b. thrown out of the screen by a new target, it is there again on landing
            choose(name, looks.SIZE_DEFAULT)
            cursor.act((300, 700), "type").wait(3)
            cursor.act((1910, 700), "click")
            time.sleep(0.45)
            went = on_gtk(lambda: (cursor._motion.x, cursor._motion.vx))
            assert cursor.act((1300, 500), "click").wait(3) == "posed"
            time.sleep(0.7)
            seen = shot(out / "seen.png")
            want = expected(seen, name, looks.SIZE_DEFAULT, (1300, 500), cursor._motion.heading)
            result["diverted"] = [round(v) for v in went]
            result["back_on_screen"] = int((np.abs(seen - want).max(axis=2) > 24).sum()) == 0
            cursor.erase()
            # 2. a click through it, at the point it shows
            choose(name, looks.SIZE_MAX)
            point = (600, 500)
            assert cursor.act(point, "type").wait(3) == "posed"
            time.sleep(0.3)
            clicks.clear()
            driver.call("click", scope="desktop", x=point[0], y=point[1])
            result["click_through"] = bool(clicks) and math.dist(clicks[-1], point) <= 1
            # 3. a stop, mid-flight: at once, and nothing left on screen
            cursor.erase()
            handle = cursor.act((1500, 800), "click")
            time.sleep(0.08)
            began = time.monotonic()
            cursor.stop()
            result["stop_ms"] = round((time.monotonic() - began) * 1000, 1)
            result["stopped"] = handle.wait(0.1) == "stopped"
            time.sleep(0.2)
            result["gone_after_stop"] = bool(np.abs(shot(out / "seen.png") - bare).max() <= 3)
            # 4. at rest once it has left: no timer, no window
            cursor.act(point, "type").wait(3)
            cursor.finish()
            time.sleep(cc.LINGER + cc.FADE + 0.6)
            result["idle"] = on_gtk(lambda: (cursor._timer, cursor._win)) == (0, None)
            # 5. out of the bubble and back into it
            looked: list = []
            on_gtk(lambda: setattr(cursor, "_motion", None))     # as the first gesture of a session
            real = cb.home, cb.look_at
            cb.home, cb.look_at = lambda near=None: ((960.0, 120.0), 28.0), looked.append
            try:
                choose(name, looks.SIZE_DEFAULT, from_bubble=True)
                posed = cursor.act((500, 700), "click").wait(3) == "posed"
                time.sleep(cc.LINGER + 1.2)
                result["bubble"] = (posed and looked[-1] is None and math.dist(looked[0], (960, 120)) < 400
                                    and on_gtk(lambda: (cursor._timer, cursor._win)) == (0, None))
            finally:
                cb.home, cb.look_at = real
            print(name, json.dumps(result), flush=True)
        # the control: a cursor that would keep the clicks is caught by the test above
        choose("goutte", looks.SIZE_MAX)
        cursor.act((600, 500), "type").wait(3)
        time.sleep(0.3)
        on_gtk(lambda: cursor._win.input_shape_combine_region(None))
        time.sleep(0.5)
        clicks.clear()
        driver.call("click", scope="desktop", x=600, y=500)
        report["control_blocked"] = not clicks
        cursor.erase()
    finally:
        driver.abort()


def backdrop(clicks: list):
    """Half dark, half light, under everything; it writes down the clicks it gets."""
    from gi.repository import Gdk, Gtk, GtkLayerShell
    window = Gtk.Window()
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.BOTTOM)
    GtkLayerShell.set_exclusive_zone(window, -1)
    for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                 GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
        GtkLayerShell.set_anchor(window, edge, True)
    window.set_app_paintable(True)

    def draw(widget, cr) -> bool:
        w = widget.get_allocated_width()
        cr.set_source_rgb(*DARK)
        cr.paint()
        cr.set_source_rgb(*LIGHT)
        cr.rectangle(w / 2, 0, w / 2, widget.get_allocated_height())
        cr.fill()
        return True
    window.connect("draw", draw)
    window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    window.connect("button-press-event", lambda _w, e: clicks.append((e.x, e.y)))
    window.show_all()
    return window


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--tools", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", nargs="+", default=[], metavar="STYLE",
                    help="these styles (20 s each: run parts side by side, an --out each)")
    opts = ap.parse_args(argv)
    out = opts.out.resolve()
    if opts.render:
        render(out)
        return 0
    tools = (opts.tools or ns.DEFAULT_TOOLS).resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix} if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out)] + (["--only", *opts.only] if opts.only else []), tools, read_only, [out])
    from loquivox.ui import companion_cursor_styles as looks
    unknown = set(opts.only) - set(looks.STYLES)
    if unknown:
        ap.error(f"no such style: {', '.join(sorted(unknown))}")
    report: dict = {"styles": {}, "clicks_seen": [], "wanted": opts.only or list(looks.STYLES)}
    ns.NIRI_CONFIG += "cursor {{\n  hide-after-inactive-ms 100\n}}\n"      # niri's pointer out of the pictures
    with ns.NiriSession(Path("/tmp/s0")) as s:
        os.environ.update(s.env)
        os.environ["LOQUIVOX_CUA_DRIVER"] = shutil.which("cua-driver")
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GLib, Gtk
        Gtk.init([])
        window = backdrop(report["clicks_seen"])

        def work() -> None:
            try:
                scenario(s, out, report)
            except BaseException as e:
                import traceback
                traceback.print_exc()
                report["error"] = f"{type(e).__name__}: {e}"
            finally:
                GLib.idle_add(Gtk.main_quit)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        Gtk.main()
        worker.join()
        window.destroy()
    del report["clicks_seen"]
    (out / "styles.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    good = "error" not in report and report.get("control_blocked") and list(report["styles"]) == report["wanted"] and all(
        r["pixels_off"] == 0 and all(r[k] for k in ("click_through", "back_on_screen", "stopped", "gone_after_stop",
                                                     "idle", "bubble")) and r["stop_ms"] < 50
        for r in report["styles"].values())
    print("control (input region restored → click lost):", report.get("control_blocked"),
          "— OK" if good else "— FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
