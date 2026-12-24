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

COLOR = (0.353, 0.706, 0.941)
SIZES = (looks.SIZE_MIN, looks.SIZE_DEFAULT, looks.SIZE_MAX)


def render(name: str, size: int, **state) -> np.ndarray:
    """Alpha of one frame, on a surface wider than the window: the point in its middle."""
    half = looks.reach(name, size) + 60
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2 * half, 2 * half)
    looks.paint(cairo.Context(surf), (half, half), name=name, size=size, color=COLOR, **state)
    surf.flush()
    pixels = np.frombuffer(bytes(surf.get_data()), np.uint8).reshape(2 * half, surf.get_stride() // 4, 4)
    return pixels[:, :2 * half, 3]


def offsets(alpha: np.ndarray, floor: int):
    """(dx, dy) of the pixels more opaque than ``floor``, from the point."""
    half = alpha.shape[0] / 2
    ys, xs = np.nonzero(alpha > floor)
    return xs + 0.5 - half, ys + 0.5 - half


def test_five_styles_and_the_arrow() -> None:
    assert list(looks.STYLES) == ["goutte", "comete", "orbite", "cerfvolant", "plume", "fleche"]
    assert config.Config().COMPANION_CURSOR_STYLE == looks.DEFAULT_STYLE == "goutte"
    assert config.Config().COMPANION_CURSOR_SIZE == looks.SIZE_DEFAULT
    for size in SIZES:                         # told apart by their outline alone
        at_rest = [render(n, size) for n in looks.STYLES]
        pairs = [(a, b) for i, a in enumerate(at_rest) for b in at_rest[i + 1:]]
        for a, b in pairs:
            h = min(a.shape[0], b.shape[0]) // 2
            crop = lambda m: m[m.shape[0] // 2 - h:m.shape[0] // 2 + h,
                               m.shape[0] // 2 - h:m.shape[0] // 2 + h] > 200
            both, any_ = crop(a) & crop(b), crop(a) | crop(b)
            assert both.sum() < 0.75 * any_.sum(), (size, "two styles look alike")


def test_nothing_is_cut() -> None:
    fast = 9000.0
    states = [dict(heading=h, speed=v, bend=b) for h in np.linspace(-math.pi, math.pi, 17)
              for v, b in ((0.0, 0.0), (1200.0, 0.5), (fast, -1.0), (fast, 1.0))]
    for kind, times in (("click", (0.0, 0.05, 0.07, 0.15, 0.3, 0.38)),
                        ("double_click", (0.07, 0.18, 0.3, 0.45, 0.49)),
                        ("type", np.arange(0, 2.0, 0.13)), ("wait", np.arange(0, 2.4, 0.13))):
        states += [dict(kind=kind, since=float(t), busy=1.0) for t in times]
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
                else:                          # something solid on it, and see below
                    assert (alpha[half - 1:half + 1, half - 1:half + 1] > 240).all(), (name, size)
            if style.aim == "centre":          # the white heart is centred on it, to the half pixel
                half = looks.reach(name, size)
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2 * half, 2 * half)
                looks.paint(cairo.Context(surf), (half, half), name=name, size=size, color=COLOR)
                surf.flush()
                pixels = np.frombuffer(bytes(surf.get_data()), np.uint8).reshape(2 * half, 2 * half, 4)
                near = math.ceil(size * 0.13)
                heart = pixels[half - near:half + near, half - near:half + near, 2].astype(float)   # red
                heart = np.clip(heart - 200, 0, None)       # the blue around it has little of it
                assert heart.max() > 40, (name, size, "no heart to see")
                at = np.arange(2 * near) + 0.5 - near
                for axis in (0, 1):
                    middle = (heart.sum(axis=axis) * at).sum() / heart.sum()
                    assert abs(middle) < 0.5, (name, size, middle)
            # pushed in by a click, the point has not moved
            pushed = render(name, size, kind="click", since=looks.PRESS)
            half = pushed.shape[0] // 2
            assert pushed[half - 3:half + 3, half - 3:half + 3].max() > 180, (name, size)


def test_the_point_stays_put_while_it_works() -> None:
    """Swaying, spinning or writing, the pointed end or the bright heart is where it was."""
    for name in looks.STYLES:
        for size in SIZES:
            for kind in ("type", "wait"):
                for t in np.arange(0.0, 2.0, 0.17):
                    alpha = render(name, size, kind=kind, since=float(t), busy=1.0)
                    half = alpha.shape[0] // 2
                    assert alpha[half - 3:half + 3, half - 3:half + 3].max() > 180, (name, size, kind, t)


def test_every_heading_is_readable() -> None:
    """The body is behind the point whatever it does, and the text beside it stays clear."""
    for name, style in looks.STYLES.items():
        for heading in np.linspace(-math.pi, math.pi, 17):
            for state in (dict(), dict(kind="type", since=1.0, busy=1.0)):
                if style.aim == "point":
                    dx, dy = offsets(render(name, 36, heading=heading, **state), 200)
                    assert (dx * math.cos(heading) + dy * math.sin(heading)).mean() < -3, (name, heading, state)
            _dx, dy = offsets(render(name, 36, heading=heading), 60)
            above, below = looks.hang(name, 36, heading)
            assert dy.max() < below and -dy.min() < above, (name, heading, dy.min(), dy.max(), above, below)
        front, back = (render(name, 36, heading=h) for h in (0.0, math.pi))
        assert (np.abs(front.astype(int) - back) > 120).sum() > 25, (name, "its front cannot be told")


def test_it_comes_to_rest() -> None:
    """What moves ends on the very drawing left on screen while no timer runs."""
    for name in looks.STYLES:
        rest = render(name, 36)
        over = looks.PRESS + looks.RIPPLE
        for state in (dict(kind="click", since=over), dict(kind="double_click", since=over + looks.DOUBLE_GAP),
                      dict(kind="type", since=1.37, busy=0.0), dict(kind="wait", since=1.37, busy=0.0)):
            assert np.abs(render(name, 36, **state).astype(int) - rest).max() <= 1, (name, state)
        # and starts from it: nothing jumps on arrival, nor as the work winds down
        for kind in ("type", "wait"):
            soon = render(name, 36, kind=kind, since=0.004, busy=1.0).astype(int)
            assert (np.abs(soon - rest) > 60).sum() < 20, (name, kind, "jumps on arrival")
            for t in (1.37, 2.9, 29.0):
                late = render(name, 36, kind=kind, since=t, busy=0.01).astype(int)
                assert (np.abs(late - rest) > 60).sum() < 20, (name, kind, t, "jumps at the end")
        # animations off: one still picture, whatever the time
        a, b = (render(name, 36, kind="wait", since=t, busy=1.0, still=True) for t in (0.1, 1.9))
        assert (a == b).all(), name


def test_a_style_taken_away_is_the_default() -> None:
    path = Path.home() / ".config" / "loquivox" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    for name in ("anneau", "eclat", "trait"):
        path.write_text(f'[companion]\ncursor_style = "{name}"\ncursor_size = 50\n')
        cfg = config._build_config()
        assert (cfg.COMPANION_CURSOR_STYLE, cfg.COMPANION_CURSOR_SIZE) == ("goutte", 50), cfg
    for name in looks.STYLES:                  # and the others are all accepted
        path.write_text(f'[companion]\ncursor_style = "{name}"\n')
        assert config._build_config().COMPANION_CURSOR_STYLE == name


def test_the_colour_is_the_bubble_at_rest() -> None:
    from loquivox.ui import companion_bubble as cb
    assert cc.theme_color() == cb.STATES["idle"] != cb.STATES["cloud"]


def test_the_tail_curves_only_in_a_turn() -> None:
    m = cc.aim(cc.Motion.at((0, 0), 0.0), (700, 0))
    assert all(abs(cc.lean(cc.advance(m, k / 50))) < 1e-6 for k in range(40)), "straight ahead"
    m = cc.aim(cc.Motion.at((0, 0)), (900, 400))
    assert abs(cc.lean(m)) < 1e-6
    leans = []
    while not m.done:
        m = cc.advance(m, 1 / 120)
        leans.append(cc.lean(m))
    assert max(map(abs, leans)) > 0.2 and leans[-1] == 0 and max(map(abs, leans)) <= 1, leans
    assert max(abs(b - a) for a, b in zip(leans, leans[1:])) < 0.45, leans


def test_read_at_every_gesture() -> None:
    saved = config.CFG
    try:
        config.CFG = replace(saved, COMPANION_CURSOR_STYLE="orbite", COMPANION_CURSOR_SIZE=60)
        assert cc.chosen_look() == ("orbite", 60)
        config.CFG = replace(saved, COMPANION_CURSOR_STYLE="nope", COMPANION_CURSOR_SIZE=999)
        assert cc.chosen_look() == ("goutte", looks.SIZE_MAX)
    finally:
        config.CFG = saved
    for given, size in ((50, 50), (5, 20), (500, 72), (True, 36), ("big", 36)):
        toml = f'[companion]\ncursor_style = "plume"\ncursor_size = {given!r}\n'.replace("True", "true")
        path = Path.home() / ".config" / "loquivox" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(toml.replace("'", '"'))
        cfg = config._build_config()
        assert (cfg.COMPANION_CURSOR_STYLE, cfg.COMPANION_CURSOR_SIZE) == ("plume", size), (given, cfg)


def test_the_preview_moves_like_the_cursor() -> None:
    demo = cc.Demo(280, 150)
    demo.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 280, 150)), "plume", 72, COLOR)
    while demo._motion.done or demo._index == 0:
        demo.step(0.02)
    m = demo._motion                           # the second trip: from where, and as, it landed
    assert m.course and m.arm > 0 and m.goal == (280 * 0.70, 150 * 0.62)
    assert abs(cc._wrap(m.heading - cc.REST)) > 0.2, "it kept its heading"


def test_the_preview_plays_every_gesture() -> None:
    demo, seen = cc.Demo(280, 150), set()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 280, 150)
    for _ in range(400):
        demo.step(0.04)
        seen.add(demo.gesture)
        demo.paint(cairo.Context(surf), "comete", 36, COLOR)
    demo = cc.Demo(280, 150)
    for _ in range(1000):
        if demo.loop_end:
            break
        demo.step(1 / 50)
    assert demo.loop_end and demo.gesture == "click", "a film must be able to end"
    assert seen == {"click", "double_click", "type", "wait"}, seen


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
