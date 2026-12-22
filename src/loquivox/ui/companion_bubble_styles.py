"""
The companion's other looks beside the shipped drop: three sci-fi mock-ups, ``signal``, ``orbe`` and ``regard``.

Same frame as the bubble (``SIZE`` window, ``DROP`` body, the same ``Look`` fed
by the same springs), so a style is a drop-in for ``paint``. The shipped look,
``goutte``, stays the default until the operator picks another one:

    LOQUIVOX_BUBBLE_STYLE=reacteur loquivox
    python -m loquivox.ui.companion_bubble --demo --style radar [--state idle]
    python -m loquivox.ui.companion_bubble --gallery   # all side by side (goutte included)
    python -m loquivox.ui.companion_bubble --frames DIR  # PNG frames for the GIFs

Every state reads from motion as well as colour: standby turns and breathes
slowly, a cloud session ticks faster, listening turns one way and draws in,
speaking turns the other and pushes out, thinking adds the drop's circling arc,
silent is still (``look.amp`` = 0
freezes every clock here). Spin rates integrate (``Rig``) so a change of state
never makes a ring jump.

``signal`` reads from SHAPE instead: a dark disc with one pictogram per state
(dot, three dots, bars, wave, crescent) that crossfade (``Rig.w``), a ring that
says the cost, its own stowed tab and a slow standby. ``orbe`` is a pearl of
light whose matter drifts, whirls (thinking adds a comet on its rim), gathers
while rings come in (listening) or pushes out with rings leaving (speaking); it
shares those weights and clocks, as does ``regard``, a character with two eyes
whose blue face never turns red (a coral ring says the cost) and which leans out
of the edge when stowed. A theme says all that in its ``Theme``; what it leaves
out is the drop's.
"""
from __future__ import annotations

import colorsys
import math
import os
import random
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Dict, Mapping, Optional

import cairo

from loquivox.ui import companion_bubble as cb
from loquivox.ui.companion_bubble import DROP, SIZE, SILENT_ALPHA, STATES, Look, wave_dir

R = DROP / 2
TAU = 2 * math.pi
DEFAULT_STYLE = "goutte"
SPIN = {"idle": 0.25, "cloud": 0.7, "listening": 1.4, "thinking": 0.5, "speaking": -1.4,
        "silent": 0.0}  # rad/s
DEMO_STATES = ("idle", "cloud", "listening", "thinking", "speaking", "silent")
FADE_TAU = 0.11       # s, time constant of the state weights (``Rig.w``)


class Rig:
    """The clocks a style integrates from ``look`` (one per drawing surface)."""

    def __init__(self) -> None:
        self.t = None
        self.spin = self.spin2 = self.breath = self.rise = 0.0
        self.w: Dict[str, float] = {}       # one weight per state, for themes that crossfade shapes
        self.clock = self.sig_spin = self.sig_breath = 0.0       # signal's, orbe's and regard's clocks
        self.ripple = 0.0                   # orbe's rings: forward = leaving, backward = coming in
        rnd = random.Random(7)
        self.parts = [(rnd.uniform(-.8, .8), rnd.random(), rnd.uniform(.5, 1.2), rnd.uniform(.7, 1.5))
                      for _ in range(14)]

    def step(self, look: Look, t: float, snap: bool = False) -> None:
        """``snap``: no crossfade (GTK animations off: no timer would finish it)."""
        gap = 0.0 if self.t is None else max(0.0, t - self.t)
        dt = min(0.1, gap)
        self.t = t
        # a late frame (slow standby, no timer) advances a fade by one step only, never skips it
        k = 1 - math.exp(-min(0.05, gap) / FADE_TAU)
        if snap or not self.w:
            self.w = {s: float(s == look.state) for s in STATES}
        else:
            for s in self.w:
                self.w[s] += ((s == look.state) - self.w[s]) * k
        # these clocks run true across the gaps of a slow standby (signal: 4 fps)
        slow = min(0.3, gap) * look.amp
        w = self.w
        busy = w["cloud"] + w["thinking"]
        talk = w["listening"] + w["speaking"]
        self.clock += slow
        self.sig_spin += slow * (0.35 * w["idle"] + 3.4 * busy + 0.9 * talk)
        self.sig_breath += slow * (0.9 + 0.9 * (busy + talk))
        self.ripple += slow * (0.9 + 0.8 * look.level) * (w["speaking"] - w["listening"])
        rate = SPIN[look.state] * (1 + 3 * look.level) * look.amp
        self.spin += rate * dt
        self.spin2 -= 0.6 * rate * dt
        self.breath += dt * (1.9 if look.state == "cloud" else 0.9) * look.amp
        self.rise += dt * (0.12 + 0.8 * look.level) * look.amp

    def breathe(self, look: Look) -> float:
        return 0.5 + 0.5 * math.sin(self.breath) * look.amp


def _dir(look: Look) -> int:
    """+1 pushes out (speaking), -1 draws in (listening), 0 otherwise."""
    return {"speaking": 1, "listening": -1}.get(look.state, 0)


def _light(rgb, w: float = 0.55):
    return tuple(c + (1 - c) * w for c in rgb)


def _begin(cr: cairo.Context, look: Look, clear: bool = True) -> None:
    if clear:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
    cr.push_group()
    cr.translate(SIZE / 2, SIZE / 2)
    cr.rotate(look.angle)
    cr.scale(look.scale * (1 + look.stretch), look.scale / (1 + look.stretch))
    cr.rotate(-look.angle)


def _end(cr: cairo.Context, look: Look, thinking: bool = True) -> None:
    if thinking:
        cb.paint_thinking(cr, look)
    cr.pop_group_to_source()
    cr.paint_with_alpha(look.opacity)


