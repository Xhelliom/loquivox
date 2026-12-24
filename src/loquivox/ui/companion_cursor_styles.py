"""
The looks of the companion's cursor: pure cairo, no window, no timer.

The window (``companion_cursor``), the preview in Settings and the rendered
videos all paint through ``paint``, so what is chosen is what is shown.

Every style is drawn around the aimed point, at the origin, heading along +x
(its body trails toward -x), ``size`` px long. Two ways of showing the point:

* pointed (``aim == "point"``): the outer rim of the sharp end stops on it;
* centred (``aim == "centre"``): a small bright body sits on it.

Each has a silhouette of its own and makes the gestures in its own way: what a
click sends out (``wave``), what typing and waiting look like (``draw`` and
``sign``). A press and a swing turn about the origin, so the point never moves.
Nothing is drawn further than ``reach(style, size)``, which sizes the window.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Tuple

import cairo

from loquivox.i18n import N_

TAU = 2 * math.pi
SIZE_MIN, SIZE_MAX, SIZE_DEFAULT, SIZE_STEP = 20, 72, 36, 2
DEFAULT_STYLE = "goutte"

PRESS = 0.07                 # s from arrival to the tip being down: "posed" fires then
RIPPLE = 0.32                # s
DOUBLE_GAP = 0.11            # s between the two presses of a double click
WIND_DOWN = 0.25             # s for the typing or the waiting to come to rest

_INK = (0.97, 0.98, 1.0)
_DARK = (0.04, 0.07, 0.12)
REST = -3 * math.pi / 4      # heading of an upright cursor: the tip points up and left
_POSE = 0.62                 # s: the frozen moment shown with animations off

Points = List[Tuple[float, float]]


def smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def speed_share(speed: float) -> float:
    """0..1: how much a style stretches at ``speed`` px/s."""
    return smooth((speed - 100) / 2400)


def press_depth(since: float, double: bool) -> float:
    """0..1: how far the cursor is pushed in, ``since`` seconds after arrival."""
    def one(s: float) -> float:
        if s <= 0:
            return 0.0
        return smooth(s / PRESS) if s < PRESS else 1 - smooth((s - PRESS) / 0.09)
    return max(one(since), one(since - DOUBLE_GAP) if double else 0.0)


_BEATS = (0.0, 0.14, 0.27, 0.46, 0.58, 0.76)     # s: a hand's rhythm, not a metronome's
_BAR = 0.95


def keystroke(since: float) -> Tuple[int, float]:
    """(how many keys before this one, s since it went down) while typing."""
    bars, t = divmod(max(0.0, since), _BAR)
    i = max(k for k, beat in enumerate(_BEATS) if beat <= t)
    return int(bars) * len(_BEATS) + i, t - _BEATS[i]


@dataclass(frozen=True)
class Look:
    """What a style is asked to draw, besides where and which way."""
    fill: tuple
    alpha: float = 1.0
    size: float = SIZE_DEFAULT
    heading: float = REST
    stretch: float = 0.0          # speed_share: 0 at rest
    bend: float = 0.0             # -1..1: how much the tail curves, turning
    press: float = 0.0
    typing: float = 0.0           # 0..1, eased in and out
    waiting: float = 0.0
    since: float = 0.0            # s since arrival, for what moves while it lasts

    def tap(self) -> float:
        """0..1: the key going down, while typing."""
        return self.typing * (1 - smooth(keystroke(self.since)[1] / 0.12)) if self.typing else 0.0


# ----------------------------------------------------------------- the brushes
def _light(rgb, k: float = 0.45) -> tuple:
    return tuple(c + (1 - c) * k for c in rgb)


def _deep(rgb) -> tuple:
    """The same hue, denser: what carries the shape on a light background."""
    return tuple(c ** 1.9 for c in rgb)


def _inked(look: Look) -> Look:
    return replace(look, fill=_deep(_deep(look.fill)))


def _rim(size: float) -> float:
    return max(1.6, size * 0.055)


def _trace(cr, points: Points, close: bool = True) -> None:
    cr.new_path()
    for p in points:
        cr.line_to(*p)
    if close:
        cr.close_path()


def _bent(points: Points, look: Look, length: float, own: float = 0.0) -> Points:
    """The body follows the course it came by: straight at the point, curved behind."""
    k = (look.bend * 0.55 + own) / length
    return [(x, y + k * x * x) for x, y in points]


def _solid(cr, points: Points, look: Look, back: float, rim: Optional[float] = None) -> None:
    """A filled shape that reads on light and on dark: dark edge, white rim, and a
    colour that deepens from the point to ``back`` px behind it."""
    rim, a = _rim(look.size) if rim is None else rim, look.alpha
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _trace(cr, points)
    cr.set_source_rgba(*_DARK, 0.62 * a)
    cr.set_line_width(rim + 2.2)
    cr.stroke_preserve()
    g = cairo.LinearGradient(0, 0, -back, 0)
    g.add_color_stop_rgba(0, *look.fill, a)
    g.add_color_stop_rgba(1, *_deep(look.fill), a)
    cr.set_source(g)
    cr.fill_preserve()
    cr.set_source_rgba(*_INK, a)
    cr.set_line_width(rim)
    cr.stroke()


def _line(cr, points: Points, look: Look, width: float, alpha: float = 1.0, close: bool = False,
          color=None, cap=cairo.LINE_CAP_ROUND) -> None:
    """A line that reads on light and on dark: dark edge, white, colour."""
    cr.set_line_cap(cap)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for rgb, extra, a in ((_DARK, 4.0, 0.55), (_INK, 2.2, 1.0), (color or look.fill, 0.0, 1.0)):
        _trace(cr, points, close)
        cr.set_source_rgba(*rgb, a * alpha * look.alpha)
        cr.set_line_width(width + extra)
        cr.stroke()


def _ball(cr, x: float, y: float, r: float, look: Look, alpha: float = 1.0, color=None) -> None:
    if r <= 0.2 or alpha <= 0:
        return
    for radius, rgb, a in ((r + 1.9, _DARK, 0.55), (r + 1.1, _INK, 1.0), (r, color or look.fill, 1.0)):
        cr.new_path()
        cr.arc(x, y, radius, 0, TAU)
        cr.set_source_rgba(*rgb, a * alpha * look.alpha)
        cr.fill()


def _curve(a, control, b, n: int = 7) -> Points:
    """A quadratic curve from ``a`` (left out) to ``b``."""
    return [tuple((1 - t) ** 2 * p + 2 * t * (1 - t) * q + t * t * z for p, q, z in zip(a, control, b))
            for t in (i / n for i in range(1, n + 1))]


def _ellipse(x: float, y: float, a: float, b: float, start: float = 0.0, end: float = TAU,
             n: int = 40) -> Points:
    return [(x + a * math.cos(start + (end - start) * i / n), y + b * math.sin(start + (end - start) * i / n))
            for i in range(n + 1)]


# ------------------------------------------------------------------------ drop
def _drop(cr, look: Look) -> None:
    """A drop of water, its point on the target. It draws out and sheds droplets as it
    flies, takes them back as it brakes, and sloshes while it waits."""
    s, v = look.size, look.stretch
    squash = 0.8 * look.press + 0.5 * look.tap()
    r = s * (0.31 - 0.09 * v) * (1 + 0.16 * squash)
    length = s * (1.0 + 0.75 * v) * (1 - 0.10 * squash)      # tip to the back of the belly
    tip = -_rim(s) / 2
    cx = tip - (length - r)
    half = math.asin(min(0.9, r / (length - r)))             # the flanks are tangent to the belly
    tx, ty = cx + r * math.sin(half), r * math.cos(half)
    neck = 1.0 + 0.55 * v                                    # a flying drop thins at the neck
    flank = [(tip + (tx - tip) * u / 12, ty * (u / 12) ** neck) for u in range(12)]
    turn = math.pi / 2 - half
    belly = _ellipse(cx, 0, r, r, turn, TAU - turn, 28)
    points = flank + belly + [(x, -y) for x, y in reversed(flank)]
    for gap, share in ((0.34, 0.40), (0.62, 0.24)):          # shed behind, swallowed when it brakes
        x = -length - s * gap * (2 * v - 1)
        if v > 0.5:
            (px, py), = _bent([(x, 0)], look, length)
            _ball(cr, px, py, r * share * 1.3, look, color=_deep(look.fill))
    _solid(cr, _bent(points, look, length), look, length)
    (bx, by), = _bent([(cx, 0)], look, length)
    if look.waiting:                                         # the water swings in the belly
        cr.save()
        cr.new_path()
        cr.arc(bx, by, r - _rim(s) / 2, 0, TAU)
        cr.clip()
        cr.translate(bx, by)
        cr.rotate(-look.heading)                             # water lies flat on the screen
        cr.set_source_rgba(*_light(look.fill, 0.72), look.waiting * look.alpha)
        cr.paint()
        level = -1.3 * r + 1.35 * r * look.waiting
        swing = 0.42 * math.sin(look.since * 5.2) * look.waiting
        wave = [(x * r / 8, level + swing * x * r / 8 + 0.07 * r * math.sin(x * 0.7 + look.since * 9))
                for x in range(-9, 10)]
        _trace(cr, wave + [(1.2 * r, 1.5 * r), (-1.2 * r, 1.5 * r)])
        cr.set_source_rgba(*_deep(look.fill), look.alpha)
        cr.fill()
        cr.restore()
    cr.save()                                                # the light on it, always from above
    cr.translate(bx, by)
    cr.rotate(-look.heading)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(max(1.4, r * 0.2))
    cr.set_source_rgba(*_INK, 0.92 * look.alpha * (1 - look.waiting))
    cr.new_path()
    cr.arc(0, 0, r * 0.56, -0.55, 0.45)
    cr.stroke()
    cr.restore()


def _drop_wave(cr, look: Look, k: float) -> None:
    """Rings on water, one chasing the other, and a crown of droplets."""
    s = look.size
    for delay in (0.0, 0.28):
        q = (k - delay) / (1 - delay)
        if q > 0:
            r = s * (0.12 + (1.0 - 1.2 * delay) * (1 - (1 - q) ** 2))
            _line(cr, _ellipse(0, 0, r, r), look, s * 0.05 * (1 - 0.6 * q), 1 - smooth(q), True)
    out = 1 - (1 - k) ** 2
    for i in range(5):                                       # thrown away from the body
        angle = look.heading + (i - 2) * 0.62
        far = s * (0.2 + (0.62 if i % 2 else 0.86) * out)
        _ball(cr, math.cos(angle) * far, math.sin(angle) * far, s * 0.055 * (1 - k), look, 1 - k ** 3)


def _drop_sign(cr, look: Look) -> None:
    """Typing: every key makes a small ring on the water."""
    if not look.typing:
        return
    _, age = keystroke(look.since)
    q = min(1.0, age / 0.19)
    r = look.size * (0.08 + 0.34 * (1 - (1 - q) ** 2))
    _line(cr, _ellipse(0, 0, r, r), look, look.size * 0.045, (1 - smooth(q)) * look.typing, True)


# ----------------------------------------------------------------------- comet
def _comet(cr, look: Look) -> None:
    """A round head, white-hot on the target, and three tongues of fire behind it: the
    drop the other way round. Waiting, it turns about its own heart."""
    s, v = look.size, look.stretch
    flare = 0.35 * look.tap() + 0.5 * look.press
    r = s * 0.23 * (1 + 0.25 * flare)
    tail = s * (0.98 + 1.35 * v) * (1 - 0.22 * flare)
    lick = 0.10 * math.sin(look.since * 17) * (look.typing + look.waiting)

    def flank(r: float, tail: float, side: float) -> Points:
        """From the head to the end of the tail: a tongue, a notch, the long tongue."""
        tip, notch = (-side, r * (0.95 - 0.25 * v)), (-side * 0.72, r * 0.42)
        return (_curve((0, r), (-side * 0.5, r * (1.05 - 0.25 * v)), tip)
                + _curve(tip, (-side * 0.86, r * 0.46), notch)
                + _curve(notch, (-tail * 0.72, r * 0.36), (-tail, 0)))

    def body(r: float, tail: float) -> Points:
        near = flank(r, tail, tail * (0.62 + lick))
        far = flank(r, tail, tail * (0.52 - lick))
        return _ellipse(0, 0, r, r, -math.pi / 2, math.pi / 2, 20) + near + [(x, -y) for x, y in far[::-1]]
    own = 0.16 * (1 - v)                                     # at rest the fire curls a little
    if look.waiting:
        turned = math.remainder(look.since * 3.6, TAU)
        cr.rotate(turned * look.waiting)
        own += 0.22 * look.waiting
    _solid(cr, _bent(body(r, tail), look, tail, own), look, tail)
    _trace(cr, _bent([(x * 0.86, y) for x, y in body(r * 0.58, tail * 0.74)], look, tail, own))
    cr.set_source_rgba(*_light(look.fill, 0.55), 0.9 * look.alpha)
    cr.fill()
    cr.new_path()                                            # the heart: the point itself
    cr.arc(0, 0, max(2.4, r * 0.46), 0, TAU)
    cr.set_source_rgba(*_deep(_deep(look.fill)), look.alpha)
    cr.fill()
    cr.new_path()
    cr.arc(0, 0, max(1.5, r * 0.28), 0, TAU)
    cr.set_source_rgba(1, 1, 1, look.alpha)
    cr.fill()


def _comet_wave(cr, look: Look, k: float) -> None:
    """It bursts: long and short rays fly out, thinning."""
    s, out = look.size, 1 - (1 - k) ** 3
    for i in range(10):
        angle = REST + TAU * (i + 0.5) / 10
        far = s * (0.30 + (0.78 if i % 2 else 0.58) * out)
        near = far - s * 0.30 * (1 - k)
        c, n = math.cos(angle), math.sin(angle)
        _line(cr, [(c * near, n * near), (c * far, n * far)], look, s * 0.055 * (1 - 0.7 * k),
              1 - k ** 3)


def _comet_sign(cr, look: Look) -> None:
    """Typing: every key strikes a spark off the head."""
    if not look.typing:
        return
    count, age = keystroke(look.since)
    q = min(1.0, age / 0.19)
    angle = (-0.35, -2.6, -1.25, 2.7, -0.8, -1.9)[count % 6]
    far = look.size * (0.30 + 0.42 * (1 - (1 - q) ** 2))
    _ball(cr, math.cos(angle) * far, math.sin(angle) * far, look.size * 0.07 * (1 - 0.6 * q), look,
          (1 - q ** 3) * look.typing)


# ----------------------------------------------------------------------- orbit
def _orbit(cr, look: Look) -> None:
    """A small ringed planet on the target and its moon, the ring's prow the way it goes. The moon runs round while it
    waits, steps at every key, and is left behind in flight."""
    s, v = look.size, look.stretch
    close = 1 - 0.38 * look.press
    a = s * (0.60 + 0.48 * v) * close
    b = s * (0.17 - 0.05 * v) * close
    cx = -s * 0.46 * v                                       # the ring lags behind its planet
    at = math.pi                                             # the moon: behind, at rest
    if look.waiting:
        at -= math.remainder(look.since * 5.0, TAU) * look.waiting
    if look.typing:
        count, age = keystroke(look.since)
        at -= math.remainder((count + smooth(age / 0.11)) * TAU / 6, TAU) * look.typing

    def on(angle: float) -> Tuple[float, float]:
        return _bent([(cx + a * math.cos(angle), b * math.sin(angle))], look, 2 * a)[0]

    def ring(start: float, end: float, alpha: float = 1.0, close: bool = False) -> None:
        points = [on(start + (end - start) * i / 40) for i in range(41)]
        _line(cr, points, look, max(1.6, s * 0.055), alpha, close, _deep(look.fill), cairo.LINE_CAP_BUTT)

    def moon() -> None:
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        for i in range(9 if look.waiting else 0):            # the light it leaves on the ring
            _trace(cr, [on(at + 0.13 * i), on(at + 0.13 * (i + 1) + 0.02)], False)
            cr.set_source_rgba(1, 1, 1, look.waiting * (1 - i / 9) * look.alpha)
            cr.set_line_width(s * 0.12 * (1 - i / 11))
            cr.stroke()
        _ball(cr, *on(at), s * 0.095, look, color=_light(look.fill, 0.25))
    near = math.sin(at) > 0.05
    ring(0, TAU, close=True)
    fx, fy = on(0.0)                                         # its front: the ring ends in a prow
    _solid(cr, [(fx + s * 0.22, fy), (fx - s * 0.08, fy + s * 0.15), (fx - s * 0.01, fy),
                (fx - s * 0.08, fy - s * 0.15)], look, s * 0.2, rim=max(1.0, s * 0.03))
    if not near:
        moon()
    r = s * 0.23 * (1 + 0.22 * look.press + 0.14 * look.tap())
    _solid(cr, _ellipse(0, 0, r, r), look, r)
    if v < 0.4:                                              # its near side, before the planet
        ring(0.35, math.pi - 0.35, 1 - smooth(v / 0.4))
    cr.new_path()                                            # the point
    cr.arc(0, 0, max(1.3, s * 0.05), 0, TAU)
    cr.set_source_rgba(1, 1, 1, look.alpha)
    cr.fill()
    if near:
        moon()


def _orbit_wave(cr, look: Look, k: float) -> None:
    """It lets a ring go, slanted like its own, that widens until it is gone."""
    s, out = look.size, 1 - (1 - k) ** 2
    cr.save()
    cr.rotate(look.heading)
    _line(cr, _ellipse(0, 0, s * (0.45 + 0.90 * out), s * (0.20 + 0.62 * out)), look,
          s * 0.075 * (1 - 0.6 * k), 1 - smooth(k), True)
    cr.restore()


# ------------------------------------------------------------------------ kite
def _kite(cr, look: Look) -> None:
    """A paper kite, its nose on the target, and a tail with bows that streams in
    flight, curves in the turns and waves while it waits."""
    s, v = look.size, look.stretch
    flap = 0.30 * look.press - 0.16 * v
    if look.waiting:
        cr.rotate(0.13 * math.sin(look.since * 2.6) * look.waiting)
    if look.typing:
        cr.rotate(0.10 * look.tap() * (1 if keystroke(look.since)[0] % 2 else -1))
    nose = -_rim(s) / 2
    wing, back, half = -s * 0.33, -s * 0.86, s * 0.27 * (1 + flap)
    # the tail
    long = s * (0.70 + 0.80 * v)
    whole = -back + long
    phase = (math.remainder(look.since * 7.5, TAU) * look.waiting       # unwinds the short way
             + math.remainder(look.since * 16, TAU) * look.typing)
    high = s * (0.10 * (1 - 0.6 * v) + 0.05 * look.waiting + 0.03 * look.typing)
    tail = [(back - long * i / 24, high * math.sin(i / 24 * TAU * 0.80 - phase) * smooth(i / 14))
            for i in range(25)]
    tail = _bent(tail, look, whole)
    _line(cr, tail, look, max(1.4, s * 0.045), color=_deep(look.fill))
    for i in (12, 24):                                       # its bows
        (x0, y0), (x1, y1) = tail[i - 1], tail[i]
        cr.save()
        cr.translate(x1, y1)
        cr.rotate(math.atan2(y1 - y0, x1 - x0))
        w, h = s * 0.095, s * 0.10
        _solid(cr, [(-w, -h), (w, -h), (0, 0), (w, h), (-w, h), (0, 0)], _inked(look), 1.0, rim=max(1.0, s * 0.03))
        cr.restore()
    # the sail: four panels of folded paper
    outline = _bent([(nose, 0), (wing, half), (back, 0), (wing, -half)], look, whole)
    _solid(cr, outline, look, -back)
    middle = _bent([(wing, 0)], look, whole)[0]
    n, right, tailend, left = outline
    for a, b, rgb in ((n, left, _light(look.fill, 0.50)), (left, tailend, look.fill),
                      (n, right, _deep(look.fill)), (right, tailend, _deep(_deep(look.fill)))):
        _trace(cr, [a, b, middle])
        cr.set_source_rgba(*rgb, look.alpha)
        cr.fill()
    _trace(cr, outline)
    cr.set_source_rgba(*_INK, look.alpha)
    cr.set_line_width(_rim(s))
    cr.stroke()


def _kite_wave(cr, look: Look, k: float) -> None:
    """Scraps of coloured paper thrown up, tumbling."""
    s, out = look.size, 1 - (1 - k) ** 2.5
    for i in range(8):
        angle = REST + TAU * (i + 0.5) / 8
        far = s * (0.22 + (0.95 if i % 2 else 0.66) * out)
        cr.save()
        cr.translate(math.cos(angle) * far, math.sin(angle) * far)
        cr.rotate(angle + (3.0 if i % 2 else -2.4) * out)
        w, h = s * 0.12 * (1 - 0.45 * k), s * 0.075 * (1 - 0.45 * k)
        paper = replace(look, alpha=look.alpha * (1 - k ** 3),
                        fill=(_light(look.fill), look.fill, _deep(look.fill))[i % 3])
        _solid(cr, [(w, 0), (0, h), (-w, 0), (0, -h)], paper, s, rim=max(1.0, s * 0.03))
        cr.restore()


# ----------------------------------------------------------------------- quill
def _quill(cr, look: Look) -> None:
    """A feather whose nib is on the target: it writes when the companion types."""
    s, v = look.size, look.stretch
    if look.typing:                                          # the hand
        cr.rotate((0.10 * math.sin(look.since * 19) + 0.05 * math.sin(look.since * 11)) * look.typing)
    if look.waiting:
        cr.rotate(0.14 * math.sin(look.since * 2.4) * look.waiting)
    cr.rotate(0.10 * look.press)
    long = s * (1.30 + 0.32 * v)
    neck = s * 0.30
    fine = max(1.1, s * 0.03)
    own = -0.20 * (1 - 0.5 * v)                              # its natural curve

    def vane(side: int, share: float, tuck: float) -> Points:
        out = []
        for i in range(21):
            u = i / 20
            w = s * share * (1 - 0.22 * v) * math.sin(math.pi * u ** 0.72) ** 0.75 if 0 < u < 1 else 0.0
            if tuck and 0.52 < u < 0.64:                     # a barb has parted
                w *= 0.45 + 0.55 * abs(u - 0.58) / 0.06
            out.append((-neck - (long - neck) * u, side * w))
        return out
    upper, lower = vane(-1, 0.15, 0), vane(1, 0.25, 1)
    outline = _bent(upper + lower[::-1], look, long, own)
    shaft = _bent([(-s * 0.36 - (long * 0.93 - s * 0.36) * i / 16, 0) for i in range(17)], look, long, own)
    nib = _bent([(-fine / 2, 0), (-s * 0.27, s * 0.10), (-s * 0.42, s * 0.05),
                 (-s * 0.42, -s * 0.05), (-s * 0.27, -s * 0.10)], look, long, own)
    _solid(cr, nib, _inked(look), s * 0.36, rim=fine)                  # goes into the feather
    _solid(cr, outline, look, long)
    _trace(cr, _bent(upper + [(-neck, 0)], look, long, own))    # the lit half
    cr.set_source_rgba(*_light(look.fill, 0.45), look.alpha)
    cr.fill()
    if s >= 30:                                              # barbs
        cr.set_line_width(max(0.8, s * 0.018))
        cr.set_source_rgba(*_INK, 0.55 * look.alpha)
        for i in range(4, 17, 3):
            x, y = lower[i]
            _trace(cr, _bent([(x + s * 0.13, 0), (x, y * 0.8)], look, long, own), False)
            cr.stroke()
    _trace(cr, outline)
    cr.set_source_rgba(*_INK, look.alpha)
    cr.set_line_width(_rim(s))
    cr.stroke()
    _trace(cr, shaft, False)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(max(1.2, s * 0.04))
    cr.stroke()


_BLOT = (1.0, 0.66, 0.72, 0.58, 0.92, 0.60, 0.64, 0.86, 0.60, 0.70, 0.56, 0.98, 0.62)


def _quill_wave(cr, look: Look, k: float) -> None:
    """An ink blot, spreading at once and drying away, with a few specks."""
    s = look.size
    out = 1 - (1 - min(1.0, k * 1.6)) ** 3
    fade = 1 - smooth((k - 0.25) / 0.75)
    n = len(_BLOT)
    points = []
    for i in range(n * 5):
        u, i0 = (i % 5) / 5, i // 5
        f = smooth(u)
        r = s * 0.62 * out * (_BLOT[i0] * (1 - f) + _BLOT[(i0 + 1) % n] * f)
        points.append((r * math.cos(TAU * i / (n * 5)), r * math.sin(TAU * i / (n * 5))))
    ink = replace(look, fill=_deep(look.fill))
    _line(cr, points, ink, 0.8, fade, True)
    _trace(cr, points)
    cr.set_source_rgba(*ink.fill, 0.55 * fade * look.alpha)
    cr.fill()
    for angle, far in ((0.55, 0.95), (2.3, 0.88), (-1.2, 1.0), (-2.75, 0.92)):
        d = s * far * out
        _ball(cr, d * math.cos(angle), d * math.sin(angle), s * 0.06 * (1 - 0.5 * k), ink, fade)


def _quill_sign(cr, look: Look) -> None:
    """Typing: a line of handwriting runs out of the nib. Waiting: it writes « … »."""
    s = look.size
    if math.cos(look.heading) > 0:                           # on the side its body leaves free
        cr.scale(-1, 1)
    if look.typing:
        run = min(s * 1.05, look.since * s * 3.2)
        n = 72
        line = []
        for i in range(n + 1):
            d = run * i / n                                  # behind the nib, on the line
            t = look.since * 15 - d / s * 15
            grow = smooth(d / (s * 0.18))                    # it starts on the point exactly
            line.append((-d - 0.035 * s * grow * math.cos(t),
                         s * grow * (0.085 * math.sin(t) + 0.045 * math.sin(0.41 * t))))
        cr.push_group()
        _line(cr, line, look, max(1.4, s * 0.045), color=_deep(look.fill))
        cr.pop_group_to_source()
        g = cairo.LinearGradient(-run, 0, 0, 0)
        g.add_color_stop_rgba(0, 0, 0, 0, 0)
        g.add_color_stop_rgba(0.45, 0, 0, 0, look.typing)
        g.add_color_stop_rgba(1, 0, 0, 0, look.typing)
        cr.mask(g)
    if look.waiting:
        beat = (look.since * 1.7) % 2.0                      # one, two, three, wiped
        for i in range(3):
            shown = smooth((beat - 0.32 * i) / 0.2) * (1 - smooth((beat - 1.65) / 0.3))
            _ball(cr, -s * (0.82 - 0.26 * i), 0, s * 0.075 * shown, look, look.waiting * shown,
                  _deep(look.fill))


# ----------------------------------------------------------------------- arrow
def _arrow(cr, look: Look) -> None:
    """The classic arrowhead: its edge dark enough for a light page, its wings bent in a turn."""
    s = look.size
    lw = max(1.8, s * 0.072)
    points = [(-lw / 2, 0)] + [(px * s - lw / 2, py * s) for px, py in ((-1, 0.417), (-0.75, 0), (-1, -0.417))]
    _solid(cr, _bent(points, look, s), look, s, rim=lw)


def _arrow_wave(cr, look: Look, k: float) -> None:
    r = look.size * (0.17 + 0.95 * (1 - (1 - k) ** 2))
    _line(cr, _ellipse(0, 0, r, r), look, look.size * 0.06, 1 - k, True)


def _arrow_sign(cr, look: Look) -> None:
    """Beside it: a blinking text caret (typing) or three dots (waiting)."""
    s, u = look.size, max(1.0, look.size / 32)
    cr.save()
    aside = look.heading + math.pi - 1.125                   # off its body, whichever way that is
    cr.translate(0.9 * s * math.cos(aside), 0.9 * s * math.sin(aside))
    cr.scale(u, u)
    if look.typing and not int(look.since / 0.45) % 2:
        _line(cr, [(-3.5, -8), (3.5, -8), (0, -8), (0, 8), (-3.5, 8), (3.5, 8)], look, 2.0, look.typing)
    if look.waiting:
        for i in range(3):
            up = max(0.0, math.sin(look.since * 6 - i * 0.9))
            _ball(cr, -4 + i * 8, -3 * up, 2.4, look, look.waiting)
    cr.restore()


@dataclass(frozen=True)
class Style:
    label: str
    draw: Callable              # (cr, look), heading along +x
    wave: Callable              # (cr, look, 0..1): what a click sends out, upright
    sign: Optional[Callable]    # (cr, look): what typing / waiting adds, upright
    aim: str                    # "point" or "centre"
    length: float               # how far anything goes from the point, in sizes
    body: Tuple[float, float]   # its bulk: how far behind the point, and its radius, in sizes
    front: float                # and what surrounds the point itself
    arm: float                  # how far behind the point it turns about, in sizes


STYLES: Dict[str, Style] = {
    "goutte": Style(N_("Drop"), _drop, _drop_wave, _drop_sign, "point", 3.10, (0.75, 0.46), 0.10, 0.36),
    "comete": Style(N_("Comet"), _comet, _comet_wave, _comet_sign, "centre", 2.75, (0.85, 0.34), 0.35, 0.20),
    "orbite": Style(N_("Orbit"), _orbit, _orbit_wave, None, "centre", 1.75, (0.00, 0.90), 0.90, 0.00),
    "cerfvolant": Style(N_("Kite"), _kite, _kite_wave, None, "point", 2.95, (1.55, 0.20), 0.15, 0.36),
    "plume": Style(N_("Quill"), _quill, _quill_wave, _quill_sign, "point", 1.95, (1.20, 0.30), 0.20, 0.36),
    "fleche": Style(N_("Classic arrow"), _arrow, _arrow_wave, _arrow_sign, "point", 1.60, (0.90, 0.45), 0.10, 0.36),
}


def style(name: str) -> Style:
    return STYLES.get(name, STYLES[DEFAULT_STYLE])


def clamp_size(size) -> int:
    return int(max(SIZE_MIN, min(SIZE_MAX, size)))


def reach(name: str, size: float) -> int:
    """px around the point that hold everything the style draws, whatever it does."""
    return math.ceil(style(name).length * size) + 6


def arm(name: str, size: float) -> float:
    """px from the point back to the middle of the body, about which it turns to leave."""
    return style(name).arm * size


def hang(name: str, size: float, heading: float) -> Tuple[float, float]:
    """(above, below): px over and under the point that the body takes, on that heading."""
    st = style(name)
    behind, radius = st.body
    low = -math.sin(heading) * behind
    return max(st.front, radius - low) * size + 6, max(st.front, radius + low) * size + 6


def paint(cr, tip, *, name: str, size: float, color, heading: float = REST, speed: float = 0.0,
          bend: float = 0.0, kind: str = "", since: float = -1.0, busy: float = 0.0,
          alpha: float = 1.0, still: bool = False) -> None:
    """One frame of the cursor with its point on ``tip``. ``since``: s after arrival
    (-1 = still travelling); ``busy``: 0..1, how much the typing or the waiting goes on;
    ``alpha``: it comes and goes by growing on its point, not only by fading."""
    if alpha <= 0:
        return
    st = style(name)
    landed = since >= 0
    clicking = landed and kind in ("click", "double_click") and not still
    double = kind == "double_click"
    if landed and kind in ("type", "wait") and busy:
        work = 1.0 if still else smooth(since / 0.2) * smooth(busy)
    else:
        work = 0.0
    look = Look(fill=color, alpha=alpha, size=size, heading=heading,
                stretch=0.0 if still else speed_share(speed), bend=0.0 if still else bend,
                press=press_depth(since, double) if clicking else 0.0,
                typing=work if kind == "type" else 0.0, waiting=work if kind == "wait" else 0.0,
                since=_POSE if still else max(0.0, since))
    cr.save()
    cr.translate(*tip)
    grown = 0.55 + 0.45 * alpha
    cr.scale(grown, grown)
    if clicking:
        for began in (PRESS, PRESS + DOUBLE_GAP)[:1 + double]:
            k = (since - began) / RIPPLE
            if 0 <= k < 1:
                st.wave(cr, look, k)
    if work and st.sign:
        cr.save()
        st.sign(cr, look)
        cr.restore()
    cr.rotate(heading)
    pushed = 1 - 0.13 * look.press
    cr.scale(pushed, pushed)
    st.draw(cr, look)
    cr.restore()
