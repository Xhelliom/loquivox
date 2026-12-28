"""
The companion's own cursor: shows where it is about to act, and says when to act.

Its look and size are ``[companion] cursor_style`` / ``cursor_size``, read at
every gesture (``companion_cursor_styles``: the drawing, shared with the preview
in Settings, ``Demo`` below).

With ``[companion] cursor_from_bubble`` (on) it comes out of the companion's
bubble and flies back into it instead of fading where it is, drawn less and less
as it gets over the bubble so the state there is never hidden, and tells the
bubble where it is so that it can look that way. No bubble on screen: it comes
and goes without one.

It does **not** click, read a window or look for anything: the caller (the desktop
plugin) gives a position in the compositor's logical screen coordinates, a gesture
and a short line of text.

    cursor = CompanionCursor()
    g = cursor.act((812, 430), "click", "Ouvrir « Fichiers »")
    if g.wait() != "stopped":      # "posed": the tip is on the target; "absent": no cursor
        click(812, 430)
    cursor.rest("Réflexion…", 60)  # it stays there, waiting, until told otherwise
    cursor.erase()                 # before any whole-screen capture
    cursor.stop()                  # everything off, at once

A gesture alone leaves by itself. One made with ``hold`` is part of a task: the
cursor stays on the target, waiting, for the next ``act`` to take it elsewhere;
``rest`` changes its words, ``finish`` lets it go, and ``hold`` seconds without
any of them do too.

``act``, ``rest``, ``finish``, ``stop`` and ``erase`` can be called from any thread;
``wait`` from any thread but the GTK one (use ``on_posed`` there). An unknown
position (None, not finite, on no screen) or a compositor without layer-shell
means no cursor at all, never an approximate one: the gesture ends "absent". A
caller that does not know where it acts says so in words instead, gesture
"label": the cursor waits beside the bubble with them (``Gesture.beside``), or,
without a bubble on that screen, the line of text alone is centred on the point given.

It moves like a ship: it turns toward its target, then pushes and goes where its
nose points, in a curve if need be, and brakes to land exactly there, with the
heading it came by. It keeps that heading until the next target; a new one in
mid-flight bends its course. ``Motion`` / ``aim`` / ``advance`` are pure
(``tests/test_companion_cursor.py``). With GTK animations off it just slides
straight, unturned, with no ripple.

The surface is one small layer-shell window moved by its margins, click-through
and focus-less. A timer runs only while something moves.

    python -m loquivox.ui.companion_cursor --demo
    python -m loquivox.ui.companion_cursor --at 600 400 --gesture type --text "Écrit…"
"""
from __future__ import annotations

import bisect
import math
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Optional, Tuple

import cairo

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from loquivox.ui import companion_cursor_styles as looks
from loquivox.ui.companion_cursor_styles import DOUBLE_GAP, PRESS, REST, RIPPLE, press_depth

try:
    gi.require_version('GtkLayerShell', '0.1')
    from gi.repository import GtkLayerShell
    HAS_LAYER_SHELL = True
except (ValueError, ImportError):
    HAS_LAYER_SHELL = False

Point = Tuple[float, float]
Box = Tuple[float, float, float, float]

GESTURES = ("click", "double_click", "type", "wait", "label")

# --------------------------------------------------------------------- physics
# A ship, not a pointer: it turns about its own middle, then pushes, and only ever goes
# where its nose points, in a curve when the target is not ahead. The whole trip is laid
# out by ``aim`` (a curve, how fast it is run, what is left to turn): it lands exactly on
# the target, on time and without going past it, whatever the frame rate.
GLIDE_MIN, GLIDE_MORE = 0.42, 0.28    # s under way: the shortest trip, and what a long one adds
GLIDE_FAR = 900.0            # px: the distance that costs most of ``GLIDE_MORE``
PIVOT_MIN, PIVOT_MORE = 0.10, 0.15    # s turning on the spot: at least, and for a half-turn more
PUSH_AT = 0.60               # share of the pivot after which it starts to push
CURVE = math.radians(46)     # the most that is left to the curve once it has pivoted
ARM = 12.0                   # px from the aimed point back to the middle it turns about
KICK = 9.0                   # how sharply it accelerates away
STEER = 0.10                 # s for the nose to take a new course, in flight
EASE = 1.7                   # how much longer that course keeps to the old one than an arc
SLOW = 150.0                 # px/s under which it leaves again as from rest
ABOUT = math.radians(100)    # a new course more than that off: it comes about, on an arc
TURN_MIN, TURN_MAX = 45.0, 150.0      # px, the radius of that arc
TIGHT = 60.0                 # px: a turn of that radius is taken at half the pace
NUDGE = 8.0                  # px: closer than that it only slides, heading kept
SLIDE = 0.15                 # s: a nudge, or any trip with animations off
_STEPS = 64


_smooth = looks.smooth


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def _run_out(t: float, whole: float, value: float, rate: float) -> Point:
    """(value, rate) at ``t`` of what goes from ``value``, changing at ``rate``, to nothing
    at ``whole``, smoothly at both ends."""
    if t >= whole:
        return 0.0, 0.0
    k, left = t / whole, 1 - t / whole
    first = left ** 3 * (1 + 3 * k + 6 * k * k)
    second = left ** 3 * (k + 3 * k * k)
    return (value * first + rate * whole * second,
            -30 * value * (k * left) ** 2 / whole
            + rate * left ** 2 * (1 + 2 * k - 15 * k * k))


Leg = Tuple[Point, Point, Point, Point]      # Hermite: from, tangent there, to, tangent there