def _disc(cr, radius, alpha=0.55, tint=(0.04, 0.07, 0.12)) -> None:
    """The dark glass behind the instruments: they stay legible on a light desktop."""
    g = cairo.RadialGradient(0, 0, radius * .2, 0, 0, radius)
    g.add_color_stop_rgba(0, *tint, alpha * .6)
    g.add_color_stop_rgba(1, *tint, alpha)
    cr.set_source(g)
    cr.arc(0, 0, radius, 0, TAU)
    cr.fill()


def _glow(cr, rgb, radius, alpha) -> None:
    g = cairo.RadialGradient(0, 0, 0, 0, 0, radius)
    g.add_color_stop_rgba(0, *_light(rgb, .6), alpha)
    g.add_color_stop_rgba(.45, *rgb, alpha * .55)
    g.add_color_stop_rgba(1, *rgb, 0)
    cr.set_source(g)
    cr.arc(0, 0, radius, 0, TAU)
    cr.fill()


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _capsule(cr, x, y, w, h) -> None:
    r = min(w, h) / 2
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def _shadow(cr, radius: float, alpha: float) -> None:
    """A drop shadow in one gradient: no steps on a light desktop."""
    g = cairo.RadialGradient(0, 3, radius * .6, 0, 3, radius + 11)
    g.add_color_stop_rgba(0, 0, 0, 0, alpha)
    g.add_color_stop_rgba(.45, 0, 0, 0, alpha * .45)
    g.add_color_stop_rgba(1, 0, 0, 0, 0)
    cr.set_source(g)
    cr.arc(0, 3, radius + 11, 0, TAU)
    cr.fill()


# ---------------------------------------------- toward the companion's cursor
LEANING = ("goutte", "orbe", "plasma")     # they stretch a little toward it
_LEAN = 0.09                               # share of the drop, at a full gaze


def _lean(cr, look: Look) -> None:
    """Stretch toward ``look.gaze``, the far side staying where it is (SIZE box)."""
    gx, gy = look.gaze
    g = math.hypot(gx, gy)
    if g < 1e-3:
        return
    k = _LEAN * min(1.0, g)
    cr.translate(SIZE / 2, SIZE / 2)
    cr.rotate(math.atan2(gy, gx))
    cr.translate(-R, 0)
    cr.scale(1 + k, 1 - k * 0.45)
    cr.translate(R, 0)
    cr.rotate(-math.atan2(gy, gx))
    cr.translate(-SIZE / 2, -SIZE / 2)


def _lit_side(cr, look: Look) -> None:
    """reacteur: the side facing the cursor lights up, inside the disc."""
    gx, gy = look.gaze
    g = math.hypot(gx, gy)
    if g < 1e-3:
        return
    x, y = gx / g * R * 0.85, gy / g * R * 0.85
    light = cairo.RadialGradient(x, y, 0, x, y, R * 1.05)
    rgb = _light(look.rgb, .45)
    light.add_color_stop_rgba(0, *rgb, 0.80 * min(1.0, g) * look.alpha)
    light.add_color_stop_rgba(1, *rgb, 0)
    cr.save()
    cr.new_path()
    cr.arc(0, 0, R + 1, 0, TAU)
    cr.clip()
    cr.set_operator(cairo.OPERATOR_ADD)
    cr.set_source(light)
    cr.paint()
    cr.restore()
    cr.set_line_width(2.2)                  # and its rim on that side
    cr.set_source_rgba(*_light(look.rgb, .7), min(1.0, g) * look.alpha)
    a = math.atan2(gy, gx)
    cr.new_path()
    cr.arc(0, 0, R + 1.2, a - 0.75, a + 0.75)
    cr.stroke()


