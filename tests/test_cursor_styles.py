"""
Every cursor style at the smallest and the largest size (no screen needed): the
aimed point is exact, nothing is drawn past the surface that holds it, the choice
is read at each gesture.

    python tests/test_cursor_styles.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import math
import sys
from dataclasses import replace
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import cairo
import numpy as np

from loquivox import config
from loquivox.ui import companion_cursor as cc
from loquivox.ui import companion_cursor_styles as looks

COLORS = ((0.353, 0.706, 0.941), (0.957, 0.357, 0.325))
SIZES = (looks.SIZE_MIN, looks.SIZE_DEFAULT, looks.SIZE_MAX)


def render(name: str, size: int, **state) -> np.ndarray:
    """Alpha of one frame, on a surface wider than the window: the point in its middle."""
    half = looks.reach(name, size) + 60
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2 * half, 2 * half)
    looks.paint(cairo.Context(surf), (half, half), name=name, size=size, colors=COLORS, **state)
    surf.flush()
    pixels = np.frombuffer(bytes(surf.get_data()), np.uint8).reshape(2 * half, surf.get_stride() // 4, 4)
    return pixels[:, :2 * half, 3]


def offsets(alpha: np.ndarray, floor: int):
    """(dx, dy) of the pixels more opaque than ``floor``, from the point."""
    half = alpha.shape[0] / 2
    ys, xs = np.nonzero(alpha > floor)
    return xs + 0.5 - half, ys + 0.5 - half


def test_five_new_styles_and_the_arrow() -> None:
    assert list(looks.STYLES) == ["goutte", "comete", "anneau", "eclat", "trait", "fleche"]
    assert config.Config().COMPANION_CURSOR_STYLE == looks.DEFAULT_STYLE == "goutte"
    assert config.Config().COMPANION_CURSOR_SIZE == looks.SIZE_DEFAULT
    at_rest = [render(n, 72) for n in looks.STYLES]
    for i, a in enumerate(at_rest):
        for b in at_rest[i + 1:]:
            h = min(a.shape[0], b.shape[0]) // 2
            crop = lambda m: m[m.shape[0] // 2 - h:m.shape[0] // 2 + h,
                               m.shape[0] // 2 - h:m.shape[0] // 2 + h] > 200
            both, any_ = crop(a) & crop(b), crop(a) | crop(b)
            assert both.sum() < 0.75 * any_.sum(), "two styles look alike"


def test_nothing_is_cut() -> None:
    fast = 9000.0
    states = [dict(heading=h, speed=v) for h in np.linspace(-math.pi, math.pi, 25) for v in (0.0, fast)]
    for kind, times in (("click", (0.0, 0.05, 0.07, 0.15, 0.3, 0.38)),
                        ("double_click", (0.07, 0.18, 0.3, 0.45, 0.49)),
                        ("type", (0.0, 0.2, 0.5, 1.0)), ("wait", (0.0, 0.25, 0.8, 1.3, 2.0))):
        states += [dict(kind=kind, since=t, busy=True) for t in times]
    for name in looks.STYLES:
        for size in SIZES:
            limit = looks.reach(name, size)
            for state in states:
                dx, dy = offsets(render(name, size, **state), 2)
                far = max(np.abs(dx).max(), np.abs(dy).max())
                assert far < limit, (name, size, state, far, limit)


def test_the_point_is_exact() -> None:
    for name, style in looks.STYLES.items():
        for size in SIZES:
            for heading in (looks.REST, 0.0, math.pi / 2, 2.0):
                alpha = render(name, size, heading=heading)
                half = alpha.shape[0] // 2
                if style.aim == "point":       # the sharp end of the rim stops on it
                    dx, dy = offsets(alpha, 180)
                    along = dx * math.cos(heading) + dy * math.sin(heading)
                    across = -dx * math.sin(heading) + dy * math.cos(heading)
                    assert -2.5 <= along.max() <= 1.2, (name, size, heading, along.max())
                    assert abs(across[along > along.max() - 1].mean()) < 2, (name, size, heading)
                else:                          # a dot on it, the drawing even on both sides
                    assert (alpha[half - 1:half + 1, half - 1:half + 1] > 240).all(), (name, size)
            if style.aim == "centre":
                alpha = render(name, size, heading=0.0).astype(int)
                half, near = alpha.shape[0] // 2, max(4, size // 5)
                core = alpha[half - near:half + near, half - near:half + near]
                assert np.abs(core - core[::-1]).max() <= 12, (name, size, "not symmetric")
            # pushed in by a click, the point has not moved
            pushed = render(name, size, kind="click", since=looks.PRESS)
            half = pushed.shape[0] // 2
            assert pushed[half - 3:half + 3, half - 3:half + 3].max() > 180, (name, size)


def test_read_at_every_gesture() -> None:
    saved = config.CFG
    try:
        config.CFG = replace(saved, COMPANION_CURSOR_STYLE="anneau", COMPANION_CURSOR_SIZE=60)
        assert cc.chosen_look() == ("anneau", 60)
        config.CFG = replace(saved, COMPANION_CURSOR_STYLE="nope", COMPANION_CURSOR_SIZE=999)
        assert cc.chosen_look() == ("goutte", looks.SIZE_MAX)
    finally:
        config.CFG = saved
    for given, size in ((50, 50), (5, 20), (500, 72), (True, 36), ("big", 36)):
        toml = f'[companion]\ncursor_style = "eclat"\ncursor_size = {given!r}\n'.replace("True", "true")
        path = Path.home() / ".config" / "loquivox" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(toml.replace("'", '"'))
        cfg = config._build_config()
        assert (cfg.COMPANION_CURSOR_STYLE, cfg.COMPANION_CURSOR_SIZE) == ("eclat", size), (given, cfg)


def test_the_preview_plays_every_gesture() -> None:
    demo, seen = cc.Demo(280, 150), set()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 280, 150)
    for _ in range(400):
        demo.step(0.04)
        seen.add(demo.gesture)
        demo.paint(cairo.Context(surf), "comete", 36, COLORS)
    assert seen == {"click", "double_click", "type", "wait"}, seen


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