def _on(leg: Leg, u: float) -> Tuple[float, ...]:
    """x, y at ``u`` (0..1), then their first and second derivatives."""
    out = []
    for p, a, q, b in zip(*leg):
        c2, c3 = 3 * (q - p) - 2 * a - b, 2 * (p - q) + a + b
        out.append((p + u * (a + u * (c2 + u * c3)), a + u * (2 * c2 + 3 * u * c3), 2 * c2 + 6 * u * c3))
    (x, dx, ddx), (y, dy, ddy) = out
    return x, y, dx, dy, ddx, ddy


def _miles(legs: Tuple[Leg, ...]) -> Tuple[float, ...]:
    """How far it is to each step of the way, a tight turn counting for more: run at an
    even pace, that slows it down there."""
    out = [0.0]
    for leg in legs:
        for i in range(_STEPS):
            _x, _y, dx, dy, ddx, ddy = _on(leg, (i + 0.5) / _STEPS)
            steep = math.hypot(dx, dy) or 1e-9
            out.append(out[-1] + (steep + TIGHT * abs(dx * ddy - dy * ddx) / steep ** 2) / _STEPS)
    return tuple(out)


@dataclass(frozen=True)
class Course:
    """The way of its middle and how it is run."""
    legs: Tuple[Leg, ...]
    miles: Tuple[float, ...]     # see ``_miles``
    after: float                 # s before it moves off
    glide: float                 # s under way
    speed: float = 0.0           # miles/s at the start
    kick: float = 0.0            # miles/s² at the start
    turn: float = 0.0            # rad between nose and way at the start (the pivot),
    turning: float = 0.0         # rad/s how fast that changes,
    pivot: float = 0.0           # and s until nothing is left of it
    drift: Point = (0.0, 0.0)    # px/s it still had, not on this way

    def _run(self, t: float) -> Point:
        """(miles run, miles/s) after ``t`` s: away with a push, one long braking."""
        t, whole, length = t - self.after, self.glide, self.miles[-1]
        if t < 0:
            return 0.0, 0.0
        if t >= whole:
            return length, 0.0
        k = t / whole
        v, a = self.speed * whole, self.kick * whole * whole
        c3, c4, c5 = (10 * length - 6 * v - 1.5 * a, -15 * length + 8 * v + 1.5 * a, 6 * length - 3 * v - 0.5 * a)
        return (k * (v + k * (a / 2 + k * (c3 + k * (c4 + k * c5)))),
                (v + k * (a + k * (3 * c3 + k * (4 * c4 + k * 5 * c5)))) / whole)

    def state(self, t: float) -> Tuple[float, float, float, float, float, float]:
        """x, y, vx, vy of its middle, heading and its rate, ``t`` s after ``aim``."""
        run, pace = self._run(t)
        i = max(0, min(len(self.miles) - 2, bisect.bisect_right(self.miles, run) - 1))
        gap = self.miles[i + 1] - self.miles[i]
        x, y, dx, dy, ddx, ddy = _on(self.legs[i // _STEPS],
                                     (i % _STEPS + (run - self.miles[i]) / gap) / _STEPS)
        pace /= gap * _STEPS                             # of the leg, per second
        turn, turning = _run_out(t, self.pivot, self.turn, self.turning)
        px, vx = _run_out(t, STEER, 0.0, self.drift[0])
        py, vy = _run_out(t, STEER, 0.0, self.drift[1])
        return (x + px, y + py, dx * pace + vx, dy * pace + vy, math.atan2(dy, dx) + turn,
                pace * (dx * ddy - dy * ddx) / ((dx * dx + dy * dy) or 1.0) + turning)


@dataclass(frozen=True)
class Motion:
    """Where the tip is and where it is going. Immutable: ``advance`` returns the next one."""
    x: float
    y: float
    goal: Point
    vx: float = 0.0
    vy: float = 0.0
    heading: float = REST
    spin: float = 0.0            # rad/s
    t: float = 0.0               # s since the last ``aim``
    arm: float = 0.0             # px from the tip back to the middle it turns about
    course: Optional[Course] = None    # None: a straight slide, ``start`` to ``goal``
    start: Point = (0.0, 0.0)
    done: bool = False

    @classmethod
    def at(cls, point: Point, heading: float = REST) -> "Motion":
        x, y = point
        return cls(x, y, goal=(x, y), heading=heading, start=(x, y), done=True)

    @property
    def pivoting(self) -> bool:
        """Turning on the spot, to leave."""
        return bool(self.course and self.course.turn) and self.t < self.course.pivot


def _way(at: Point, leaving: float, goal: Point, arm: float, speed: float) -> Tuple[Leg, ...]:
    """The curve from ``at``, leaving that way, to a landing with the nose on ``goal``."""
    legs = []
    radius = max(TURN_MIN, min(TURN_MAX, speed * 0.055))
    while True:
        toward = math.atan2(goal[1] - at[1], goal[0] - at[0])
        off, away = _wrap(toward - leaving), math.dist(at, goal)
        if not speed or len(legs) == 4 or (abs(off) < ABOUT and away > 0.12 * speed):
            break
        # it has gone past, or has no room left to brake: it comes about, on an arc
        side = math.copysign(1.0, off)
        c, s = math.cos(leaving), math.sin(leaving)
        ahead, abeam = radius * math.sin(ABOUT), side * radius * (1 - math.cos(ABOUT))
        then = (at[0] + ahead * c - abeam * s, at[1] + ahead * s + abeam * c)
        leaving += side * ABOUT
        pull = 4 * radius * math.tan(ABOUT / 4)
        ease = 1.0 if legs else EASE           # the helm goes over gradually
        legs.append((at, (ease * pull * c, ease * pull * s), then, (pull * math.cos(leaving), pull * math.sin(leaving))))
        at, speed, radius = then, speed * 0.6, radius * 0.8
    landing = toward + math.copysign(min(0.6 * abs(off), CURVE), off)
    end = (goal[0] - arm * math.cos(landing), goal[1] - arm * math.sin(landing))
    pull = math.dist(at, end)
    ease = EASE if speed and not legs else 1.0
    legs.append((at, (ease * pull * math.cos(leaving), ease * pull * math.sin(leaving)), end,
                 (pull * math.cos(landing), pull * math.sin(landing))))
    return tuple(legs)


def _inside(legs: Tuple[Leg, ...], within: Optional[Box], spare: float) -> bool:
    """Whether the whole way stays in the box, give or take ``spare`` px."""
    if within is None:
        return True
    left, top, right, bottom = within
    points = (_on(leg, i / 16) for leg in legs for i in range(17))
    return all(left - spare <= p[0] <= right + spare and top - spare <= p[1] <= bottom + spare for p in points)


def aim(m: Motion, goal: Point, plain: bool = False, arm: float = ARM, within: Optional[Box] = None) -> Motion:
    """A new target, from rest or mid-flight: position, speed, heading and its rate carry
    over. ``plain``: animations off, a straight slide. ``arm``: see ``Motion``. ``within``:
    left, top, right, bottom of the screen; near its edge the curve flattens to stay on it."""
    away = math.hypot(goal[0] - m.x, goal[1] - m.y)
    if plain or (m.done and away < NUDGE):
        return replace(m, goal=goal, start=(m.x, m.y), t=0.0, vx=0.0, vy=0.0, spin=0.0,
                       course=None, done=False)
    arm = min(arm, 0.12 * away) if m.done else m.arm     # a short hop: about its nose, or nearly
    c, s = math.cos(m.heading), math.sin(m.heading)
    at = (m.x - arm * c, m.y - arm * s)
    vx, vy = m.vx + arm * m.spin * s, m.vy - arm * m.spin * c
    speed = math.hypot(vx, vy)
    if speed > SLOW:                           # it cannot leave but the way it goes
        leaving = math.atan2(vy, vx)
        legs = _way(at, leaving, goal, arm, speed)
        miles = _miles(legs)
        turn = _wrap(m.heading - leaving)
        pace = speed * miles[1] * _STEPS / math.hypot(*legs[0][1])
        glide = GLIDE_MIN + GLIDE_MORE * (1 - math.exp(-miles[-1] / GLIDE_FAR)) + 0.06 * (len(legs) - 1)
        course = Course(legs, miles, after=0.0, glide=min(glide, 0.86, 2 * miles[-1] / pace),
                        speed=pace, turn=turn, pivot=STEER)
    else:                                      # it pivots, but for what the curve will turn
        toward = math.atan2(goal[1] - at[1], goal[0] - at[0])
        off = _wrap(toward - m.heading)
        for share in (1.0, 0.5, 0.0):          # none left: all the turn is made on the spot
            leaving = toward - share * math.copysign(min(0.45 * abs(off), CURVE), off)
            legs = _way(at, leaving, goal, arm, 0.0)
            if _inside(legs, within, arm + 4):
                break
        miles = _miles(legs)
        turn = _wrap(m.heading - leaving)
        if abs(turn) < 1e-9:
            turn = 0.0
        pivot = PIVOT_MIN + PIVOT_MORE * abs(turn) / math.pi
        glide = GLIDE_MIN + GLIDE_MORE * (1 - math.exp(-miles[-1] / GLIDE_FAR))
        course = Course(legs, miles, after=PUSH_AT * pivot if turn else 0.0, glide=glide,
                        kick=KICK * miles[-1] / glide ** 2, turn=turn, pivot=pivot, drift=(vx, vy))
    course = replace(course, turning=m.spin - course.state(0.0)[5])
    return replace(m, goal=goal, t=0.0, arm=arm, course=course, done=False)


def advance(m: Motion, dt: float) -> Motion:
    """``m`` after ``dt`` seconds. Pure."""
    if m.done or dt <= 0:
        return m
    t = m.t + dt
    if m.course is None:
        k = min(1.0, t / SLIDE)
        at = [a + (b - a) * _smooth(k) for a, b in zip(m.start, m.goal)]
        return replace(m, x=at[0], y=at[1], t=t) if k < 1 else replace(
            m, x=m.goal[0], y=m.goal[1], t=t, done=True)
    c = m.course
    if t >= max(c.after + c.glide, c.pivot):
        return replace(m, x=m.goal[0], y=m.goal[1], vx=0.0, vy=0.0, spin=0.0,
                       heading=landing(m), t=t, done=True)
    x, y, vx, vy, heading, spin = c.state(t)
    nx, ny = m.arm * math.cos(heading), m.arm * math.sin(heading)
    return replace(m, x=x + nx, y=y + ny, vx=vx - spin * ny, vy=vy + spin * nx,
                   heading=heading, spin=spin, t=t)


def landing(m: Motion) -> float:
    """The heading it has, or will have, on its target."""
    if m.done or m.course is None:
        return m.heading
    _from, _leave, _to, (dx, dy) = m.course.legs[-1]
    return math.atan2(dy, dx)


def lean(m: Motion) -> float:
    """-1..1: how much what trails behind curves. In a turn it is still on the way the
    body came by."""
    return math.tanh(m.spin / 8)


# --------------------------------------------------------------------- drawing
LINGER = 1.6                 # s a finished gesture stays on screen
FADE = 0.2                   # s
APPEAR = 0.12                # s: one that was not there grows as it comes in
BUSY_MAX = 30.0              # s: a "type"/"wait" nobody finishes fades by itself
ENTRY = (190.0, 130.0)       # px: where a cursor that was not there comes in from
TEXT_MAX = 48                # characters
_PILL_GAP, _PILL_H = 16, 26
EDGE = 4                     # px of the window that never leave the screen
_INK = (0.97, 0.98, 1.0)
_GLASS = (0.04, 0.07, 0.12)


def theme_color() -> tuple:
    """The blue every theme of the bubble has at rest. Not the red it turns to: that one
    says a session is open, and beside a click it reads as an error."""
    from loquivox.ui import companion_bubble as cb
    return cb.STATES["idle"]


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= TEXT_MAX else text[:TEXT_MAX - 1] + "…"


HIDDEN_PAST, SHOWN_PAST = 6.0, 32.0      # px past the bubble's rim: not drawn / fully


def clear_of(distance: float, radius: float) -> float:
    """0..1: how much of the cursor shows, ``distance`` px from the bubble's centre."""
    return _smooth((distance - radius - HIDDEN_PAST) / (SHOWN_PAST - HIDDEN_PAST))


def beyond(size: float) -> float:
    """What a cursor bigger than the classic 24 px adds to the bubble's clearance."""
    return max(0.0, size - 24.0)


PERCH = 6.0                  # px more than what clears the bubble, for one that waits beside it


def perch(home: Point, radius: float, size: float, screen: Box, pad: float) -> Point:
    """Where it waits beside the bubble: on the side of the middle of the screen, whole,
    whichever edge the bubble is stowed against. ``screen``: left, top, right, bottom."""
    left, top, right, bottom = screen
    out = radius + SHOWN_PAST + beyond(size) + PERCH
    side = -1 if home[0] > (left + right) / 2 else 1
    return (max(left + pad, min(right - pad, home[0] + side * out)),
            max(top + pad, min(bottom - pad, home[1])))


def from_bubble() -> bool:
    from loquivox import config
    return config.CFG.COMPANION_CURSOR_FROM_BUBBLE


def chosen_look() -> Tuple[str, int]:
    """(style, size) set in Settings; read at every gesture."""
    from loquivox import config
    name = config.CFG.COMPANION_CURSOR_STYLE
    return (name if name in looks.STYLES else looks.DEFAULT_STYLE,
            looks.clamp_size(config.CFG.COMPANION_CURSOR_SIZE))


class _Window(Gtk.Window):
    """The small surface: the tip sits at ``self.tip`` in it, wherever it is moved."""

    def __init__(self, monitor, draw: Callable):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_app_paintable(True)
        self.set_decorated(False)
        self.set_accept_focus(False)
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)
        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_namespace(self, "loquivox-cursor")
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_exclusive_zone(self, -1)       # margins count from the screen edge
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        GtkLayerShell.set_monitor(self, monitor)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
        self.connect("draw", draw)
        self.connect("realize", self._pass_through)
        self.connect("map-event", self._pass_through)

    def _pass_through(self, *_a) -> bool:
        self.input_shape_combine_region(cairo.Region())     # every click goes below
        return False