# --------------------------------------------------------------- 2. reacteur
def reacteur(cr, look: Look, rig: Rig) -> None:
    """Energy core: a glowing heart in three rings of segments that part when it speaks."""
    _begin(cr, look)
    d, lv, a = _dir(look), look.level, look.alpha
    _disc(cr, R + 1)
    _glow(cr, look.rgb, R * (0.62 + 0.14 * rig.breathe(look) + 0.28 * lv), 0.95 * a)
    cr.set_source_rgba(1, 1, 1, 0.9 * a)
    cr.arc(0, 0, 2.2 + 2.5 * lv + 1.2 * rig.breathe(look), 0, TAU)
    cr.fill()
    col = _light(look.rgb, .5)
    for rad, n, width, k in ((.58, 6, 3.2, 1.0), (.78, 8, 2.4, -1.3), (.97, 12, 1.6, 0.7)):
        seg = TAU / n
        gap = min(seg * .85, seg * .22 + 1.5 * lv)       # the segments part with the voice
        rr = R * rad + d * lv * 3.5 - (1.5 * lv if d < 0 else 0)
        cr.set_line_width(width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_source_rgba(*col, 0.92 * a)
        for i in range(n):
            a0 = rig.spin * k + i * seg + gap / 2
            cr.new_sub_path()
            cr.arc(0, 0, rr, a0, a0 + seg - gap)
        cr.stroke()
    cr.set_source_rgba(1, 1, 1, 0.22 * a)               # 1 px rim
    cr.set_line_width(1)
    cr.arc(0, 0, R + .5, 0, TAU)
    cr.stroke()
    _lit_side(cr, look)
    _end(cr, look)


# -------------------------------------------------------------------- 3. radar
def radar(cr, look: Look, rig: Rig) -> None:
    """HUD: graduated bezel, a sweep that fades behind it, a circular voice trace round the core."""
    _begin(cr, look)
    d, lv, a = _dir(look), look.level, look.alpha
    col = _light(look.rgb, .45)
    _disc(cr, R + 1, .6)
    cr.set_source_rgba(*col, 0.75 * a)                  # bezel
    cr.set_line_width(1.1)
    cr.arc(0, 0, R - .5, 0, TAU)
    cr.stroke()
    cr.set_line_width(1)
    for i in range(36):                                 # graduations, slowly counter-turning
        ang = i * TAU / 36 + rig.spin2 * .3
        l = 4.5 if i % 9 == 0 else 2.2
        cr.move_to((R - 1) * math.cos(ang), (R - 1) * math.sin(ang))
        cr.line_to((R - 1 - l) * math.cos(ang), (R - 1 - l) * math.sin(ang))
        cr.set_source_rgba(*col, (0.8 if i % 9 == 0 else .4) * a)
        cr.stroke()
    cr.set_source_rgba(*col, 0.28 * a)                  # inner range ring and cross hair
    cr.arc(0, 0, R * .62, 0, TAU)
    cr.stroke()
    for ang in (0, math.pi / 2):
        cr.move_to(-R * .8 * math.cos(ang), -R * .8 * math.sin(ang))
        cr.line_to(R * .8 * math.cos(ang), R * .8 * math.sin(ang))
    cr.stroke()
    sign = -1 if look.state == "speaking" else 1
    head = rig.spin * 2
    gx, gy = look.gaze
    g = min(1.0, math.hypot(gx, gy))
    if g > 1e-3:        # the sweep points at the cursor, still swinging the state's way
        aimed = math.atan2(gy, gx) + 0.35 * math.sin(rig.spin * 3)
        head += ((aimed - head + math.pi) % TAU - math.pi) * g
    for i in range(22):                                 # sweep: 22 wedges of decaying alpha
        a0 = head - sign * i * .075
        cr.move_to(0, 0)
        (cr.arc if sign > 0 else cr.arc_negative)(0, 0, R - 5, a0 - sign * .075, a0)
        cr.close_path()
        cr.set_source_rgba(*look.rgb, 0.4 * (1 - i / 22) ** 1.6 * a)
        cr.fill()
    cr.move_to(0, 0)                                    # the sweep's leading edge
    cr.line_to((R - 5) * math.cos(head), (R - 5) * math.sin(head))
    cr.set_source_rgba(*_light(look.rgb, .7), 0.9 * a)
    cr.set_line_width(1.2)
    cr.stroke()
    base = 11 + 1.5 * rig.breathe(look) + d * lv * 2     # the voice, as a ring that wobbles
    amp = 0.6 + 8 * lv
    ph0, ph1 = look.phase
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for j in range(72):
        ang = j * TAU / 72
        rr = base + amp * look.amp * (.55 * math.sin(5 * ang + ph0) + .35 * math.sin(9 * ang - ph1))
        (cr.move_to if j == 0 else cr.line_to)(rr * math.cos(ang), rr * math.sin(ang))
    cr.close_path()
    cr.set_source_rgba(1, 1, 1, 0.9 * a)
    cr.set_line_width(1.5)
    cr.stroke()
    cr.set_source_rgba(*_light(look.rgb, .7), 0.95 * a)
    cr.arc(0, 0, 2.2 + rig.breathe(look), 0, TAU)
    cr.fill()
    _end(cr, look)


# ------------------------------------------------------------------- 4. plasma
_N = 90
_PTS = [(math.cos(i * 2.39996) * math.sqrt(1 - y * y), y, math.sin(i * 2.39996) * math.sqrt(1 - y * y))
        for i in range(_N) for y in [1 - 2 * (i + .5) / _N]]


def plasma(cr, look: Look, rig: Rig) -> None:
    """A sphere of light points that bulges and ripples with the voice."""
    _begin(cr, look)
    d, lv, a = _dir(look), look.level, look.alpha
    _glow(cr, look.rgb, R * (.95 + .1 * rig.breathe(look) + .3 * lv), (0.35 + .25 * lv) * a)
    cs, sn = math.cos(rig.spin), math.sin(rig.spin)
    tc, ts = math.cos(.5), math.sin(.5)
    ph0, ph1 = look.phase
    dots = []
    for x0, y0, z0 in _PTS:
        k = 1 + .05 * rig.breathe(look) + lv * .7 * math.sin(4 * x0 + ph0) * math.cos(3 * y0 - ph1) \
            + d * lv * .12
        x, z = x0 * cs + z0 * sn, -x0 * sn + z0 * cs
        y, z = y0 * tc - z * ts, y0 * ts + z * tc
        dots.append((z, x * k * (R - 3), y * k * (R - 3)))
    col = _light(look.rgb, .45)
    for z, x, y in sorted(dots):                         # far to near
        depth = (z + 1) / 2
        cr.set_source_rgba(*col, (0.18 + 0.82 * depth) * a)
        cr.arc(x, y, 0.8 + 1.2 * depth, 0, TAU)
        cr.fill()
    _end(cr, look)


# ------------------------------------------------------------------ 5. signal
_SIG_BLUE, _SIG_CORAL, _SIG_SLATE = cb._BLUE, (0.957, 0.357, 0.325), (0.56, 0.59, 0.64)
_SIG_INK = (0.97, 0.98, 1.0)
_TAB_LEN, _TAB_HALF = 40.0, 7.0      # the stowed tab at the drop's default size, px


def _sig_colour(w):
    """(rgb, share of "a cloud session is open"): the colour follows the same weights as the shapes."""
    cloud = w["cloud"] + w["thinking"] + w["listening"] + w["speaking"]
    return tuple(_SIG_BLUE[i] * w["idle"] + _SIG_CORAL[i] * cloud + _SIG_SLATE[i] * w["silent"]
                 for i in range(3)), cloud


@contextmanager
def _glyph(cr, weight: float):
    """A pictogram grows and fades in with its state's weight; yields its alpha."""
    cr.save()
    a = _smooth(weight)
    k = 0.7 + 0.3 * a
    cr.scale(k, k)
    cr.set_source_rgba(*_SIG_INK, a)
    cr.new_path()
    yield a
    cr.restore()


def signal(cr, look: Look, rig: Rig) -> None:
    """A dark disc, one white pictogram per state (dot, three dots, bars, wave, crescent);
    the ring says the cost: thin and blue on local standby, thick and coral once a cloud
    session is open. "thinking" breaks that ring into a turning arc."""
    _begin(cr, look)
    w, lv, t = rig.w, look.level, rig.clock
    c, cloud = _sig_colour(w)
    think, listen, speak = w["thinking"], w["listening"], w["speaking"]
    dots = w["cloud"] + think
    _shadow(cr, R, .34)
    g = cairo.LinearGradient(0, -R, 0, R)
    g.add_color_stop_rgba(0, 0.130, 0.145, 0.175, 0.97)
    g.add_color_stop_rgba(1, 0.060, 0.068, 0.085, 0.97)
    cr.set_source(g)
    cr.arc(0, 0, R, 0, TAU)
    cr.fill()
    cr.set_line_width(1)
    cr.set_source_rgba(1, 1, 1, 0.16)
    cr.arc(0, 0, R - 0.5, 0, TAU)
    cr.stroke()
    cr.set_line_cap(cairo.LINE_CAP_ROUND)                        # the cost ring
    rr = R - 3.6
    cr.set_line_width(1.4 * w["idle"] + 3.0 * cloud + 1.2 * w["silent"])
    cr.set_source_rgba(*c, 0.55 * w["idle"] + (0.30 + 0.70 * (1 - think)) * cloud + 0.35 * w["silent"])
    cr.arc(0, 0, rr, 0, TAU)
    cr.stroke()
    if think > 0.01:
        cr.set_source_rgba(*_light(c, 0.15), think)
        a0 = rig.sig_spin * 1.3
        cr.arc(0, 0, rr, a0, a0 + 1.9 + 0.5 * math.sin(t * 2.1))
        cr.stroke()
    if cloud > 0.01 and lv > 0.01:                               # it breathes with the voice
        cr.set_line_width(1.2)
        cr.set_source_rgba(*c, min(1.0, 0.45 * lv * (speak + listen)))
        cr.arc(0, 0, R + 1.5 + 4.5 * lv * (speak + 0.3 * listen), 0, TAU)
        cr.stroke()
    if w["idle"] > 0.01:                                         # standby: a breathing dot
        with _glyph(cr, w["idle"]) as a:
            s = math.sin(rig.sig_breath)
            cr.set_source_rgba(*_light(c, 0.45), a * (0.80 + 0.20 * s))
            cr.arc(0, 0, 3.3 + 0.5 * s, 0, TAU)
            cr.fill()
    if dots > 0.01:                                              # waiting: three rolling dots
        with _glyph(cr, dots):
            for i in range(3):
                cr.arc((i - 1) * 8.5, -3.2 * max(0.0, math.sin(t * 5.2 - i * 0.95)), 2.5, 0, TAU)
                cr.fill()
    if listen > 0.01:                                            # what comes in: five bars
        with _glyph(cr, listen):
            for i, prof in enumerate((0.45, 0.80, 1.0, 0.70, 0.40)):
                h = 3.4 + 22 * lv * prof * (0.62 + 0.38 * math.sin(t * (9 + 2.3 * i) + i * 1.7))
                _capsule(cr, (i - 2) * 6.2 - 1.7, -h / 2, 3.4, h)
                cr.fill()
    if speak > 0.01:                                             # what goes out: a running wave
        with _glyph(cr, speak):
            cr.set_line_width(2.8)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            amp = 1.0 + 9.5 * lv
            for j in range(33):
                x = -15 + 30 * j / 32
                y = amp * math.sin(math.pi * j / 32) ** 1.3 * math.sin(x * 0.42 - t * 9)
                (cr.move_to if j == 0 else cr.line_to)(x, y)
            cr.stroke()
    if w["silent"] > 0.01:                                       # muted: a crescent
        with _glyph(cr, w["silent"]) as a:
            cr.set_source_rgba(0.80, 0.83, 0.88, a)
            cr.translate(-2.0, 1.2)
            cr.arc(0, 0, 10.5, 0, TAU)
            cr.clip()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.arc(0, 0, 10.5, 0, TAU)
            cr.new_sub_path()
            cr.arc(5.2, -4.4, 8.8, 0, TAU)
            cr.fill()
    _end(cr, look, thinking=False)       # signal's own ring and dots say it


def signal_tab_length(unit: float) -> float:
    return _TAB_LEN * unit


def signal_tab(cr, look: Look, rig: Rig, unit: float) -> None:
    """Stowed: a dark capsule astride the screen edge, a stroke in the state's colour that
    lengthens with the voice. Origin on the edge, -x into the screen."""
    c, cloud = _sig_colour(rig.w)
    length = signal_tab_length(unit)
    half, k = _TAB_HALF * unit, unit
    _capsule(cr, -half, -length / 2, 2 * half, length)
    cr.set_source_rgba(0.075, 0.085, 0.105, 0.97)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.18)
    cr.set_line_width(1)
    cr.stroke()
    voice = min(1.0, cloud * (0.35 + 0.25 * math.sin(rig.sig_breath * 1.6) + 0.6 * look.level))
    n = max(9 * unit, (length - 14 * unit) * (0.35 + 0.65 * max(0.0, voice)))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_width(2.6 * k)
    cr.set_source_rgba(*c, min(1.0, 0.75 + 0.25 * cloud))
    cr.move_to(-3.3 * k, -n / 2)
    cr.line_to(-3.3 * k, n / 2)
    cr.stroke()


