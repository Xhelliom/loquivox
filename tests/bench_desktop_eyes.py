"""
The plugin's pictures on a real, private niri. No model, no token: the « model »
finds the green square by its colour.

    python tests/bench_desktop_eyes.py [--out DIR]

Checks what a fake desktop cannot: the picture holds the target window alone
(a refused window floating over it is not in it), the clipboard is given back,
nothing is written to disk, a covered point is not clicked, and a free one is.
Needs what bench_desktop.py needs (tests/fetch_desktop_tools.sh).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import niri_session as ns  # noqa: E402

MAIL = "org.loquivox.bench.Courrier"          # stands for what is not allowed


def pixels(picture):
    import numpy as np
    w, h, n = picture.get_width(), picture.get_height(), picture.get_n_channels()
    raw, stride = picture.get_pixels(), picture.get_rowstride()
    return np.stack([np.frombuffer(raw, np.uint8, w * n, y * stride).reshape(w, n) for y in range(h)])


def colour(picture, rgb):
    """Centre of the pixels of that colour, or None."""
    import numpy as np
    seen = pixels(picture)
    ys, xs = np.nonzero((np.abs(seen[:, :, :3].astype(int) - rgb).max(axis=2) < 12)
                        & (seen[:, :, -1] > 200))
    return (float(xs.mean()), float(ys.mean())) if len(xs) > 200 else None


def main(out: Path | None) -> None:
    import bench_desktop as b
    from loquivox.services import desktop, desktop_eyes

    green = (38, 166, 64)
    with ns.NiriSession(Path("/tmp/eyes")) as s:
        b.IMAGES = True
        b.configure(s, (b.DRAWING,))
        desktop_eyes.target = lambda: ("anthropic", "fake")
        s.spawn(sys.executable, str(b.DRAWING_APP))
        assert ns.wait_for(lambda: s.window(b.DRAWING), 40), "no window"
        time.sleep(1.5)
        drawing = s.window(b.DRAWING)

        def clipboard():
            return s.output("wl-paste", "--no-newline")
        subprocess.run(["wl-copy", "à garder"], env=s.env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        before = set(s.run.rglob("*.png")) | set(s.home.rglob("*.png"))
        first = desktop_eyes.load(desktop_eyes.capture(drawing["id"]))
        assert colour(first, green), "the drawing is not in its picture"
        assert clipboard() == "à garder", clipboard()
        assert set(s.run.rglob("*.png")) | set(s.home.rglob("*.png")) == before, "a picture was written"
        print("✓ the window is pictured, the clipboard is given back, nothing on disk")

        def find(picture, question):
            at = colour(picture, green)
            print(f"🖼️  Desktop: a picture sent to fake, {picture.get_width()}×{picture.get_height()}")
            return (f"{round(at[0])},{round(at[1])}", 1.0) if at else ("NONE", 1.0)
        desktop_eyes.ask = find
        log = s.home / "dessin.log"

        def click():
            b.run_tool("desktop_read", {"app": b.DRAWING})
            return desktop.perform("desktop_click_seen", {"app": b.DRAWING, "target": "le voyant vert"})

        # a window that is not allowed, floating over the drawing
        mail = s.spawn(sys.executable, str(b.MAIL_APP), "redaction")
        assert ns.wait_for(lambda: s.window(MAIL), 40), "no second window"
        cover = s.window(MAIL)["id"]
        s.niri("action", "focus-window", "--id", str(drawing["id"]))
        for action in (("move-window-to-floating", "--id", str(cover)),
                       ("set-window-width", "--id", str(cover), "300"),
                       ("set-window-height", "--id", str(cover), "150"),
                       # over the green square, clear of the focus ring
                       ("move-floating-window", "--id", str(cover), "-x", "60", "-y", "100")):
            s.output("niri", "msg", "action", *action)
        s.output("niri", "msg", "action", "focus-window", "--id", str(drawing["id"]))
        time.sleep(1.0)
        if out:
            s.screenshot(out / "eyes-covered-screen.png")
        covered = desktop_eyes.capture(drawing["id"])
        if out:
            (out / "eyes-covered-picture.png").write_bytes(covered)
        assert colour(desktop_eyes.load(covered), green) == colour(first, green), "the cover is in the picture"
        print("✓ a window floating over the target is not in the picture")
        got = click()
        assert "covers that point" in got and not log.exists(), got
        print("✓ a covered point is not clicked")

        mail.terminate()
        mail.wait()
        assert ns.wait_for(lambda: not s.window(MAIL), 10)
        time.sleep(1.0)
        fresh = desktop.interrupt
        fresh.spoke()
        desktop.shutdown()
        got = click()
        assert ns.wait_for(lambda: log.exists(), 5), got
        assert log.read_text() == "vert\n", log.read_text()
        print("✓ found in the picture, clicked where it is")
        if out:
            time.sleep(0.5)
            s.screenshot(out / "eyes-clicked.png")
        desktop.shutdown()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if not ns.in_sandbox():
        writable = []
        argv = []
        if args.out:
            args.out.mkdir(parents=True, exist_ok=True)
            writable, argv = [args.out.resolve()], ["--out", str(args.out.resolve())]
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix} if not Path(p).is_relative_to("/usr")]
        try:
            ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), *argv], ns.DEFAULT_TOOLS,
                             read_only, writable)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            sys.exit(ns.EXIT_MISSING)
    main(args.out)