class Gesture:
    """What ``act`` returns. ``outcome``: "pending", "posed", "absent" or "stopped"."""

    def __init__(self, on_posed: Optional[Callable[[], None]] = None):
        self.outcome = "pending"
        self.reason = ""                  # why "absent", for the journal
        self.beside = False               # a "label" that waits by the bubble
        self._done = threading.Event()
        self._on_posed = on_posed

    def _end(self, outcome: str) -> None:
        if self._done.is_set():
            return
        self.outcome = outcome
        self._done.set()
        if outcome == "posed" and self._on_posed:
            try:
                self._on_posed()
            except Exception as exc:
                print(f"⚠️  Cursor callback failed: {type(exc).__name__}: {exc}")

    def wait(self, timeout: float = 2.0) -> str:
        """Blocks until the tip is down (never on the GTK thread). Too late = "stopped"."""
        return self.outcome if self._done.wait(timeout) else "stopped"


class CompanionCursor:
    """One cursor. All GTK work happens on the main loop; see the module docstring."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._serial = 0                 # bumped by act/stop/erase: older work is dropped
        self._gesture: Optional[Gesture] = None
        self._win: Optional[_Window] = None
        self._monitor = None
        self._motion: Optional[Motion] = None
        self._timer = 0
        self._kind = "click"
        self._text = ""
        self._still = False              # GTK animations off
        self._color = (0.0, 0.0, 1.0)
        self._arrived: Optional[float] = None    # monotonic time of arrival
        self._ended: Optional[float] = None      # when the activity was over: linger, then fade
        self._last = 0.0
        self._style, self._size = looks.DEFAULT_STYLE, looks.SIZE_DEFAULT   # of this gesture
        self._tip = (0.0, 0.0)
        self._pill = (0.0, 0.0, 0.0)             # x, y, width in the window
        self._span = (1, 1)                      # the window's size
        self._corner = (0, 0)                    # and where it is on its screen
        self._bubble = None                      # cb, when tied to the bubble for this gesture
        self._home = None                        # (centre, radius) of the bubble
        self._beside = False                     # waiting next to it: it points at nothing
        self._returning = False                  # flying back into it
        self._entering = False                   # it was not on screen: it grows in
        self._erased = False                     # taken off for a capture only: ``rest`` puts it back
        self._bound: Optional[Point] = None      # taken off while on its way there, by the bubble
        self._hold = 0.0                         # s it stays after the gesture (0: it leaves)
        self._until = math.inf                   # monotonic time it leaves by itself
        self._winding: Optional[float] = None    # when the typing stopped, before the waiting
        self._linger = LINGER
        try:
            theme_color()                        # the first import costs a gesture's time
        except Exception:
            pass                                 # ``act`` says so, and goes without a cursor

    # ------------------------------------------------------------ any thread
    def act(self, position: Optional[Point], gesture: str = "click", text: str = "",
            *, on_posed: Optional[Callable[[], None]] = None, hold: float = 0.0) -> Gesture:
        """Go there and make the gesture. ``on_posed`` runs on the GTK thread, at the
        moment to click: keep it short (hand the click to a thread). ``hold``: s it then
        stays there, waiting, for what comes next."""
        if gesture not in GESTURES:
            raise ValueError(f"unknown gesture: {gesture}")
        handle = Gesture(on_posed)
        with self._lock:
            serial = self._supersede(handle)
        def start() -> None:
            try:
                self._start(serial, position, gesture, text, hold)
            except Exception as exc:
                self._failed(serial, exc)
        self._on_main(start)
        return handle

    def rest(self, text: str = "", keep: float = BUSY_MAX) -> None:
        """The gesture is made, more may come: stay where it is, waiting, with ``text`` (""
        = the words it has), for ``keep`` seconds at most. Back on screen if ``erase`` took
        it off; nothing if it is not there: this never makes up a place."""
        with self._lock:
            serial = self._serial

        def settle() -> None:
            if serial != self._serial or not (self._win or self._erased):
                return
            try:
                self._rest(text, keep)
            except Exception as exc:
                self._failed(serial, exc)
        self._on_main(settle)

    def finish(self, linger: float = LINGER) -> None:
        """All is over: linger a moment, then fade."""
        with self._lock:
            serial = self._serial

        def end() -> None:
            if serial != self._serial:
                return
            self._erased = False
            if self._win and self._ended is None:
                self._ended, self._linger = time.monotonic(), linger
                self._run()
        self._on_main(end)

    def stop(self) -> None:
        """Everything off now. A pending gesture ends "stopped" before this returns."""
        with self._lock:
            serial = self._supersede(None)
        def off() -> None:
            if serial != self._serial:
                return
            tied = self._bubble is not None
            self._erased = False
            self._remove()
            if tied:
                self._motion = None          # next time it comes out of the bubble again
        self._on_main(off)

    def erase(self, timeout: float = 1.0) -> bool:
        """``stop``, and wait until the compositor has taken the cursor off the screen.
        True: it is safe to capture."""
        with self._lock:
            self._supersede(None)
        gone = threading.Event()

        def remove() -> None:
            self._erased = self._erased or (self._win is not None and self._ended is None)
            self._remove()
            display = Gdk.Display.get_default()
            if display:
                display.sync()          # a round trip: the unmap has been processed
            gone.set()
        self._on_main(remove)
        return gone.wait(timeout)

    # ------------------------------------------------------------- internals
    def _supersede(self, handle: Optional[Gesture]) -> int:
        self._serial += 1
        if self._gesture:
            self._gesture._end("stopped")
        self._gesture = handle
        return self._serial

    def _on_main(self, fn: Callable) -> None:
        if GLib.MainContext.default().is_owner():
            fn()
            return

        def once() -> bool:
            fn()
            return False
        # Default idle priority, never higher: above GDK's Wayland source, a round trip
        # in here (``sync``, ``is_supported``) waits for a reply that source holds back.
        GLib.idle_add(once)

    def _resolve(self, serial: int, outcome: str, reason: str = "") -> None:
        with self._lock:                      # a stop() cannot slip between check and call
            if serial == self._serial and self._gesture:
                self._gesture.reason = reason
                self._gesture._end(outcome)

    def _failed(self, serial: int, exc: Exception) -> None:
        """A broken cursor never blocks the action: it goes, and the caller is told."""
        print(f"⚠️  Cursor unavailable: {type(exc).__name__}: {exc}")
        self._erased = False
        self._remove()
        self._resolve(serial, "absent", f"it failed ({type(exc).__name__})")

    def _monitor_at(self, point) -> Optional[object]:
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError, IndexError):
            return None
        display = Gdk.Display.get_default()
        if display is None or not (math.isfinite(x) and math.isfinite(y)):
            return None
        for i in range(display.get_n_monitors()):
            monitor = display.get_monitor(i)
            g = monitor.get_geometry()
            if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                return monitor
        return None

    def _start(self, serial: int, position, gesture: str, text: str, hold: float = 0.0) -> None:
        if serial != self._serial:
            return
        back, self._erased = self._erased, False
        monitor = self._monitor_at(position) if HAS_LAYER_SHELL else None
        if monitor is None or not GtkLayerShell.is_supported():
            self._remove()
            self._motion = None               # where we were says nothing any more
            self._resolve(serial, "absent",
                          "the compositor has no layer-shell" if not HAS_LAYER_SHELL or monitor
                          else "the position is on no screen")
            return
        goal = (float(position[0]), float(position[1]))
        settings = Gtk.Settings.get_default()
        self._still = bool(settings) and not settings.get_property("gtk-enable-animations")
        if monitor is not self._monitor:
            self._remove()
            self._motion, self._monitor = None, monitor
        g = monitor.get_geometry()
        motion = self._motion
        style, size = chosen_look()
        self._bubble = self._home = None
        self._returning = self._beside = False
        if from_bubble():
            from loquivox.ui import companion_bubble as cb
            found = cb.home() if gesture == "label" else cb.home(near=goal)
            if gesture == "label" and found and self._monitor_at(found[0]) is monitor:
                gesture, self._beside, self._home = "wait", True, found    # it waits there, aims at nothing
                goal = perch(*found, size, (g.x, g.y, g.x + g.width, g.y + g.height),
                             looks.reach(style, size))
                if self._still:
                    motion = Motion.at(goal, motion.heading if motion else REST)
            if found and gesture != "label" and not self._still:
                self._bubble, self._home = cb, found
                if motion is None or (self._win is None and not back):
                    (hx, hy), _radius = found             # it comes out of there nose first
                    motion = Motion.at((hx, hy), math.atan2(goal[1] - hy, goal[0] - hx))
        with self._lock:
            if serial == self._serial and self._gesture:
                self._gesture.beside = self._beside
        if gesture == "label" or self._kind == "label":      # a line of text: no flight to or from it
            motion = Motion.at(goal, motion.heading if motion else REST)
        if motion is None:                    # comes in from the side that has room
            sx = -1 if goal[0] - g.x > g.width / 2 else 1
            sy = -1 if goal[1] - g.y > g.height / 2 else 1
            motion = Motion.at((goal[0] + sx * ENTRY[0], goal[1] + sy * ENTRY[1]))
        self._style, self._size = style, size
        self._motion = aim(motion, goal, plain=self._still, arm=looks.arm(self._style, self._size),
                           within=(g.x, g.y, g.x + g.width, g.y + g.height))
        self._kind, self._text = gesture, _short(text)
        self._color = theme_color()
        self._arrived = self._ended = self._winding = None
        self._hold, self._until, self._linger = hold, math.inf, LINGER
        self._last = time.monotonic()
        self._entering = self._win is None and not self._still and not back
        if self._win is None:
            self._win = _Window(monitor, self._on_draw)
        self._layout(goal, g)
        self._place()
        self._win.show_all()
        self._run()

    def _rest(self, text: str, keep: float) -> None:
        now = time.monotonic()
        if text:
            self._text = _short(text)
        self._hold, self._until = keep, now + keep
        if self._returning:                   # called back on its way to the bubble
            self._returning = False
            self._motion = Motion.at((self._motion.x, self._motion.y), self._motion.heading)
        fresh, bound = self._win is None, self._bound
        if fresh:                             # erased for a capture: back where it was
            self._win = _Window(self._monitor, self._on_draw)
            self._erased = self._entering = False
        if fresh and bound:                   # it was still on its way to its place by the bubble
            self._motion = aim(self._motion, bound, arm=looks.arm(self._style, self._size))
            self._arrived = self._ended = self._winding = None
            self._last = now
        elif fresh or self._ended is not None:
            self._await(now)
        elif self._kind == "type" and self._arrived is not None and self._winding is None:
            self._winding = now               # the hands come to rest first (``_step``)
        # a click ends by itself and then waits; one still travelling lands first
        self._layout(self._motion.goal, self._monitor.get_geometry())
        self._place()
        if fresh:
            self._win.show_all()
        self._run()

    def _await(self, now: float) -> None:
        """From here on it only waits, where it is."""
        if self._kind != "label":
            self._kind = "wait"
        self._arrived, self._ended, self._winding, self._linger = now, None, None, LINGER

    def _layout(self, goal: Point, g) -> None:
        """Window size and the tip's place in it; the text goes where the screen has room."""
        width = 0.0
        if self._text:
            width = self._text_layout(self._win.create_pango_context()).get_pixel_size()[0] + 20
        if self._kind == "label":             # no cursor: the text, centred on the point
            w, h = max(width, 1.0), float(_PILL_H + 2)
            self._tip, self._pill = (w / 2, h / 2), (0.0, 1.0, width)
            self._resize(math.ceil(w) + 1, math.ceil(h))
            return
        pad = looks.reach(self._style, self._size)
        above, below = looks.hang(self._style, self._size, landing(self._motion))    # the text stays off it
        left = bool(width) and goal[0] + _PILL_GAP + width > g.x + g.width
        if self._beside and width:            # never over the bubble it waits by
            left = goal[0] < self._home[0][0]
        up = goal[1] + below + _PILL_H > g.y + g.height
        side = max(pad, _PILL_GAP + width) if width else pad
        under = max(pad, below + _PILL_H) if width and not up else pad
        over = max(pad, above + _PILL_H) if width and up else pad
        tip = (side if left else pad, over)
        self._tip = tip
        px = tip[0] - _PILL_GAP - width if left else tip[0] + _PILL_GAP
        py = tip[1] - above - _PILL_H if up else tip[1] + below
        self._pill = (px, py, width)
        self._resize(math.ceil(pad + side) + 1, math.ceil(over + under) + 1)

    def _resize(self, w: int, h: int) -> None:
        self._span = (w, h)
        self._win.set_size_request(w, h)
        self._win.resize(w, h)

    def _text_layout(self, context) -> "Pango.Layout":
        layout = Pango.Layout.new(context)
        layout.set_font_description(Pango.FontDescription("Sans 10"))
        layout.set_text(self._text, -1)
        return layout

    def _place(self) -> None:
        """Margins are whole pixels; the fraction is left to the drawing (``_on_draw``). A
        surface wholly off the screen is sent no more frames, and would stay blank once
        back: a target changed in mid-flight can take the cursor out, never its window."""
        g = self._monitor.get_geometry()
        self._corner = tuple(
            max(EDGE - span, min(room - EDGE, math.floor(at - tip)))
            for at, tip, span, room in ((self._motion.x - g.x, self._tip[0], self._span[0], g.width),
                                        (self._motion.y - g.y, self._tip[1], self._span[1], g.height)))
        GtkLayerShell.set_margin(self._win, GtkLayerShell.Edge.LEFT, self._corner[0])
        GtkLayerShell.set_margin(self._win, GtkLayerShell.Edge.TOP, self._corner[1])
        self._win.queue_draw()
        if self._bubble:
            self._bubble.look_at((self._motion.x, self._motion.y))

    def _run(self, period: int = 16) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(period, self._tick)

    def _tick(self) -> bool:
        try:
            return self._step()
        except Exception as exc:
            self._failed(self._serial, exc)
            return False

    def _step(self) -> bool:
        now = time.monotonic()
        dt, self._last = min(0.05, now - self._last), now
        m = self._motion
        if not m.done:
            self._motion = advance(m, dt)
            self._place()
            return True
        if self._returning:                       # it is back in the bubble
            self._timer = 0
            self._remove()
            self._motion = None
            return False
        if self._arrived is None:
            self._arrived = now
            self._until = min(self._until, now + (self._hold or BUSY_MAX))
        since = now - self._arrived
        if since < PRESS and not self._still:
            self._win.queue_draw()
            return True
        # the tip is down: draw it there, then tell the caller
        self._resolve(self._serial, "posed")
        clicking = self._kind in ("click", "double_click")
        if self._ended is None:
            busy_for = 0.0 if self._still or not clicking else (
                PRESS + RIPPLE + (DOUBLE_GAP if self._kind == "double_click" else 0))
            if self._winding is not None:
                if self._still or now - self._winding >= looks.WIND_DOWN:
                    self._await(now)
            elif clicking and since >= busy_for:
                if self._hold:                # what it did is being looked at
                    self._await(now)
                else:
                    self._ended = now
            if self._ended is None and now >= self._until:
                self._ended, self._linger = now, 0.0
        self._win.queue_draw()
        if self._ended is None:
            if self._kind in ("click", "double_click"):
                return True
            if self._still or self._kind == "label":      # nothing moves: one timer for the safety cap
                self._timer = GLib.timeout_add(int(max(0.0, self._until - now) * 1000) + 20, self._tick)
                return False
            self._run(33)                     # the typing, the waiting
            return False
        idle = now - self._ended
        if idle < looks.WIND_DOWN and self._kind in ("type", "wait") and not self._still:
            return True
        if idle < self._linger:               # at rest: no frames until it fades
            self._timer = GLib.timeout_add(int((self._linger - idle) * 1000) + 5, self._tick)
            return False
        found = self._bubble and self._bubble.home(near=(self._motion.x, self._motion.y))
        if found:                             # back into the bubble, where it is now
            self._home, self._returning = found, True
            self._motion = aim(self._motion, found[0], arm=looks.arm(self._style, self._size))
            self._run()
            return False
        if idle < self._linger + (0 if self._still else FADE):
            self._run()
            return False
        self._timer = 0
        self._remove()
        return False

    def _remove(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        moving = self._motion is not None and not self._motion.done
        self._bound = self._motion.goal if moving and self._beside and not self._returning else None
        if moving:                            # cut short: it starts again from here
            self._motion = Motion.at((self._motion.x, self._motion.y), self._motion.heading)
        if self._win:
            self._win.destroy()
            self._win = None
        self._returning = False
        if self._bubble:
            self._bubble.look_at(None)

    def _clear_of_bubble(self) -> bool:
        """Whether to thin out over the bubble. Not for a target that touches it: where
        it acts must be seen."""
        if not self._bubble:
            return False
        (hx, hy), radius = self._home
        goal = self._motion.goal
        away = math.hypot(goal[0] - hx, goal[1] - hy) - beyond(self._size)
        return self._returning or clear_of(away, radius) >= 1

    def _on_draw(self, _w, cr) -> bool:
        try:
            return self._draw(cr)
        except Exception as exc:              # not taken off from inside its own drawing
            serial = self._serial
            GLib.idle_add(lambda: self._failed(serial, exc) if serial == self._serial else None)
            return True

    def _draw(self, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        m, g = self._motion, self._monitor.get_geometry()
        now = time.monotonic()
        tip = (m.x - g.x - self._corner[0], m.y - g.y - self._corner[1])
        alpha = 1.0
        clear = self._clear_of_bubble()
        if clear:                         # over the bubble it is not drawn: the state shows
            (hx, hy), radius = self._home
            alpha = clear_of(math.hypot(m.x - hx, m.y - hy) - beyond(self._size), radius)
        elif self._ended is not None and not self._still:
            alpha = 1 - _smooth((now - self._ended - self._linger) / FADE)
        elif self._entering and not m.done:
            alpha = _smooth(m.t / APPEAR)
        if self._returning:
            looks.paint(cr, tip, name=self._style, size=self._size, color=self._color,
                        heading=m.heading, speed=math.hypot(m.vx, m.vy), bend=lean(m), alpha=alpha)
            return True
        if self._kind != "label":
            since, busy = -1.0 if self._arrived is None else now - self._arrived, 1.0
            over = self._ended if self._ended is not None else self._winding
            if over is not None:              # the typing stops where it is and comes to rest
                busy = 0.0 if self._still else max(0.0, 1 - (now - over) / looks.WIND_DOWN)
                if self._kind in ("type", "wait"):
                    since = over - self._arrived if self._arrived is not None else since
            looks.paint(cr, tip, name=self._style, size=self._size, color=self._color,
                        heading=m.heading, speed=math.hypot(m.vx, m.vy), bend=lean(m), kind=self._kind,
                        since=since, busy=busy, alpha=alpha, still=self._still)
        if self._text:
            if clear:                     # the text too stays off the bubble
                (hx, hy), radius = self._home
                px, py, w = self._pill
                left, top = m.x - tip[0] + px, m.y - tip[1] + py
                alpha = clear_of(math.hypot(hx - max(left, min(hx, left + w)),
                                            hy - max(top, min(hy, top + _PILL_H))), radius)
            self._draw_pill(cr, self._color, alpha)
        return True

    def _draw_pill(self, cr, rgb, alpha: float) -> None:
        x, y, w = self._pill
        r = _PILL_H / 2
        cr.new_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, math.pi / 2)
        cr.arc(x + r, y + r, r, math.pi / 2, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(*_GLASS, 0.9 * alpha)
        cr.fill_preserve()
        cr.set_source_rgba(*rgb, 0.9 * alpha)
        cr.set_line_width(1.2)
        cr.stroke()
        layout = self._text_layout(PangoCairo.create_context(cr))
        cr.move_to(x + 10, y + (_PILL_H - layout.get_pixel_size()[1]) / 2)
        cr.set_source_rgba(*_INK, alpha)
        PangoCairo.show_layout(cr, layout)


# --------------------------------------------------------------------- preview
class Demo:
    """A cursor playing its gestures in a box, without a window: the preview in
    Settings and the rendered videos. ``step`` then ``paint``."""

    #: (where, as shares of the box; gesture; seconds at rest once there)
    SCRIPT = (((0.30, 0.30), "click", 0.6), ((0.70, 0.62), "click", 0.6),
              ((0.25, 0.68), "double_click", 0.7), ((0.68, 0.30), "type", 1.4),
              ((0.45, 0.55), "wait", 1.4))

    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
        self._index = 0
        self._looped = False
        self._motion = Motion.at((width * 0.75, height * 0.75))
        self._since = -1.0
        self._arm = ARM
        self._go()

    def _go(self) -> None:
        (fx, fy), _gesture, _hold = self.SCRIPT[self._index]
        self._motion = aim(self._motion, (self.width * fx, self.height * fy), arm=self._arm,
                           within=(0.0, 0.0, self.width, self.height))
        self._since = -1.0

    @property
    def gesture(self) -> str:
        return self.SCRIPT[self._index][1]

    @property
    def loop_end(self) -> bool:
        """The last gesture has been shown: the script has just started again."""
        return self._looped

    def step(self, dt: float) -> None:
        if not self._motion.done:
            self._motion = advance(self._motion, dt)
            return
        self._since = max(0.0, self._since) + (dt if self._since >= 0 else 0.0)
        if self._since >= self.SCRIPT[self._index][2]:
            self._index = (self._index + 1) % len(self.SCRIPT)
            self._looped = self._index == 0
            self._go()

    def paint(self, cr, name: str, size: float, color) -> None:
        m, self._arm = self._motion, looks.arm(name, size)       # from the next trip on
        over = self.SCRIPT[self._index][2] - looks.WIND_DOWN
        looks.paint(cr, (m.x, m.y), name=name, size=size, color=color, heading=m.heading,
                    speed=math.hypot(m.vx, m.vy), bend=lean(m), kind=self.gesture,
                    since=self._since if "click" in self.gesture else min(self._since, over),
                    busy=1 - (self._since - over) / looks.WIND_DOWN)


# ------------------------------------------------------------------------ demo
def _demo_script(cursor: CompanionCursor, say: Callable[[str], None]) -> None:
    """Departure, turn, upright arrival, click, double click, typing, waiting, a new
    target mid-flight and a stop, at places relative to the first screen."""
    g = Gdk.Display.get_default().get_monitor(0).get_geometry()

    def at(fx: float, fy: float) -> Point:
        return (round(g.x + g.width * fx), round(g.y + g.height * fy))

    def go(point: Point, gesture: str, text: str, hold: float) -> None:
        handle = cursor.act(point, gesture, text)
        began = time.monotonic()
        say(f"{gesture} {point}: {handle.wait()} after {time.monotonic() - began:.3f} s")
        time.sleep(hold)

    go(at(0.62, 0.34), "click", "Ouvrir « Fichiers »", 0.9)
    go(at(0.22, 0.62), "click", "Choisir le dossier", 0.9)
    go(at(0.72, 0.70), "double_click", "Ouvrir le rapport", 1.0)
    go(at(0.35, 0.28), "type", "Écrit le titre", 1.6)
    cursor.finish()
    time.sleep(0.5)
    go(at(0.55, 0.55), "wait", "Attend la fenêtre", 1.6)
    say("change of target mid-flight")
    cursor.act(at(0.92, 0.20), "click", "Ailleurs")
    time.sleep(0.13)
    go(at(0.18, 0.22), "click", "Finalement ici", 0.9)
    say("stop mid-flight")
    handle = cursor.act(at(0.85, 0.85), "click", "Jamais fini")
    time.sleep(0.12)
    cursor.stop()
    say(f"stopped gesture: {handle.wait()}")


def main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Try the companion's cursor (it clicks nothing).")
    parser.add_argument("--demo", action="store_true", help="play every gesture")
    parser.add_argument("--at", nargs=2, type=float, metavar=("X", "Y"))
    parser.add_argument("--gesture", choices=GESTURES, default="click")
    parser.add_argument("--text", default="Ici")
    parser.add_argument("--style", choices=tuple(looks.STYLES))
    parser.add_argument("--size", type=int)
    parser.add_argument("--hold", type=float, default=2.0, help="seconds before leaving (--at)")
    args = parser.parse_args(argv)
    if not args.demo and not args.at:
        parser.error("--demo or --at X Y")
    if not Gtk.init_check()[0]:
        print("❌ No display.")
        return 1
    if args.style or args.size:
        from dataclasses import replace as with_
        from loquivox import config
        config.CFG = with_(config.CFG, **{key: value for key, value in (
            ("COMPANION_CURSOR_STYLE", args.style), ("COMPANION_CURSOR_SIZE", args.size)) if value})
    cursor = CompanionCursor()

    def play() -> None:
        try:
            if args.demo:
                _demo_script(cursor, lambda line: print(line, flush=True))
            else:
                print(cursor.act(tuple(args.at), args.gesture, args.text).wait(), flush=True)
                time.sleep(args.hold)
        finally:
            cursor.erase()
            GLib.idle_add(Gtk.main_quit)

    threading.Thread(target=play, daemon=True).start()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