# -------------------------------------------------------------------- 6. orbe
def _dark(rgb, w: float):
    return tuple(c * (1 - w) for c in rgb)


def _hue(rgb, dh: float, ds: float, dv: float):
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    return colorsys.hsv_to_rgb((h + dh) % 1, min(1, s * ds), min(1, v * dv))


def _blob(cr, x: float, y: float, radius: float, rgb, alpha: float) -> None:
    """Light added to the clip: full at (x, y), gone at ``radius``."""
    g = cairo.RadialGradient(x, y, 0, x, y, radius)
    g.add_color_stop_rgba(0, *rgb, alpha)
    g.add_color_stop_rgba(1, *rgb, 0)
    cr.set_source(g)
    cr.paint()


def orbe(cr, look: Look, rig: Rig) -> None:
    """A pearl of light: its matter drifts on standby, whirls while a session opens or
    thinks (a comet then runs on the rim), gathers to a core lit by the voice while rings
    come in (listening), pushes to the edge while rings leave (speaking), and lies matt,
    still and struck through when muted. The colour says the cost."""
    _begin(cr, look)
    w, lv = rig.w, look.level
    c, _cloud = _sig_colour(w)
    think, listen, speak, silent = w["thinking"], w["listening"], w["speaking"], w["silent"]
    busy, live = w["cloud"] + think, 1 - silent
    rad = R * (1 + 0.02 * math.sin(rig.sig_breath) * live + speak * 0.07 * lv - listen * 0.045 * lv)
    for i in range(2):                                           # the rings
        p = (rig.ripple * 0.75 + i / 2) % 1.0
        a = math.sin(math.pi * p) * (0.20 + 0.50 * lv) * (speak + listen)
        if a > 0.01:
            cr.set_source_rgba(*_light(c, 0.25), min(1.0, a))
            cr.set_line_width(1.6)
            cr.arc(0, 0, rad + 1.5 + p * 11.5, 0, TAU)
            cr.stroke()
    _shadow(cr, rad, .30)
    cr.save()
    cr.arc(0, 0, rad, 0, TAU)
    cr.clip()
    g = cairo.RadialGradient(-rad * .32, -rad * .38, rad * .08, 0, 0, rad * 1.05)
    g.add_color_stop_rgb(0, *_light(c, 0.18))
    g.add_color_stop_rgb(0.55, *_dark(c, 0.18))
    g.add_color_stop_rgb(1, *_dark(c, 0.55))
    cr.set_source(g)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_ADD)
    if live > 0.01:                                              # the matter: three drifting glows
        rho = rad * (0.44 * w["idle"] + 0.60 * busy + 0.30 * (1 - lv) * listen
                     + (0.30 + 0.45 * lv) * speak + 0.30 * silent)
        for i, col in enumerate((_hue(c, 0.07, 1.0, 1.15), _hue(c, -0.09, 0.9, 1.1), _light(c, 0.55))):
            ang = rig.sig_spin * (1.0, -0.7, 1.35)[i] + i * 2.2
            _blob(cr, rho * math.cos(ang), rho * math.sin(ang) * 0.9, rad * (0.80 - 0.12 * i), col,
                  (0.62 - 0.1 * i) * live)
    if listen > 0.01:                                            # the core takes your voice
        _blob(cr, 0, 0, rad * (0.30 + 0.55 * lv), (1, 1, 1), min(1.0, listen * (0.25 + 0.65 * lv)))
    cr.set_operator(cairo.OPERATOR_OVER)
    if think > 0.01:                                             # a comet on the rim: "working"
        cr.set_line_width(2.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        head = rig.sig_spin * 1.25
        for i in range(14):
            cr.set_source_rgba(1, 1, 1, think * 0.9 * (1 - i / 14) ** 1.5)
            cr.arc(0, 0, rad - 4.2, head - (i + 1) * 0.13, head - i * 0.13 + 0.02)
            cr.stroke()
    _blob(cr, -rad * .30, -rad * .46, rad * .62, (1, 1, 1), 0.42)     # the highlight
    if silent > 0.01:                                            # muted: struck through
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(2.6)
        cr.set_source_rgba(1, 1, 1, 0.85 * silent)
        d = 8.5 * _smooth(silent)
        cr.move_to(-d, d)
        cr.line_to(d, -d)
        cr.stroke()
    cr.restore()
    cr.set_line_width(1)
    cr.set_source_rgba(1, 1, 1, 0.30)
    cr.arc(0, 0, rad - 0.5, 0, TAU)
    cr.stroke()
    cr.set_source_rgba(0, 0, 0, 0.22)
    cr.arc(0, 0, rad + 0.5, 0, TAU)
    cr.stroke()
    _end(cr, look, thinking=False)       # the comet says it


_ORB_LEN, _ORB_SWELL = 34.0, 8.0     # the stowed tab at rest and what a session adds, px
_ORB_PEAK = 1.2                      # the largest ``pulse`` of orbe_tab
_ORB_REACH = 16 + 8 * _ORB_PEAK      # how far its halo goes into the screen, px


def orbe_tab_length(unit: float) -> float:
    return (_ORB_LEN + _ORB_SWELL * _ORB_PEAK) * unit


def orbe_tab(cr, look: Look, rig: Rig, unit: float) -> None:
    """Stowed: a bead of the pearl astride the screen edge in a halo, both swelling with
    a session and the voice. Origin on the edge, -x into the screen."""
    c, cloud = _sig_colour(rig.w)
    pulse = max(0.0, min(_ORB_PEAK, cloud * (0.35 + 0.35 * math.sin(rig.sig_breath * 1.6) + 0.5 * look.level)))
    length = (_ORB_LEN + _ORB_SWELL * pulse) * unit
    half = (6 + 2 * pulse) * unit
    cr.save()
    cr.scale((16 + 8 * pulse) * unit, (16 + 8 * pulse) * 1.6 * unit)
    g = cairo.RadialGradient(0, 0, 0, 0, 0, 1)
    g.add_color_stop_rgba(0, *c, 0.35 + 0.35 * pulse)
    g.add_color_stop_rgba(1, *c, 0)
    cr.set_source(g)
    cr.arc(0, 0, 1, 0, TAU)
    cr.fill()
    cr.restore()
    _capsule(cr, -half, -length / 2, 2 * half, length)
    g = cairo.LinearGradient(0, -length / 2, 0, length / 2)
    g.add_color_stop_rgb(0, *_light(c, 0.35))
    g.add_color_stop_rgb(1, *_dark(c, 0.15))
    cr.set_source(g)
    cr.fill_preserve()
    cr.set_source_rgba(0, 0, 0, 0.25)
    cr.set_line_width(1)
    cr.stroke()


# ------------------------------------------------------------------- 7. regard
#          eyes: y, width, height, how a closed eye bends, mouth
_EYES = {"idle":      (-1.5, 6.4, 12.5, 0.0, 0.0),
         "cloud":     (-6.5, 6.0, 8.5, 0.0, 0.0),
         "thinking":  (-6.5, 6.0, 8.5, 0.0, 0.0),
         "listening": (-2.0, 7.6, 15.5, 0.0, 0.0),
         "speaking":  (-5.5, 6.4, 9.5, 0.0, 1.0),
         "silent":    (1.0, 8.5, 0.0, -1.0, 0.0)}
_EYE_SEP = 9.2
_PEEK = 0.62                       # size of the half body that leans out when stowed
_PEEK_OUT = 14.0                   # px of it on screen at the default size, all of them clickable
_PEEK_SWELL = 0.18                 # how much taller it grows with a session and the voice


def _face(cr, look: Look, rig: Rig, peek: bool = False, into=(-1, 0)) -> None:
    """The character itself (origin at its centre, radius ``R``): the body never turns red,
    the ring on its rim says the cost. ``peek``: stowed, one eye, no mouth, on the half
    that is on screen (``into``: the direction of the screen from the edge)."""
    w, lv, t = rig.w, look.level, rig.clock
    think, listen, speak, silent = w["thinking"], w["listening"], w["speaking"], w["silent"]
    cloud = w["cloud"] + think + listen + speak
    c = tuple(_SIG_BLUE[i] * (1 - silent) + _SIG_SLATE[i] * silent for i in range(3))
    y0, ew, eh, bend, mouth = (sum(_EYES[s][i] * w[s] for s in STATES) for i in range(5))
    g = cairo.RadialGradient(-R * .30, -R * .42, R * .05, 0, 0, R * 1.02)
    g.add_color_stop_rgb(0, *_light(c, 0.30))
    g.add_color_stop_rgb(0.6, *c)
    g.add_color_stop_rgb(1, *_dark(c, 0.28))
    cr.set_source(g)
    cr.arc(0, 0, R, 0, TAU)
    cr.fill()
    cr.set_line_width(1)
    cr.set_source_rgba(0, 0, 0, 0.20)
    cr.arc(0, 0, R + 0.5, 0, TAU)
    cr.stroke()
    cr.set_source_rgba(1, 1, 1, 0.28)
    cr.arc(0, 0, R - 0.5, 0, TAU)
    cr.stroke()
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    if cloud > 0.01:                                             # the cost ring, on a dark bed
        width = (4.6 if peek else 3.2) * cloud
        rr = R - (2.4 if peek else 1.8)
        for rgb, extra, alpha in (((0.07, 0.08, 0.11), 2.0, 0.75), (_SIG_CORAL, 0.0, 1.0)):
            faint = 1 - 0.7 * think / cloud                      # thinking: a track under the arc
            cr.set_source_rgba(*rgb, min(1.0, alpha * cloud * (faint if extra == 0 else 1)))
            cr.set_line_width(width + extra)
            cr.arc(0, 0, rr, 0, TAU)
            cr.stroke()
        if think > 0.01:
            cr.set_source_rgba(*_SIG_CORAL, min(1.0, think))
            cr.set_line_width(width)
            a0 = rig.sig_spin * 1.3
            cr.arc(0, 0, rr, a0, a0 + 1.9 + 0.5 * math.sin(t * 2.1))
            cr.stroke()
    # a blink, 0.18 s every 4.1 s; stowed on standby nothing redraws, so no eye stays shut
    bt = t % 4.1
    blink = (1 - abs(bt - 0.09) / 0.09) if bt < 0.18 else 0.0
    eh *= 1 - 0.92 * blink * (listen + (0.0 if peek else w["idle"]))
    eh += 3.5 * lv * listen
    busy = w["cloud"] + think
    gx = 2.2 * math.sin(t * 0.55) * w["idle"] + 3.4 * math.sin(t * 2.4) * busy     # looking about
    gy = y0 - 1.2 * abs(math.sin(t * 1.2)) * busy
    ax, ay = look.gaze
    a = min(1.0, math.hypot(ax, ay))
    if peek and look.edge == "left":       # that tab is drawn mirrored
        ax = -ax
    gx = gx * (1 - a) + 6.0 * ax           # the eyes leave their wandering for the cursor
    gy = gy + 4.5 * ay
    for side in ((-1,) if peek else (-1, 1)):
        x = into[0] * R * 0.50 + gx * (0.4 + 0.3 * a) if peek else side * _EYE_SEP + gx
        y = into[1] * R * 0.50 + gy * 0.3 if peek and into[1] else gy
        if eh > 3.4:
            cr.set_source_rgba(0, 0, 0, 0.16)
            _capsule(cr, x - ew / 2, y - eh / 2 + 1.2, ew, eh)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
            _capsule(cr, x - ew / 2, y - eh / 2, ew, eh)
            cr.fill()
        else:                                                    # shut: a line, bent when asleep
            cr.set_source_rgb(1, 1, 1)
            cr.set_line_width(2.6)
            cr.move_to(x - ew / 2, y)
            cr.curve_to(x - ew / 4, y - bend * 4.2, x + ew / 4, y - bend * 4.2, x + ew / 2, y)
            cr.stroke()
    if mouth > 0.02 and not peek:                                # it opens with the voice
        mh = (1.6 + 8.5 * lv) * mouth
        mw = (9.5 - 2.5 * lv) * (0.5 + 0.5 * mouth)
        cr.set_source_rgba(0.07, 0.10, 0.18, min(1.0, 0.85 * mouth))
        _capsule(cr, -mw / 2, 9.5 - mh / 2, mw, max(mh, 2.4))
        cr.fill()


def regard(cr, look: Look, rig: Rig) -> None:
    """A character, two eyes: it blinks and looks about on standby, looks up and searches
    while a session opens or it thinks (its cost ring then breaks into a turning arc),
    opens them wide when it listens, talks with a mouth that follows its voice and sleeps
    when muted."""
    _begin(cr, look)
    w, lv = rig.w, look.level
    bob = w["speaking"] * 0.05 * lv + 0.012 * math.sin(rig.sig_breath) * (1 - w["silent"])
    _shadow(cr, R, .30)
    cr.save()
    cr.scale(1 + bob - w["listening"] * 0.03 * lv, 1 - bob * 0.6 + w["listening"] * 0.04 * lv)
    _face(cr, look, rig)
    cr.restore()
    _end(cr, look, thinking=False)       # its eyes and its ring say it


def regard_tab_length(unit: float) -> float:
    return 2 * R * _PEEK * (1 + _PEEK_SWELL) * unit


def regard_tab(cr, look: Look, rig: Rig, unit: float) -> None:
    """Stowed: it leans out of the edge and looks with one eye, growing taller with a
    session and the voice. Origin on the edge, -x into the screen."""
    _rgb, cloud = _sig_colour(rig.w)
    pulse = max(0.0, min(1.0, cloud * (0.25 + 0.25 * math.sin(rig.sig_breath * 1.6) + 0.5 * look.level)))
    k = _PEEK * unit
    out = _PEEK_OUT * unit
    cr.translate(R * k - out, 0)
    into = {"top": (0, 1), "bottom": (0, -1)}.get(look.edge)
    if into:        # the tab is turned a quarter: turn the face back, it stays upright
        cr.rotate(math.pi / 2 if look.edge == "top" else -math.pi / 2)
        cr.scale(k * (1 + _PEEK_SWELL * pulse), k)       # it grows along the edge
        _face(cr, look, rig, peek=True, into=into)
    else:
        cr.scale(k, k * (1 + _PEEK_SWELL * pulse))
        _face(cr, look, rig, peek=True)


# ------------------------------------------------------------------ the themes
@dataclass(frozen=True)
class Theme:
    """What a look brings beside ``draw``; anything left out behaves as the drop's."""
    draw: Optional[Callable] = None        # (cr, look, rig); None = cb.paint
    tab: Optional[Callable] = None         # (cr, look, rig, unit) stowed; None = paint_window's pill
    tab_len: Optional[Callable] = None     # unit → px, for the click zone
    rates: Mapping[str, int] = field(default_factory=dict)   # state → timer ms (``cb.tick_interval``);
    #                                        with an "idle" entry the standby also ignores the mic
    fade: float = 0.0                      # s the timer runs on after a change of state (``Rig.w``)
    reach: float = 0.0                     # px the stowed tab draws into the screen, past ``cb.TAB_HIT``
    hit: float = 0.0                       # px of it that take the click, past ``cb.TAB_HIT``


STYLES: Dict[str, Theme] = {
    "reacteur": Theme(reacteur), "radar": Theme(radar), "plasma": Theme(plasma),
    # standby: the dot breathes at 4 fps; "cloud" rolls three dots, so it runs at 60
    "signal": Theme(signal, signal_tab, signal_tab_length, {"idle": 250, "cloud": 16}, 0.5),
    # standby: the matter drifts at the drop's 15 fps, deaf to the room; "cloud" whirls at 60
    "orbe": Theme(orbe, orbe_tab, orbe_tab_length, {"idle": 66, "cloud": 16}, 0.5, _ORB_REACH),
    # standby: 15 fps, so a 0.18 s blink is never stepped over; "cloud" searches at 60
    "regard": Theme(regard, regard_tab, regard_tab_length, {"idle": 66, "cloud": 16}, 0.5,
                    _PEEK_OUT, _PEEK_OUT),
}
_DROP = Theme()
VARIANTS = tuple(STYLES)
CHOICES = (DEFAULT_STYLE,) + tuple(sorted(STYLES))   # Settings → Appearance

_style = None   # forced by set_style (demo); otherwise config, so Apply restyles the live bubble
_rig = Rig()


def current_style() -> str:
    """The demo's choice, the env var, then ``[companion] bubble_style``; unknown is the drop."""
    from loquivox import config
    name = _style or os.environ.get("LOQUIVOX_BUBBLE_STYLE") or config.CFG.COMPANION_BUBBLE_STYLE
    return name if name in STYLES else DEFAULT_STYLE


def set_style(name: str) -> None:
    global _style
    _style = name if name in STYLES or name == DEFAULT_STYLE else None


def theme(name: str) -> Theme:
    return STYLES.get(name, _DROP)


def current_theme() -> Theme:
    return theme(current_style())


def draw(name: str, cr, look: Look, rig: Rig, t: float, snap: bool = False) -> None:
    fn = theme(name).draw
    lean = name in LEANING and look.gaze != (0.0, 0.0)
    if fn is not None:
        rig.step(look, t, snap)
    if lean:
        cr.save()
        _lean(cr, look)
    cb.paint(cr, look) if fn is None else fn(cr, look, rig)
    if lean:
        cr.restore()


def tab_hook(name: str, rig: Rig, t: float, snap: bool = False) -> Optional[Callable]:
    """``paint_window``'s ``tab`` for this style, or None for its own pill. It steps the
    rig too: a stowed bubble draws nothing else."""
    fn = theme(name).tab
    if fn is None:
        return None

    def tab(cr, look: Look, unit: float) -> None:
        rig.step(look, t, snap)
        fn(cr, look, rig, unit)
    return tab


def _now() -> float:
    from gi.repository import GLib
    return GLib.get_monotonic_time() / 1e6


def draw_current(cr, look: Look, snap: bool = False) -> None:
    """The bubble's hook: ``_on_draw`` calls this instead of ``paint``."""
    draw(current_style(), cr, look, _rig, _now(), snap)


def current_tab(snap: bool = False) -> Optional[Callable]:
    return tab_hook(current_style(), _rig, _now(), snap)


# ------------------------------------------------- simulation (gallery, frames)
class Sim:
    """What the bubble's springs produce, with plain exponential smoothing."""

    def __init__(self) -> None:
        self.state = "idle"
        self.rgb = list(STATES["idle"])
        self.alpha = self.amp = 1.0
        self.level = self.glow = self.think = 0.0
        self.phase = [0.0, 0.0]

    def step(self, dt: float, state: str, raw: float) -> Look:
        self.state = state
        k = 1 - math.exp(-dt / 0.12)
        for i, c in enumerate(STATES[state]):
            self.rgb[i] += (c - self.rgb[i]) * k
        self.alpha += ((SILENT_ALPHA if state == "silent" else 1.0) - self.alpha) * k
        self.amp += ((0.0 if state == "silent" else 1.0) - self.amp) * k
        self.glow += ((1.0 if state == "speaking" else 0.0) - self.glow) * k
        self.level += (raw - self.level) * (1 - math.exp(-dt / 0.06))
        self.think += ((1.0 if state == "thinking" else 0.0) - self.think) * k
        speed = 1 + 2 * self.level
        d = wave_dir(state)
        self.phase[0] = (self.phase[0] - d * dt * 5.0 * speed) % TAU
        self.phase[1] = (self.phase[1] - d * dt * 3.1 * speed) % TAU
        return Look(rgb=tuple(self.rgb), alpha=self.alpha, level=self.level, amp=self.amp,
                    phase=tuple(self.phase), speaking=self.glow, thinking=self.think, state=state)


def fake_level(state: str, t: float) -> float:
    """A voice-like envelope, deterministic so the GIFs are reproducible."""
    if state not in ("listening", "speaking"):
        return 0.0
    return min(1.0, abs(math.sin(t * 3)) * (0.45 + 0.55 * abs(math.sin(t * 7.3))))


def state_at(t: float, per_state: float) -> str:
    return DEMO_STATES[int(t / per_state) % len(DEMO_STATES)]


def _cell(cr, name: str, look: Look, rig: Rig, t: float, zoom: int, x: float) -> None:
    """One style on its own surface: a style clears its whole canvas, as the bubble's window needs."""
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, SIZE * zoom, SIZE * zoom)
    c = cairo.Context(surf)
    c.scale(zoom, zoom)
    draw(name, c, look, rig, t)
    cr.set_source_surface(surf, x, 0)
    cr.paint()


