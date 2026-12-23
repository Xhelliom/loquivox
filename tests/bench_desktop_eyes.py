"""
The plugin's pictures on a real, private niri. No model, no token: the « model »
finds the green square by its colour.

    python tests/bench_desktop_eyes.py [--out DIR]

Checks what a fake desktop cannot: the picture holds the target window alone
(a refused window floating over it is not in it), the clipboard is given back,
nothing is written to disk, a clipboard manager that keeps putting another
window's old picture back changes nothing, a covered point is not clicked, and a
free one is.
Needs what bench_desktop.py needs (tests/fetch_desktop_tools.sh).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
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


class Manager:
    """A clipboard manager at its worst: whatever the clipboard holds, or nothing
    at all, it puts an older picture back."""

    def __init__(self, env: dict, old: bytes) -> None:
        self.env, self.old, self.restored = env, old, 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def holds_old(self) -> bool:
        return subprocess.run(["wl-paste", "--type", "image/png"], env=self.env,
                              capture_output=True, timeout=5).stdout == self.old

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.holds_old():
                subprocess.run(["wl-copy", "--type", "image/png"], input=self.old, env=self.env, timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.restored += 1
            self._stop.wait(0.01)

    def __enter__(self) -> "Manager":
        self._thread.start()
        assert ns.wait_for(self.holds_old, 5), "the fake manager holds nothing"
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        self._thread.join(5)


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
        first_png = desktop_eyes.capture(drawing["id"])
        first = desktop_eyes.load(first_png)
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

        # a manager keeps putting the other window's old picture on the clipboard
        old = desktop_eyes.capture(cover)
        assert old != first_png and colour(desktop_eyes.load(old), green) is None
        with Manager(s.env, old) as manager:
            for _ in range(5):
                seen = desktop_eyes.capture(drawing["id"])
                assert seen != old, "the old picture of another window was returned"
                assert colour(desktop_eyes.load(seen), green) == colour(first, green), "not the target"
            # and when niri gives nothing, there is no picture at all
            try:
                desktop_eyes.capture(999999)
                raise AssertionError("a picture was returned for a window that does not exist")
            except ValueError:
                pass
        assert manager.restored > 1, "the manager never had to act"
        print("✓ a clipboard manager's old picture is never returned")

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
