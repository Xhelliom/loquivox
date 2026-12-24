"""
The companion's own cursor: shows where it is about to act, and says when to act.

Its look and size are ``[companion] cursor_style`` / ``cursor_size``, read at
every gesture (``companion_cursor_styles``: the drawing, shared with the preview
in Settings, ``Demo`` below).

With ``[companion] cursor_from_bubble`` (a trial, off) it comes out of the
companion's bubble and flies back into it instead of fading where it is, drawn
less and less as it gets over the bubble so the state there is never hidden, and
tells the bubble where it is so that it can look that way.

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
caller that does not know where it acts says so in words instead: gesture
"label" draws the line of text alone, centred on the point it is given.

The motion is a critically damped spring chasing a point that eases along a
slightly curved path, so it starts, flows and brakes without bouncing, and a new
target bends the course instead of cutting it. The cursor turns into its course a
little late and is upright again before it touches. ``Motion`` / ``aim`` /
``advance`` are pure (``tests/test_companion_cursor.py``). With GTK animations
off it just slides straight, unturned, with no ripple.

The surface is one small layer-shell window moved by its margins, click-through
and focus-less. A timer runs only while something moves.

    python -m loquivox.ui.companion_cursor --demo
    python -m loquivox.ui.companion_cursor --at 600 400 --gesture type --text "Écrit…"
"""
from __future__ import annotations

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

GESTURES = ("click", "double_click", "type", "wait", "label")

# --------------------------------------------------------------------- physics
STIFFNESS = 42.0            # rad/s of the spring (critically damped: friction, no bounce)
MAX_TRAVEL = 0.40           # s after the last aim: the tip is put on the target
TURN_TAU = 0.03             # s the arrow lags behind its course
BOW = 0.10                  # sideways bulge of the path, as a share of its length
BOW_MAX = 70.0              # px
_STEP = 1 / 480


_smooth = looks.smooth


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


@dataclass(frozen=True)
class Motion:
    """Where the tip is and where it is going. Immutable: ``advance`` returns the next one."""
    x: float
    y: float
    goal: Point
    start: Point                 # where the chased point left from at the last ``aim``
    vx: float = 0.0
    vy: float = 0.0
    heading: float = REST
    t: float = 0.0               # s since the last ``aim``
    duration: float = 0.0        # s the chased point takes to reach the goal
    bow: float = 0.0             # px of sideways bulge
    plain: bool = False          # animations off: a straight slide
    done: bool = False

    @classmethod
    def at(cls, point: Point) -> "Motion":
        x, y = point
        return cls(x, y, goal=(x, y), start=(x, y), done=True)

    def chased(self) -> Point:
        """The point the spring pulls toward, ``t`` seconds after the last ``aim``."""
        k = _smooth(self.t / self.duration) if self.duration else 1.0
        dx, dy = self.goal[0] - self.start[0], self.goal[1] - self.start[1]
        side = self.bow * math.sin(math.pi * k) / (math.hypot(dx, dy) or 1.0)
        return (self.start[0] + dx * k + dy * side, self.start[1] + dy * k - dx * side)


def aim(m: Motion, goal: Point, plain: bool = False) -> Motion:
    """A new target, from rest or mid-flight: position, speed and heading carry over."""
    # mid-flight the chased point keeps its place, so the pull does not jump
    start = m.chased() if not m.done else (m.x, m.y)
    dist = math.hypot(goal[0] - start[0], goal[1] - start[1])
    if plain:
        return replace(m, goal=goal, start=(m.x, m.y), t=0.0, duration=0.15, bow=0.0,
                       heading=REST, vx=0.0, vy=0.0, plain=True, done=False)
    return replace(m, goal=goal, start=start, t=0.0, plain=False, done=False,
                   duration=min(0.21, 0.14 + dist / 12000),
                   bow=min(BOW_MAX, BOW * dist) if m.done else 0.0)


def advance(m: Motion, dt: float) -> Motion:
    """``m`` after ``dt`` seconds. Pure."""
    if m.done or dt <= 0:
        return m
    x, y, vx, vy, heading, t = m.x, m.y, m.vx, m.vy, m.heading, m.t
    n = max(1, math.ceil(dt / _STEP))
    h = dt / n
    w = STIFFNESS
    for _ in range(n):
        t += h
        cx, cy = replace(m, t=t).chased()
        if m.plain:
            x, y = cx, cy
        else:
            vx += (w * w * (cx - x) - 2 * w * vx) * h
            vy += (w * w * (cy - y) - 2 * w * vy) * h
            x += vx * h
            y += vy * h
            left = math.hypot(m.goal[0] - x, m.goal[1] - y)
            speed = math.hypot(vx, vy)
            # turned into the course when it moves fast and still has way to go
            follow = _smooth((left - 14) / 90) * _smooth((speed - 120) / 500)
            want = REST + follow * _wrap(math.atan2(vy, vx) - REST)
            heading += _wrap(want - heading) * (1 - math.exp(-h / TURN_TAU))
        left = math.hypot(m.goal[0] - x, m.goal[1] - y)
        settled = (t >= m.duration and left < 1.0 and math.hypot(vx, vy) < 90
                   and abs(_wrap(heading - REST)) < 0.12)
        if settled or t >= (m.duration if m.plain else MAX_TRAVEL):
            return replace(m, x=m.goal[0], y=m.goal[1], vx=0.0, vy=0.0,
                           heading=REST, t=t, done=True)
    return replace(m, x=x, y=y, vx=vx, vy=vy, heading=heading, t=t)