def gallery(per_state: float = 3.0, zoom: int = 3) -> None:
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import GLib, Gtk
    win = Gtk.Window(title=f"Loquivox — bulle du compagnon, {len(CHOICES)} styles")
    box = Gtk.Box(spacing=0)
    win.add(box)
    sim, clock = Sim(), [0.0, GLib.get_monotonic_time()]
    cells = []
    for name in CHOICES:
        area = Gtk.DrawingArea()
        area.set_size_request(SIZE * zoom, SIZE * zoom + 30)
        rig, look = Rig(), [Look(rgb=STATES["idle"])]

        def on_draw(_w, cr, name=name, rig=rig, look=look):
            cr.set_source_rgb(.09, .1, .14)
            cr.paint()
            _cell(cr, name, look[0], rig, clock[0], zoom, 0)
            _label(cr, f"{name} · {look[0].state}", SIZE * zoom / 2, SIZE * zoom + 20)
            return True
        area.connect("draw", on_draw)
        box.pack_start(area, True, True, 0)
        cells.append((area, look))

    def tick():
        now = GLib.get_monotonic_time()
        dt, clock[1] = (now - clock[1]) / 1e6, now
        clock[0] += dt
        st = state_at(clock[0], per_state)
        look = sim.step(min(dt, .05), st, fake_level(st, clock[0]))
        for area, slot in cells:
            slot[0] = look
            area.queue_draw()
        return True
    GLib.timeout_add(33, tick)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()


