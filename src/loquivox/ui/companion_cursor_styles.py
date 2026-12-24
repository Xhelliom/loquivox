"""
The looks of the companion's cursor: pure cairo, no window, no timer.

The window (``companion_cursor``), the preview in Settings and the rendered
videos all paint through ``paint``, so what is chosen is what is shown.

Every style is drawn around the aimed point, at the origin, heading along +x
(its body trails toward -x), ``size`` px long. Two ways of showing the point:

* pointed (``aim == "point"``): the outer rim of the sharp end stops on it;
* centred (``aim == "centre"``): a dot sits on it, the drawing is symmetric.

A press scales about the origin, so the point never moves. Nothing is drawn
further than ``reach(style, size)`` from it, which is what the window is sized by.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, Tuple

import cairo

from loquivox.i18n import N_

TAU = 2 * math.pi
SIZE_MIN, SIZE_MAX, SIZE_DEFAULT, SIZE_STEP = 20, 72, 36, 2
DEFAULT_STYLE = "goutte"

PRESS = 0.07                 # s from arrival to the tip being down: "posed" fires then
RIPPLE = 0.32                # s
DOUBLE_GAP = 0.11            # s between the two presses of a double click

_INK = (0.97, 0.98, 1.0)
_DARK = (0.04, 0.07, 0.12)
REST = -3 * math.pi / 4      # heading of an upright cursor: the tip points up and left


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


@dataclass(frozen=True)
class Look:
    """What a style is asked to draw, besides where and which way."""
    fill: tuple
    alpha: float = 1.0
    size: float = SIZE_DEFAULT
    stretch: float = 0.0          # speed_share: 0 at rest
    press: float = 0.0
    kind: str = ""                # "type" / "wait" while it goes on, else ""
    since: float = 0.0            # s since arrival, for what moves while it lasts
    flash: float = -1.0           # s since the tip went down, -1 = no click

    def pulse(self) -> float:
        """A small beat while typing or waiting: 0 at rest and with animations off."""
        if not self.kind:
            return 0.0
        rate = 14.0 if self.kind == "type" else 4.0
        return 0.5 - 0.5 * math.cos(self.since * rate)


def _rim(size: float) -> float:
    return max(1.8, size * 0.065)


def _solid(cr, path: Callable, look: Look) -> None:
    """A filled shape that reads on light and on dark: dark halo, colour, white rim."""
    rim, a = _rim(look.size), look.alpha
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    path(cr)
    cr.set_source_rgba(*_DARK, 0.4 * a)
    cr.set_line_width(rim + 3)
    cr.stroke()
    path(cr)
    cr.set_source_rgba(*look.fill, a)
    cr.fill_preserve()
    cr.set_source_rgba(*_INK, a)
    cr.set_line_width(rim)
    cr.stroke()


def _dot(cr, x: float, y: float, r: float, look: Look, fill=None) -> None:
    """The mark of a centred style: white, ringed dark, its heart in ``fill``."""
    for radius, color, alpha in ((r + 1.5, _DARK, 0.75), (r, _INK, 1.0),
                                 (r * 0.55, fill or look.fill, 1.0)):
        cr.new_path()
        cr.arc(x, y, radius, 0, TAU)
        cr.set_source_rgba(*color, alpha * look.alpha)
        cr.fill()


def _glow(cr, x: float, y: float, r: float, rgb, alpha: float) -> None:
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *rgb, alpha)
    g.add_color_stop_rgba(1, *rgb, 0)
    cr.new_path()
    cr.arc(x, y, r, 0, TAU)
    cr.set_source(g)
    cr.fill()


# ------------------------------------------------------------------ the styles
def _arrow(cr, look: Look) -> None:
    """The classic arrowhead."""
    s = look.size
    lw = max(1.8, s * 0.072)

    def path(cr, dx: float) -> None:
        cr.new_path()
        cr.move_to(-lw / 2 - dx, dx)
        for px, py in ((-s, 0.417), (-0.75 * s, 0), (-s, -0.417)):
            cr.line_to(px - lw / 2 - dx, py * s + dx)
        cr.close_path()
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    path(cr, s / 10)                                  # a soft shadow, then the arrow
    cr.set_source_rgba(0, 0, 0, 0.28 * look.alpha)
    cr.fill()
    path(cr, 0.0)
    cr.set_source_rgba(*look.fill, look.alpha)
    cr.fill_preserve()
    cr.set_source_rgba(*_INK, look.alpha)
    cr.set_line_width(lw)
    cr.stroke()


def _drop(cr, look: Look) -> None:
    """A drop of water, its point on the target; it stretches as it flies."""
    s, v = look.size, look.stretch
    r = s * (0.31 - 0.07 * v) * (1 + 0.08 * look.pulse())
    length = s * (1.0 + 0.45 * v)                     # tip to the back of the belly
    tip = -_rim(s) / 2
    cx = tip - (length - r)
    half = math.asin(min(0.9, r / (length - r)))      # the flanks are tangent to the belly

    def path(cr) -> None:
        cr.new_path()
        cr.move_to(tip, 0)
        cr.arc(cx, 0, r, math.pi / 2 - half, 3 * math.pi / 2 + half)
        cr.close_path()
    _solid(cr, path, look)
    cr.new_path()                                     # a glint in the belly
    cr.arc(cx - r * 0.1, -r * 0.3, r * 0.26, 0, TAU)
    cr.set_source_rgba(*_INK, 0.85 * look.alpha)
    cr.fill()


def _comet(cr, look: Look) -> None:
    """A bright head on the target, a tail of light behind."""
    s, v = look.size, look.stretch
    head = s * 0.25 * (1 + 0.12 * look.pulse())
    tail = s * (1.0 + 0.7 * v)
    _glow(cr, 0, 0, head * 2.0, look.fill, 0.45 * look.alpha)
    for extra, color, alpha in ((2.0, _DARK, 0.45), (0.0, look.fill, 1.0)):
        g = cairo.LinearGradient(0, 0, -tail, 0)
        g.add_color_stop_rgba(0, *color, alpha * look.alpha)
        g.add_color_stop_rgba(0.55, *color, alpha * 0.8 * look.alpha)
        g.add_color_stop_rgba(1, *color, 0)
        cr.new_path()
        cr.move_to(0, -head - extra)
        cr.curve_to(-tail * 0.35, -head - extra, -tail * 0.6, -head * 0.15, -tail, 0)
        cr.curve_to(-tail * 0.6, head * 0.15, -tail * 0.35, head + extra, 0, head + extra)
        cr.close_path()
        cr.set_source(g)
        cr.fill()
    for k, side in ((0.55, 1), (0.78, -1), (0.96, 0.4)):      # embers along the tail
        cr.new_path()
        cr.arc(-tail * k, side * head * 0.8, max(1.2, head * 0.22 * (1.3 - k)), 0, TAU)
        cr.set_source_rgba(*look.fill, (1.1 - k) * look.alpha)
        cr.fill()
    _solid(cr, lambda c: (c.new_path(), c.arc(0, 0, head, 0, TAU)), look)
    _dot(cr, 0, 0, max(2.0, head * 0.42), look)


def _ring(cr, look: Look) -> None:
    """A ring around the target and a dot on it; a nib shows the way, a click closes it."""
    s, a = look.size, look.alpha
    r = s * 0.46 * (1 - 0.42 * look.press)
    wide = max(2.6, s * 0.1)
    cr.save()
    cr.scale(1 + 0.22 * look.stretch, 1 - 0.18 * look.stretch)        # leans into its course
    if look.kind == "wait":
        cr.rotate(look.since * 3.0)
        cr.set_dash([r * TAU / 6 * 0.65, r * TAU / 6 * 0.35])
    elif look.kind == "type":
        r *= 1 + 0.07 * look.pulse()
    for width, color, alpha in ((wide + 4.5, _DARK, 0.5), (wide + 2.4, _INK, 1.0),
                                (wide, look.fill, 1.0)):
        cr.new_path()
        cr.arc(0, 0, r, 0, TAU)
        cr.set_source_rgba(*color, alpha * a)
        cr.set_line_width(width)
        cr.stroke()
    cr.restore()
    if look.kind != "wait":                           # the nib, ahead on the ring
        base = r * (1 + 0.22 * look.stretch) + wide / 2
        _solid(cr, lambda c: (c.new_path(), c.move_to(base + s * 0.17, 0),
                              c.line_to(base, s * 0.14), c.line_to(base, -s * 0.14),
                              c.close_path()), look)
    _dot(cr, 0, 0, max(2.6, s * 0.09) * (1 + 0.5 * look.press), look)


def _spark(cr, look: Look) -> None:
    """A four-branched glint centred on the target; its long branch trails behind."""
    s = look.size
    swell = 1 + 0.12 * look.pulse()
    front, side, back = s * 0.46 * swell, s * 0.38 * swell, s * (0.82 + 0.6 * look.stretch)
    waist = s * 0.085

    def path(cr) -> None:
        points = ((front, 0), (0, side), (-back, 0), (0, -side))
        cr.new_path()
        cr.move_to(*points[0])
        for i in range(4):
            (x0, y0), (x1, y1) = points[i], points[(i + 1) % 4]
            qx, qy = math.copysign(waist, x0 + x1), math.copysign(waist, y0 + y1)
            cr.curve_to(qx, qy, qx, qy, x1, y1)
        cr.close_path()
    _glow(cr, 0, 0, s * 0.6, look.fill, 0.4 * look.alpha)
    _solid(cr, path, look)
    if look.flash >= 0 and look.flash < 0.2:          # a click: rays between the branches
        k = look.flash / 0.2
        for i in range(4):
            angle = math.pi / 4 + i * math.pi / 2
            c, n = math.cos(angle), math.sin(angle)
            for color, width in ((_DARK, 4.5), (_INK, 2.0)):
                cr.new_path()
                cr.move_to(c * s * (0.3 + 0.2 * k), n * s * (0.3 + 0.2 * k))
                cr.line_to(c * s * (0.5 + 0.25 * k), n * s * (0.5 + 0.25 * k))
                cr.set_line_width(width)
                cr.set_source_rgba(*color, (1 - k) * look.alpha)
                cr.stroke()
    _dot(cr, 0, 0, max(2.2, s * 0.085), look)


def _beam(cr, look: Look) -> None:
    """A streak of light ending in a point on the target, like a wand."""
    s, a = look.size, look.alpha
    length = s * (1.15 + 0.6 * look.stretch)
    wide = max(3.0, s * 0.13) * (1 + 0.35 * look.pulse() + 0.6 * look.press)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for extra, color, alpha in ((5.0, _DARK, 0.55), (2.4, look.fill, 1.0), (-wide * 0.55, _INK, 1.0)):
        g = cairo.LinearGradient(0, 0, -length, 0)
        g.add_color_stop_rgba(0, *color, alpha * a)
        g.add_color_stop_rgba(0.45, *color, alpha * a * 0.85)
        g.add_color_stop_rgba(1, *color, 0)
        cr.new_path()
        cr.move_to(0, 0)
        cr.line_to(-length, 0)
        cr.set_source(g)
        cr.set_line_width(wide + extra)
        cr.stroke()
    _glow(cr, 0, 0, s * 0.42, look.fill, 0.6 * a)
    _dot(cr, 0, 0, max(2.8, s * 0.135), look, fill=look.fill)


@dataclass(frozen=True)
class Style:
    label: str
    draw: Callable
    aim: str                    # "point" or "centre"
    length: float               # how far the body trails at most, in sizes
    below: float                # how low it hangs under the point at rest, in sizes
    above: float                # and how high it goes over it
    busy: Tuple[float, float]   # where the caret / dots go, from the point, in sizes


STYLES: Dict[str, Style] = {
    "goutte": Style(N_("Drop"), _drop, "point", 1.45, 0.95, 0.05, (0.95, -0.25)),
    "comete": Style(N_("Comet"), _comet, "centre", 1.70, 0.70, 0.50, (0.75, -0.55)),
    "anneau": Style(N_("Ring"), _ring, "centre", 0.80, 0.65, 0.80, (0.90, -0.70)),
    "eclat": Style(N_("Spark"), _spark, "centre", 1.42, 0.70, 0.55, (0.80, -0.55)),
    "trait": Style(N_("Light streak"), _beam, "centre", 1.75, 0.95, 0.35, (0.75, -0.55)),
    "fleche": Style(N_("Classic arrow"), _arrow, "point", 1.12, 0.90, 0.10, (0.85, -0.30)),
}


def style(name: str) -> Style:
    return STYLES.get(name, STYLES[DEFAULT_STYLE])


def clamp_size(size) -> int:
    return int(max(SIZE_MIN, min(SIZE_MAX, size)))


# ------------------------------------------------------------- what goes around
def _indicator_scale(size: float) -> float:
    return max(1.0, size / 32)


def paint_ripple(cr, since: float, rgb, size: float, alpha: float) -> None:
    k = since / RIPPLE
    if not 0 <= k < 1:
        return
    u = size / 24
    radius = 4 * u + 24 * u * (1 - (1 - k) ** 2)
    thick = max(1.0, size / 40)
    for color, width, a in ((_DARK, 6.0, 0.35), (_INK, 4.5, 1.0), (rgb, 2.5, 1.0)):
        cr.new_path()
        cr.set_source_rgba(*color, a * (1 - k) * alpha)
        cr.set_line_width(width * thick)
        cr.arc(0, 0, radius, 0, TAU)
        cr.stroke()


def paint_busy(cr, kind: str, since: float, rgb, size: float, spot, alpha: float,
               still: bool) -> None:
    """Beside the upright cursor: a blinking text caret (typing) or three dots (waiting)."""
    u = _indicator_scale(size)
    cr.save()
    cr.translate(spot[0] * size, spot[1] * size)
    cr.scale(u, u)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    if kind == "type" and (still or not int(since / 0.45) % 2):
        for color, width, a in ((_DARK, 6.5, 0.45), (_INK, 4.5, 1.0), (rgb, 2.2, 1.0)):
            cr.new_path()
            cr.set_source_rgba(*color, a * alpha)
            cr.set_line_width(width)
            cr.move_to(0, -8)
            cr.line_to(0, 8)
            for end in (-8, 8):
                cr.move_to(-3.5, end)
                cr.line_to(3.5, end)
            cr.stroke()
    elif kind == "wait":
        for i in range(3):
            up = 0.0 if still else max(0.0, math.sin(since * 6 - i * 0.9))
            for radius, color, a in ((4.4, _DARK, 0.45), (3.3, _INK, 1.0), (2.4, rgb, 1.0)):
                cr.new_path()
                cr.arc(-4 + i * 8, -3 * up, radius, 0, TAU)
                cr.set_source_rgba(*color, a * alpha)
                cr.fill()
    cr.restore()


def reach(name: str, size: float) -> int:
    """px around the point that hold the body at any heading, the ripple and the busy mark."""
    st = style(name)
    u = _indicator_scale(size)
    ripple = 28 * size / 24 + 3 * max(1.0, size / 40)
    busy = max(abs(st.busy[0]), abs(st.busy[1])) * size + 17 * u
    return math.ceil(max(st.length * size + 4, ripple, busy)) + 3


def paint(cr, tip, *, name: str, size: float, colors, heading: float = REST, speed: float = 0.0,
          kind: str = "", since: float = -1.0, busy: bool = False, alpha: float = 1.0,
          still: bool = False) -> None:
    """One frame of the cursor with its point on ``tip``. ``since``: s after arrival
    (-1 = still travelling); ``busy``: the typing or the waiting goes on."""
    st = style(name)
    fill, ring = colors
    clicking = kind in ("click", "double_click") and not still and since >= 0
    double = kind == "double_click"
    working = kind if busy and kind in ("type", "wait") and since >= 0 else ""
    cr.save()
    cr.translate(*tip)
    press = 0.0
    flash = -1.0
    if clicking:
        press = press_depth(since, double)
        flash = since - PRESS
        if double and flash >= DOUBLE_GAP:
            flash -= DOUBLE_GAP
        paint_ripple(cr, since - PRESS, ring, size, alpha)
        if double:
            paint_ripple(cr, since - PRESS - DOUBLE_GAP, ring, size, alpha)
    if working:
        paint_busy(cr, working, since, ring, size, st.busy, alpha, still)
    cr.rotate(heading)
    cr.scale(1 - 0.2 * press, 1 - 0.2 * press)
    st.draw(cr, Look(fill=fill, alpha=alpha, size=size, stretch=0.0 if still else speed_share(speed),
                     press=press, kind="" if still else working,
                     since=max(0.0, since), flash=flash))
    cr.restore()