def lean(m: Motion) -> float:
    """-1..1: how much what trails behind curves. The heading lags behind the course in
    a turn, and the tail is still on the way it came by."""
    if m.done or m.plain:
        return 0.0
    return looks.speed_share(math.hypot(m.vx, m.vy)) * math.sin(math.atan2(m.vy, m.vx) - m.heading)


# --------------------------------------------------------------------- drawing
LINGER = 1.6                 # s a finished gesture stays on screen
FADE = 0.2                   # s
APPEAR = 0.12                # s: one that was not there grows as it comes in
BUSY_MAX = 30.0              # s: a "type"/"wait" nobody finishes fades by itself
ENTRY = (190.0, 130.0)       # px: where a cursor that was not there comes in from
TEXT_MAX = 48                # characters
_PILL_GAP, _PILL_H = 16, 26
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
        self._bubble = None                      # cb, when tied to the bubble for this gesture
        self._home = None                        # (centre, radius) of the bubble
        self._returning = False                  # flying back into it
        self._entering = False                   # it was not on screen: it grows in
        self._erased = False                     # taken off for a capture only: ``rest`` puts it back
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
        self._bubble = self._home = None
        self._returning = False
        if from_bubble() and not self._still and gesture != "label":
            from loquivox.ui import companion_bubble as cb
            found = cb.home(near=goal)
            if found:
                self._bubble, self._home = cb, found
                if motion is None:
                    motion = Motion.at(found[0])
        if gesture == "label" or self._kind == "label":
            motion = Motion.at(goal)          # a line of text: no flight to or from it
        if motion is None:                    # comes in from the side that has room
            sx = -1 if goal[0] - g.x > g.width / 2 else 1
            sy = -1 if goal[1] - g.y > g.height / 2 else 1
            motion = Motion.at((goal[0] + sx * ENTRY[0], goal[1] + sy * ENTRY[1]))
        self._motion = aim(motion, goal, plain=self._still)
        self._kind, self._text = gesture, _short(text)
        self._color = theme_color()
        self._style, self._size = chosen_look()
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
            self._motion = Motion.at((self._motion.x, self._motion.y))
        fresh = self._win is None
        if fresh:                             # erased for a capture: back where it was
            self._win = _Window(self._monitor, self._on_draw)
            self._erased = self._entering = False
        if fresh or self._ended is not None:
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
            self._win.set_size_request(math.ceil(w) + 1, math.ceil(h))
            self._win.resize(math.ceil(w) + 1, math.ceil(h))
            return
        pad = looks.reach(self._style, self._size)
        st, size = looks.style(self._style), self._size
        below, above = st.below * size + 6, st.above * size + 6      # the text stays off the cursor
        left = bool(width) and goal[0] + _PILL_GAP + width > g.x + g.width
        up = goal[1] + below + _PILL_H > g.y + g.height
        side = max(pad, _PILL_GAP + width) if width else pad
        under = max(pad, below + _PILL_H) if width and not up else pad
        over = max(pad, above + _PILL_H) if width and up else pad
        tip = (side if left else pad, over)
        self._tip = tip
        px = tip[0] - _PILL_GAP - width if left else tip[0] + _PILL_GAP
        py = tip[1] - above - _PILL_H if up else tip[1] + below
        self._pill = (px, py, width)
        w, h = math.ceil(pad + side) + 1, math.ceil(over + under) + 1
        self._win.set_size_request(w, h)
        self._win.resize(w, h)

    def _text_layout(self, context) -> "Pango.Layout":
        layout = Pango.Layout.new(context)
        layout.set_font_description(Pango.FontDescription("Sans 10"))
        layout.set_text(self._text, -1)
        return layout

    def _place(self) -> None:
        """Margins are whole pixels; the fraction is left to the drawing (``_on_draw``)."""
        g = self._monitor.get_geometry()
        GtkLayerShell.set_margin(self._win, GtkLayerShell.Edge.LEFT,
                                 math.floor(self._motion.x - g.x - self._tip[0]))
        GtkLayerShell.set_margin(self._win, GtkLayerShell.Edge.TOP,
                                 math.floor(self._motion.y - g.y - self._tip[1]))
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
            self._motion = aim(self._motion, found[0])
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
        if self._motion and not self._motion.done:       # cut short: it starts again from here
            self._motion = Motion.at((self._motion.x, self._motion.y))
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
        lx, ly = m.x - g.x - self._tip[0], m.y - g.y - self._tip[1]
        tip = (self._tip[0] + lx - math.floor(lx), self._tip[1] + ly - math.floor(ly))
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
        self._go()

    def _go(self) -> None:
        (fx, fy), _gesture, _hold = self.SCRIPT[self._index]
        self._motion = aim(self._motion, (self.width * fx, self.height * fy))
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
        m = self._motion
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