def _label(cr, text: str, x: float, y: float) -> None:
    cr.set_source_rgba(.85, .88, .95, .9)
    cr.select_font_face("monospace")
    cr.set_font_size(13)
    w = cr.text_extents(text).width
    cr.move_to(x - w / 2, y)
    cr.show_text(text)


def render_frames(outdir: str, fps: int = 20, per_state: float = 2.0, zoom: int = 3) -> None:
    """Offscreen PNGs: ``<style>/NNNN.png`` for each style and ``gallery/NNNN.png`` side by side."""
    from pathlib import Path
    out = Path(outdir)
    names = list(CHOICES)
    sets = {n: [n] for n in names}
    sets["gallery"] = names
    cell = SIZE * zoom
    for set_name, members in sets.items():
        (out / set_name).mkdir(parents=True, exist_ok=True)
        sim, rigs = Sim(), [Rig() for _ in members]
        n = int(per_state * fps * len(DEMO_STATES))
        for f in range(n):
            t = f / fps
            st = state_at(t, per_state)
            look = sim.step(1 / fps, st, fake_level(st, t))
            surf = cairo.ImageSurface(cairo.FORMAT_RGB24, cell * len(members), cell + 30)
            cr = cairo.Context(surf)
            cr.set_source_rgb(.09, .1, .14)
            cr.paint()
            for i, name in enumerate(members):
                _cell(cr, name, look, rigs[i], t, zoom, i * cell)
                _label(cr, f"{name} · {st}", i * cell + cell / 2, cell + 20)
            surf.write_to_png(str(out / set_name / f"{f:04d}.png"))
