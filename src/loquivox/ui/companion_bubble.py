"""
The companion's bubble: a drop of water on the desktop, no transcript.

A 56 px glass drop (Cairo, no WebView) in an 88 px window that leaves room for
its shadow. The *water* says the state: light blue on local standby, RED as soon
as a cloud session is open (the cost is visible), faded grey when silent.
Colours are crossfaded by springs, never cut. The waves say the voice: their
height follows the real audio level, rightwards when the user talks, leftwards
(with a faint white glow) when the companion does, a barely-there sway on
standby, flat and still when silent. While a reply is awaited (``thinking``) the
water rests and a white arc circles inside the rim. Never takes focus, and only the
drop (or the stowed tab) takes the pointer: the margin around lets clicks through.
Drag it anywhere; the spot is remembered in settings.json. A click calls
``on_click``, a right click pops a menu of presence modes.

Stowing: drop it against any of the four edges (or throw it toward it: the
release velocity is projected like a scroll's) and it flattens against the edge
like a drop that sticks, then slides behind the screen, leaving a thin tab in
the state's colour (red = cloud open, so the cost stays visible). A click or a
half second of hover brings it back by the reverse motion; pulling the tab
detaches it. In a corner one edge wins. At the top or bottom the tab lies flat and
the window moves to the overlay layer, so a bar cannot hide it. An opening session leaves it stowed and the tab breathes. Resize:
mouse wheel on the drop or Settings → Companion → General, ``DROP_MIN``..
``DROP_MAX`` px; the window, the waves and the glass follow the scale. Edge,
stowed state and size live in settings.json like the position.

Motion: every value is a spring that restarts from what is on screen, so any
animation can be interrupted. The render timer runs at ~60 fps only while
something moves, 15 fps for the standby sway, ~30 fps for a stowed tab that
breathes during a session, and not at all otherwise (a stowed idle tab: never). With
GTK animations off there are no waves and no springs: colour and water level
alone carry the state.

Wayland: gtk-layer-shell anchored top+right, dragged by changing the margins
(``begin_move_drag`` only exists on X11). X11: a keep-above POPUP moved by hand.

    python -m loquivox.ui.companion_bubble --demo   # cycles states, fake audio level
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence, Tuple

import cairo

from loquivox.config import CFG
from loquivox.decorators import run_on_main_thread
from loquivox.platform import SESSION_TYPE
from loquivox.state import STATE, SettingsManager
from loquivox.ui.recording_overlay import HAS_LAYER_SHELL

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, GLib, Gtk

if HAS_LAYER_SHELL:
    from gi.repository import GtkLayerShell

SIZE = 88                        # window side, px: the drop plus its shadow and glow
DROP = 56                        # the drop's diameter, px (logical: GTK scales it)
DEFAULT_POSITION = (24, 24)      # (distance from the right edge, from the top)
SETTINGS_KEY = "companion_position"
SIZE_KEY = "companion_size"      # the drop's diameter, px
DOCK_KEY = "companion_dock"      # the edge (``EDGES``) when stowed, else absent
EDGES = ("right", "left", "top", "bottom")     # in a corner, the first of these wins a tie
DROP_MIN, DROP_MAX, DROP_STEP = 32, 96, 4
TAB_HIT = 10                     # px of the window left on screen when stowed (the click
                                 # target): at the default size, more when bigger, never less
TAB_THICK = 5                    # px the visible tab is thick, at the default size
EDGE_SNAP = 16                   # px from the edge (after projecting the throw) that stows
HOVER_REVEAL_MS = 500            # hover this long on the tab and it comes out
DECEL = 0.99                     # scroll deceleration rate used to project a throw
DRAG_THRESHOLD = 4               # px of travel before a press becomes a drag
SILENT_ALPHA = 0.6               # the grey water of the silent mode
WATER = 0.55                     # share of the drop filled with water
LOUD = 0.02                      # level above which the waves count as moving
HOVER_SCALE = 1.04               # the drop under the pointer

# state → water colour (r, g, b). Cost reads from colour, who talks from motion.
_BLUE, _RED, _GREY = (0.353, 0.706, 0.941), (0.898, 0.282, 0.302), (0.55, 0.57, 0.60)
STATES = {
    "idle":      _BLUE,   # local standby
    "listening": _RED,    # the user talks to an open cloud session
    "thinking":  _RED,    # a reply is being worked out (model or tool)
    "speaking":  _RED,    # the companion talks
    "cloud":     _RED,    # a cloud session is open and billed
    "silent":    _GREY,   # muted
}


class Spring:
    """Damped spring (Apple's response/damping): chases ``target`` from wherever it is."""

    def __init__(self, value: float = 0.0, response: float = 0.3, damping: float = 1.0):
        self.value = self.target = value
        self.velocity = 0.0
        self.response, self.damping = response, damping

    def step(self, dt: float) -> None:
        w = 2 * math.pi / self.response
        n = max(1, math.ceil(dt * 120))
        h = dt / n
        for _ in range(n):
            self.velocity += (w * w * (self.target - self.value)
                              - 2 * self.damping * w * self.velocity) * h
            self.value += self.velocity * h

    @property
    def rest(self) -> bool:
        return abs(self.target - self.value) < 1e-3 and abs(self.velocity) < 1e-2

    def jump(self) -> None:
        self.value, self.velocity = self.target, 0.0


def wave_dir(state: str) -> int:
    """+1: waves run left to right (the user talks); -1: right to left (the companion)."""
    return -1 if state == "speaking" else 1


def tick_interval(state: str, *, moving: bool, loud: bool, anim: bool, visible: bool,
                  docked: bool = False, rates: Optional[Mapping[str, int]] = None) -> int:
    """Render timer period in ms; 0 = no timer. ``moving``: a spring is still travelling.
    ``docked``: stowed, where only a session's breathing tab is worth a timer.
    ``rates``: a style's own periods per state, which then override the level too."""
    if not visible or not anim:
        return 0
    if moving:
        return 16
    if docked:
        return 33 if state in ("cloud", "listening", "thinking", "speaking") else 0
    if rates and state in rates:
        return rates[state]
    if loud or state in ("listening", "thinking", "speaking"):
        return 16
    return 0 if state == "silent" else 66


@dataclass
class Look:
    """Everything ``paint`` needs, as plain numbers (so it can be drawn offscreen)."""
    rgb: Tuple[float, float, float]
    alpha: float = 1.0          # water opacity
    level: float = 0.0          # smoothed audio level 0..1
    amp: float = 1.0            # 0 = flat water, 1 = full waves
    phase: Tuple[float, float] = (0.0, 0.0)
    scale: float = 1.0
    opacity: float = 1.0
    stretch: float = 0.0        # 0..0.08 along ``angle``
    angle: float = 0.0
    speaking: float = 0.0       # 0..1 white inner glow
    thinking: float = 0.0       # 0..1 the circling arc (``paint_thinking``)
    state: str = "idle"         # for the alternative styles (companion_bubble_styles)
    edge: str = "right"         # the edge a stowed tab sticks to (set by ``paint_window``)
    gaze: Tuple[float, float] = (0.0, 0.0)  # toward the companion's cursor, length 0..1


def paint(cr: cairo.Context, look: Look) -> None:
    c, r = SIZE / 2, DROP / 2
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    cr.push_group()
    cr.translate(c, c)
    cr.rotate(look.angle)
    cr.scale(look.scale * (1 + look.stretch), look.scale / (1 + look.stretch))
    cr.rotate(-look.angle)
    # soft drop shadow: a few concentric arcs, so it shows on light and dark alike
    for i in range(5):
        cr.set_source_rgba(0, 0, 0, 0.25 / 5)
        cr.arc(0, 2.5, r + 1 + i * 2.2, 0, 2 * math.pi)
        cr.fill()
    # glass body
    body = cairo.RadialGradient(-r * .3, -r * .3, r * .1, 0, 0, r)
    body.add_color_stop_rgba(0, 0.95, 0.98, 1, 0.16)
    body.add_color_stop_rgba(1, 0.80, 0.88, 1, 0.34)
    cr.set_source(body)
    cr.arc(0, 0, r, 0, 2 * math.pi)
    cr.fill()
    # water: two sines of different phase and speed, clipped to the drop
    cr.save()
    cr.arc(0, 0, r - 0.5, 0, 2 * math.pi)
    cr.clip()
    top = r - 2 * r * (WATER + 0.12 * look.level)
    a1 = look.amp * (0.8 + 6.0 * look.level)
    a2 = a1 * 0.5
    pts = [(x, top + a1 * math.sin(x * 0.19 + look.phase[0]) + a2 * math.sin(x * 0.33 + look.phase[1]))
           for x in range(int(-r) - 1, int(r) + 2, 2)]
    cr.move_to(pts[0][0], r + 1)
    for x, y in pts:
        cr.line_to(x, y)
    cr.line_to(pts[-1][0], r + 1)
    cr.close_path()
    cr.set_source_rgba(*look.rgb, 0.85 * look.alpha)
    cr.fill()
    cr.move_to(*pts[0])
    for x, y in pts[1:]:
        cr.line_to(x, y)
    cr.set_source_rgba(1, 1, 1, 0.5 * look.alpha)
    cr.set_line_width(1.2)
    cr.stroke()
    if look.speaking > 0.01:            # faint white glow from the rim inwards
        glow = cairo.RadialGradient(0, 0, r * .55, 0, 0, r)
        glow.add_color_stop_rgba(0, 1, 1, 1, 0)
        glow.add_color_stop_rgba(1, 1, 1, 1, 0.30 * look.speaking)
        cr.set_source(glow)
        cr.paint()
    cr.restore()
    # specular highlight, top left
    cr.save()
    cr.translate(-r * .36, -r * .46)
    cr.rotate(-0.6)
    cr.scale(r * .34, r * .17)
    cr.arc(0, 0, 1, 0, 2 * math.pi)
    cr.restore()
    cr.set_source_rgba(1, 1, 1, 0.35)
    cr.fill()
    # 1 px light rim
    cr.set_source_rgba(1, 1, 1, 0.25)
    cr.set_line_width(1)
    cr.arc(0, 0, r - 0.5, 0, 2 * math.pi)
    cr.stroke()
    paint_thinking(cr, look)
    cr.pop_group_to_source()
    cr.paint_with_alpha(look.opacity)


def paint_thinking(cr: cairo.Context, look: Look) -> None:
    """A white arc circling inside the rim (origin = the drop's centre), faded in by
    ``look.thinking``; every style draws it. Still, it reads as a mark of its own."""
    if look.thinking <= 0.01:
        return
    a0 = -look.phase[0]
    cr.save()
    cr.new_path()
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for rgba, width in (((0, 0, 0, 0.35), 5.0), ((1, 1, 1, 0.95), 2.8)):   # dark edge: legible on water
        cr.set_source_rgba(*rgba[:3], rgba[3] * look.thinking)
        cr.set_line_width(width)
        cr.arc(0, 0, DROP / 2 - 6, a0, a0 + 1.9)
        cr.stroke()
    cr.restore()


def load_position() -> Tuple[int, int]:
    try:
        x, y = SettingsManager.load()[SETTINGS_KEY]
        return int(x), int(y)
    except Exception:
        return DEFAULT_POSITION


def save_position(pos: Tuple[int, int]) -> None:
    try:
        SettingsManager.update(SETTINGS_KEY, [int(pos[0]), int(pos[1])])
    except Exception as e:
        print(f"⚠️ Failed to save companion position: {e}")


def clamp(pos: Tuple[int, int], screen: Tuple[int, int], size: int = SIZE) -> Tuple[int, int]:
    """Keep the whole bubble on screen."""
    return (max(0, min(pos[0], screen[0] - size)),
            max(0, min(pos[1], screen[1] - size)))


def window_size(drop: float) -> int:
    """The window that holds a ``drop`` px drop plus its shadow."""
    return round(drop * SIZE / DROP)


def clamp_drop(drop) -> int:
    return max(DROP_MIN, min(DROP_MAX, int(round(drop))))


def load_size() -> int:
    try:
        return clamp_drop(SettingsManager.load()[SIZE_KEY])
    except Exception:
        return DROP


def save_size(drop: int) -> None:
    try:
        SettingsManager.update(SIZE_KEY, clamp_drop(drop))
    except Exception as e:
        print(f"⚠️ Failed to save companion size: {e}")


def load_dock() -> Optional[str]:
    edge = SettingsManager.load().get(DOCK_KEY)
    return edge if edge in EDGES else None


def save_dock(edge: Optional[str]) -> None:
    try:
        SettingsManager.update(DOCK_KEY, edge)
    except Exception as e:
        print(f"⚠️ Failed to save companion dock: {e}")


def _vertical(edge: str) -> bool:
    """The edge lies along the vertical axis: it moves margin-top, and its tab lies flat."""
    return edge in ("top", "bottom")


def over_bars(edge: str) -> bool:
    """Stowed there, the window goes on the overlay layer: a desktop bar sits on the top one."""
    return _vertical(edge)


def rest_margin(edge: str, w: int, extent: int) -> int:
    """The margin (right, or top for top/bottom; ``extent``: the screen's width or height)
    of a bubble sitting against ``edge``: the shadow margin is the gap."""
    return 0 if edge in ("right", "top") else extent - w


def shown_px(reach: float, w: int) -> int:
    """``TAB_HIT``, or what a style's tab ``reach``es if more, at the default size, scaled
    to a ``w`` px window (never under ``TAB_HIT``): the px left on screen when stowed
    (``Theme.reach``), or clickable (``Theme.hit``)."""
    return max(TAB_HIT, round(max(reach, TAB_HIT) * w / SIZE))


def docked_margin(edge: str, w: int, extent: int, shown: int = TAB_HIT) -> int:
    """The same margin once stowed: only ``shown`` px of the window stay on screen."""
    return -(w - shown) if edge in ("right", "top") else extent - shown


def at_edge(edge: str, pos: Tuple[int, int], w: int, screen: Tuple[int, int]) -> Tuple[int, int]:
    """``pos`` (margin-right, top) moved against ``edge``, kept where it is along it."""
    if _vertical(edge):
        return pos[0], rest_margin(edge, w, screen[1])
    return rest_margin(edge, w, screen[0]), pos[1]


def release_edge(pos: Tuple[int, int], v: Tuple[float, float], drop: int,
                 screen: Tuple[int, int]) -> Optional[str]:
    """Which edge a release stows the bubble against, if any. ``pos`` = (margin-right, top),
    ``v`` the pointer's px/s (+ = rightwards, downwards): the throw is projected like a
    scroll's (``DECEL``), so a flick toward an edge counts even from a few hundred px away."""
    w = window_size(drop)
    shadow = (w - drop) / 2
    tx, ty = (s / 1000 * DECEL / (1 - DECEL) for s in v)
    gaps = {"right": pos[0] - tx, "left": screen[0] - w - pos[0] + tx,     # of the window to each
            "top": pos[1] + ty, "bottom": screen[1] - w - pos[1] - ty}     # edge, once thrown
    edge = min(EDGES, key=gaps.get)
    # The drop's own gap is the shadow more. A big drop's shadow alone passes EDGE_SNAP:
    # the window flat against the edge (the drag's clamp) must always stow.
    return edge if gaps[edge] + shadow <= max(EDGE_SNAP, shadow) else None


def velocity(trace) -> Tuple[float, float]:
    """px/s from the last ~80 ms of ``(t, x, y)`` samples (x, y in screen axes)."""
    if len(trace) < 2:
        return 0.0, 0.0
    t1, x1, y1 = trace[-1]
    old = next((p for p in trace if t1 - p[0] <= 0.08), trace[-2])
    if old is trace[-1]:
        old = trace[-2]
    dt = max(t1 - old[0], 1e-3)
    return (x1 - old[1]) / dt, (y1 - old[2]) / dt


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def tab_length(unit: float, pulse: float = 0.0) -> float:
    """The stowed tab's length, px; ``pulse`` 0..1 is its breathing."""
    return max(14.0, DROP * unit * 0.55) * (1 + 0.25 * pulse)


def input_region(w: int, drop: float, dock: float, edge: str,
                 tab_len: Optional[float] = None, shown: int = TAB_HIT,
                 hit: int = TAB_HIT) -> cairo.Region:
    """Where the ``w`` px window takes the pointer: the drop (``drop`` px, hovered size
    plus its 1 px rim) while it is drawn, the on-screen strip along the tab while that
    is (``dock`` 0 → 1 = stowed against ``edge``). The rest of the window — shadow and
    glow margin — lets every click through to what lies below. ``tab_len``: the length
    of a style's own tab (default: the pill's); ``shown``: what the stowed window leaves
    on screen, of which the ``hit`` px along the edge take the click."""
    c = w / 2
    rects = []
    if dock < 0.8:                      # paint_window has faded the drop out by there
        r = drop / 2 * HOVER_SCALE + 1
        for y in range(w):              # a disc, one row at a time
            dy = max(0.0, abs(y + 0.5 - c) - 0.5)
            if dy < r:
                half = math.sqrt(r * r - dy * dy)
                x0, x1 = max(0, math.floor(c - half)), min(w, math.ceil(c + half))
                rects.append(cairo.RectangleInt(x0, y, x1 - x0, 1))
    if dock > 0.7:                      # the tab is showing
        length = tab_len or tab_length(drop / DROP, 1.0)    # at full breath: the target does not throb
        y0, y1 = math.floor(c - length / 2), math.ceil(c + length / 2)
        x = shown - hit if edge in ("right", "bottom") else w - shown
        rect = (y0, x, y1 - y0, hit) if _vertical(edge) else (x, y0, hit, y1 - y0)
        rects.append(cairo.RectangleInt(*rect))
    return cairo.Region(rects)


def paint_listening(cr: cairo.Context, w: int, dock: float, e: int, vertical: bool,
                    edge_x: float, shown: int) -> None:
    """The mark of active listening and of a meeting's recording, whatever the style: a ringed red dot on the drop's
    shoulder, which follows the tab when the bubble is stowed."""
    corner, mid = w / 2 + DROP * w / SIZE * 0.34, w / 2
    across, along = edge_x - e * min(shown, w) / 2, mid - DROP * w / SIZE * 0.34
    stowed = (along, across) if vertical else (across, along)
    x = corner + (stowed[0] - corner) * dock
    y = (w - corner) + (stowed[1] - (w - corner)) * dock
    ring = 6.0 + (min(6.0, shown / 2) - 6.0) * dock   # stowed: it fits what stays on screen
    for radius, colour in ((ring, (1, 1, 1)), (ring * 0.75, (0.90, 0.16, 0.20))):
        cr.new_path()
        cr.arc(x, y, radius, 0, 2 * math.pi)
        cr.set_source_rgb(*colour)
        cr.fill()


def paint_window(cr: cairo.Context, look: Look, *, w: int = SIZE, unit: float = 1.0,
                 dock: float = 0.0, edge: int = 1, edge_x: float = 0.0, pulse: float = 0.0,
                 draw: Callable = None, tab: Callable = None, shown: int = TAB_HIT,
                 vertical: bool = False) -> None:
    """The whole window: the drop (``draw``, in its SIZE box, scaled by ``unit`` and
    centred in ``w``), squashed against the screen edge as ``dock`` goes 0 → 1 (``edge``:
    +1 right, -1 left, or with ``vertical`` +1 bottom, -1 top; ``edge_x`` = where the
    screen edge falls in window coordinates, along that axis), then the tab that stays on
    screen: a style's ``tab(cr, look, unit)``, drawn with the origin on the screen edge
    (``shown`` px of the window in from it) and -x into the screen — turned a quarter for
    top and bottom (``look.edge`` says which) — else the pill. Everything fades by
    springs' values, never cut."""
    draw = draw or paint
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(0, 0, 0, 0)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_OVER)
    s = max(0.0, dock)
    fade = 1.0 - _smooth((s - 0.45) / 0.35)
    if fade > 0.002:
        cr.save()
        if s > 0:   # the blob: pressed flat against the edge as the drop reaches it, taller as it flattens
            outer = w / 2 + edge * DROP / 2 * unit
            k = _smooth(edge * (outer - edge_x) / (DROP * unit * 0.5))
            ax, ay = (w / 2, edge_x) if vertical else (edge_x, w / 2)
            cr.translate(ax, ay)
            cr.scale(*((1 + 0.22 * k, 1 - 0.65 * k) if vertical else (1 - 0.65 * k, 1 + 0.22 * k)))
            cr.translate(-ax, -ay)
        cr.translate(w / 2, w / 2)
        cr.scale(unit, unit)
        cr.translate(-SIZE / 2, -SIZE / 2)
        draw(cr, Look(**{**look.__dict__, "opacity": look.opacity * fade}))
        cr.restore()
    tabbed = _smooth((s - 0.7) / 0.3)
    if tabbed <= 0.002:
        return
    cr.save()
    side = edge
    if vertical:        # the right edge's tab, turned a quarter round the window's centre
        cr.translate(w / 2, w / 2)
        cr.rotate(edge * math.pi / 2)
        cr.translate(-w / 2, -w / 2)
        side = 1
    if tab:
        name = ("bottom" if edge > 0 else "top") if vertical else ("right" if edge > 0 else "left")
        cr.translate(shown if side > 0 else w - shown, w / 2)
        cr.scale(side, 1)
        cr.push_group()
        tab(cr, Look(**{**look.__dict__, "edge": name}), unit)
        cr.pop_group_to_source()
        cr.paint_with_alpha(tabbed)
    else:
        thick = (TAB_THICK + 2 * pulse) * unit
        length = tab_length(unit, pulse)
        x = (shown if side > 0 else w - shown) - thick        # centred on the screen edge: the outer half is offscreen
        y = (w - length) / 2
        rad = thick
        cr.new_sub_path()
        for cx, cy, a0 in ((x + 2 * thick - rad, y + rad, -90), (x + 2 * thick - rad, y + length - rad, 0),
                           (x + rad, y + length - rad, 90), (x + rad, y + rad, 180)):
            cr.arc(cx, cy, rad, math.radians(a0), math.radians(a0 + 90))
        cr.close_path()
        cr.set_source_rgba(*look.rgb, (0.7 + 0.3 * pulse) * look.alpha * tabbed)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.25 * tabbed)
        cr.set_line_width(1)
        cr.stroke()
    cr.restore()


_on_screen: Optional["CompanionBubble"] = None   # the bubble the cursor leaves from


def home(near: Optional[Tuple[float, float]] = None) -> Optional[Tuple[Tuple[float, float], float]]:
    """(centre, radius) of the bubble on screen, in the compositor's global logical
    coordinates, or None. GTK thread. ``near``: a point whose monitor the centre is
    brought onto, for a bubble sitting on another one."""
    bubble = _on_screen
    if bubble is None or not bubble.get_mapped():
        return None
    centre = bubble.centre(near)
    return centre, bubble._drop / 2


def look_at(point: Optional[Tuple[float, float]]) -> None:
    """The cursor is at ``point`` (None: it is gone). GTK thread."""
    if _on_screen is not None:
        _on_screen.look_toward(point)


def say(text: str) -> bool:
    """A short message beside the bubble on screen; False without one."""
    if _on_screen is None:
        return False
    _on_screen.say(text)
    return True


def gaze_toward(centre: Tuple[float, float], point: Tuple[float, float],
                radius: float) -> Tuple[float, float]:
    """The direction of ``point`` seen from the bubble, growing from nothing while the
    cursor is still over it to a full 1 one radius further out."""
    dx, dy = point[0] - centre[0], point[1] - centre[1]
    d = math.hypot(dx, dy)
    k = _smooth((d - radius * 0.5) / (radius * 1.5)) / d if d > 1e-6 else 0.0
    return dx * k, dy * k


def _theme():
    """The chosen style's ``Theme``; imported here because the styles import this module."""
    from loquivox.ui.companion_bubble_styles import current_theme
    return current_theme()


class Drag:
    """Pointer → margins, no GTK. The travel is always measured from the press:
    pos = pos at press + (pointer - press point), neither ever updated.

    What the pointer coordinates are relative to depends on the compositor.
    ``"click"``: the surface as it was at the press (niri; X11 root coords) —
    travel is ``p - press``. ``"surface"``: the surface as it is now, so a move
    we applied shows up as a jump back — travel is ``p - press + moved``.
    Pass ``mode`` when known (X11); otherwise the first step is DECIDE_AT px
    (both readings agree before anything has moved) and the next event tells
    them apart: it either followed the pointer or stayed near the press."""

    DECIDE_AT = 16   # px of first step: far enough apart to tell the readings
    size = SIZE      # the window's side, for the clamp

    def __init__(self) -> None:
        self.press: Optional[Tuple[float, float, Tuple[int, int]]] = None
        self.dragging = False
        self.mode: Optional[str] = None

    def start(self, x: float, y: float, pos: Tuple[int, int], mode: Optional[str] = None) -> None:
        self.press, self.dragging, self.mode = (x, y, pos), False, mode
        self._moved = (0.0, 0.0)    # surface displacement applied so far, screen axes

    def motion(self, x: float, y: float, screen: Tuple[int, int]):
        """New (margin-right, margin-top) and the (dx, dy) travelled, or None."""
        if self.press is None:
            return None
        px, py, (mr, mt) = self.press
        mx, my = self._moved
        a = (x - px, y - py)                  # coordinates relative to the press
        b = (a[0] + mx, a[1] + my)            # relative to the surface as moved
        moved = math.hypot(mx, my)
        if self.mode is None:
            if not moved:
                # Nothing moved yet, so both readings agree: wait for a first
                # step big enough to tell them apart on the next event.
                if math.hypot(*a) < self.DECIDE_AT:
                    self.dragging = self.dragging or math.hypot(*a) >= DRAG_THRESHOLD
                    return None
            else:
                # We moved the surface by `moved`. Coordinates tied to the press
                # have followed the pointer (≈ moved along that direction);
                # coordinates tied to the surface have stayed near the press (≈ 0).
                along = (a[0] * mx + a[1] * my) / moved
                self.mode = "click" if along >= moved / 2 else "surface"
        dx, dy = b if self.mode == "surface" else a
        self.dragging = self.dragging or math.hypot(dx, dy) >= DRAG_THRESHOLD
        if not self.dragging:
            return None
        pos = clamp((round(mr - dx), round(mt + dy)), screen, self.size)
        self._moved = (mr - pos[0], pos[1] - mt)
        return pos, (dx, dy)


NOTE_WIDTH, NOTE_ROOM, NOTE_SEC = 320, 90, 5    # px, px, seconds


def note_widget(text: str) -> Gtk.Widget:
    """What ``CompanionBubble.say`` shows: the words, wrapped, in a frame."""
    label = Gtk.Label(label=text)
    label.set_line_wrap(True)
    label.set_max_width_chars(36)
    for side in ("start", "end", "top", "bottom"):
        getattr(label, f"set_margin_{side}")(10)
    frame = Gtk.Frame()
    frame.add(label)
    return frame


class CompanionBubble(Gtk.Window):
    def __init__(self, on_click: Optional[Callable[[], None]] = None,
                 modes: Sequence[Tuple[str, Callable[[], None]]] = (),
                 current: Callable[[], int] = lambda: -1,
                 extras: Callable[[], list] = lambda: []):
        """``modes``: ``(label, callback)`` pairs for the right-click menu;
        ``current``: index of the one to tick."""
        wl = HAS_LAYER_SHELL and SESSION_TYPE == "wayland"
        super().__init__(type=Gtk.WindowType.TOPLEVEL if wl else Gtk.WindowType.POPUP)
        self._wl = wl
        self._on_click = on_click
        self._modes = list(modes)
        self._current = current
        self._extras = extras    # entries above the modes, asked at every popup (they change)
        self._note = None        # the message window ``say`` opened
        self._state = "idle"
        self._drop = load_size()                     # the drop's diameter, px
        self._w = window_size(self._drop)            # the window
        self._layer_over = False
        self._trace = []         # (t, x, y) of the pointer while dragging, for the throw
        self._reveal_id = 0      # hover-to-reveal timer
        self._breath = 0.0
        self._applied = None
        self._hit = None         # what the current input region was built from
        self._press = None       # (x, y, pos) while the left button is down
        self._drag = Drag()
        self._hover = False
        self._level = 0.0        # raw level, written from any thread
        self._loud = False
        self._phase = [0.0, 0.0]
        self._last = 0.0         # monotonic µs of the previous tick
        self._vel = (0.0, 0.0)   # pointer velocity while dragging, px/s
        self._last_move = 0.0
        self._timer = self._timer_ms = 0
        self._fading = 0.0       # monotonic s until which a style's state crossfade runs

        r, g, b = STATES["idle"]
        self._sp = dict(
            r=Spring(r), g=Spring(g), b=Spring(b), alpha=Spring(1.0),
            calm=Spring(1.0),                           # 1 = waves, 0 = flat water
            level=Spring(0.0, response=0.12),
            scale=Spring(1.0, response=0.25, damping=0.8),
            bump=Spring(0.0, response=0.25, damping=0.7),   # the wake-word start
            stretch=Spring(0.0, response=0.4),
            glow=Spring(0.0),
            think=Spring(0.0),
            gx=Spring(0.0, response=0.22), gy=Spring(0.0, response=0.22),   # the gaze
            appear=Spring(0.0, response=0.35, damping=0.8),
            dock=Spring(0.0, response=0.4),             # 1 = stowed behind the edge (``_restore``)
            size=Spring(float(self._drop), response=0.25),
        )
        self._angle = 0.0

        self.set_app_paintable(True)
        self.set_decorated(False)
        self.set_accept_focus(False)
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)
        self.set_default_size(self._w, self._w)
        if wl:
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.TOP)
            GtkLayerShell.set_namespace(self, "loquivox-companion")
            GtkLayerShell.set_exclusive_zone(self, -1)
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.RIGHT, True)
        else:
            self.set_keep_above(True)

        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self._w, self._w)
        self.area.connect("draw", self._on_draw)
        self.add(self.area)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                        | Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.SCROLL_MASK
                        | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("scroll-event", self._on_scroll)
        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("enter-notify-event", lambda *_: self._set_hover(True))
        self.connect("leave-notify-event", lambda *_: self._set_hover(False))
        self.connect("map", self._on_map)
        self.connect("unmap", lambda *_: self._stop_timer())
        self.connect("destroy", lambda *_: (self._stop_timer(), self._leave_screen()))
        global _on_screen
        _on_screen = self
        self._drag.size = self._w
        self._restore()
        self._sync_layer()
        self._apply_position()
        self._recolor()
        self.show_all()

    def _restore(self) -> None:
        """Where it was left: the position, and the edge it was stowed against."""
        edge = load_dock()
        self._docked, self._edge = edge is not None, edge or "right"
        self._over = self._docked and over_bars(self._edge)     # above the bars (``_sync_layer``)
        self._pos = load_position()
        if self._docked:
            screen = self._screen_size()
            self._pos = at_edge(self._edge, clamp(self._pos, screen, self._w), self._w, screen)
            self._sp["dock"].value = self._sp["dock"].target = 1.0

    def _sync_layer(self) -> None:
        """Overlay layer from a stowing at the top or bottom until it is dragged away."""
        if self._wl and self._over != self._layer_over:
            self._layer_over = self._over
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY if self._over
                                    else GtkLayerShell.Layer.TOP)

    def _leave_screen(self) -> None:
        global _on_screen
        if _on_screen is self:
            _on_screen = None

    # ------------------------------------------------------------- the cursor
    def centre(self, near: Optional[Tuple[float, float]] = None) -> Tuple[float, float]:
        """The centre of what is seen of the bubble, global logical coordinates."""
        display, window = Gdk.Display.get_default(), self.get_window()
        monitor = (display.get_monitor_at_window(window) if window else None) or display.get_monitor(0)
        g = monitor.get_geometry()
        screen = (g.width, g.height)
        x = g.x + g.width - CompanionBubble._margin_right(self, screen[0]) - self._w / 2
        y = g.y + CompanionBubble._margin_top(self, screen[1]) + self._w / 2
        if near is not None:
            g = (display.get_monitor_at_point(int(near[0]), int(near[1])) or monitor).get_geometry()
        # stowed, the window's centre is off screen: the tab is what shows
        return (max(g.x + 2, min(x, g.x + g.width - 3)), max(g.y + 2, min(y, g.y + g.height - 3)))

    def look_toward(self, point: Optional[Tuple[float, float]]) -> None:
        """Turn toward ``point`` (global), None: back to rest. A muted bubble sleeps."""
        gaze = (0.0, 0.0)
        if point is not None and self._state != "silent" and self.get_mapped():
            gaze = gaze_toward(self.centre(), point, self._drop / 2)
        sp = self._sp
        if (sp["gx"].target, sp["gy"].target) != gaze:
            sp["gx"].target, sp["gy"].target = gaze
            if not self._timer or self._timer_ms > 16:
                self._kick()

    # ----------------------------------------------------------------- state
    @run_on_main_thread
    def set_state(self, state: str) -> None:
        """Thread-safe. Unknown names are ignored."""
        if state in STATES and state != self._state:
            self._state = state
            self._fading = time.monotonic() + _theme().fade
            self._recolor()
            self._kick()

    def restyle(self) -> None:
        """Another theme was picked: let its crossfade run, then settle on its cadence."""
        self._fading = time.monotonic() + _theme().fade
        self._kick()

    def set_level(self, x: float) -> None:
        """Thread-safe, cheap: the audio level 0..1 (user's mic, or the companion's voice)."""
        self._level = max(0.0, min(1.0, float(x)))
        loud = self._level > LOUD
        if loud != self._loud:
            self._loud = loud
            if not self._deaf():
                GLib.idle_add(self._kick)

    def _deaf(self) -> bool:
        """A style with its own standby cadence does not show the room's noise there."""
        return self._state == "idle" and "idle" in _theme().rates

    @run_on_main_thread
    def pulse(self) -> None:
        """Wake word heard: a small jolt of scale, 1 → 1.08 → 1."""
        self._sp["bump"].target = 0.08
        self._kick()
        GLib.timeout_add(110, self._unbump)

    def _unbump(self) -> bool:
        self._sp["bump"].target = 0.0
        self._kick()
        return False

    def _recolor(self) -> None:
        sp, st = self._sp, self._state
        sp["r"].target, sp["g"].target, sp["b"].target = STATES[st]
        sp["alpha"].target = SILENT_ALPHA if st == "silent" else 1.0
        sp["calm"].target = 0.0 if st == "silent" else 1.0
        sp["glow"].target = 1.0 if st == "speaking" else 0.0
        sp["think"].target = 1.0 if st == "thinking" else 0.0
        if st == "silent":
            sp["gx"].target = sp["gy"].target = 0.0

    def _anim(self) -> bool:
        s = Gtk.Settings.get_default()
        return bool(s.get_property("gtk-enable-animations")) if s else True

    # ----------------------------------------------------------------- timer
    def _moving(self) -> bool:
        return time.monotonic() < self._fading or not all(s.rest for s in self._sp.values())

    def _kick(self) -> bool:
        """Re-evaluate the render timer (and paint once: the last frame of a stopped animation)."""
        if not self._anim():
            for s in self._sp.values():
                s.jump()
            self._sp["calm"].value = 0.0
        self._sync_layer()
        self._sync_geometry()
        want = self._interval()
        if want != self._timer_ms:
            self._stop_timer()
            if want:
                self._last = GLib.get_monotonic_time()
                self._timer, self._timer_ms = GLib.timeout_add(want, self._tick), want
        self.area.queue_draw()
        return False

    def _interval(self) -> int:
        return tick_interval(self._state, moving=self._moving(), loud=self._loud, anim=self._anim(),
                             visible=self.get_mapped(), docked=self._docked, rates=_theme().rates)

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = self._timer_ms = 0

    def _on_map(self, *_) -> None:
        """The drop falls in: scale 0.6 → 1 and opacity 0 → 1."""
        a = self._sp["appear"]
        a.value, a.velocity, a.target = 0.0, 0.0, 1.0
        if not self._anim() or self._docked:     # a stowed tab does not fall in
            a.jump()
        self._kick()

    def _tick(self) -> bool:
        now = GLib.get_monotonic_time()
        dt = min(0.05, (now - self._last) / 1e6)
        self._last = now
        sp = self._sp
        sp["level"].target = 0.0 if self._deaf() else self._level
        # the stretch eases back once the pointer stops
        if self._drag.dragging and now / 1e6 - self._last_move > 0.08:
            sp["stretch"].target = 0.0
        for s in sp.values():
            s.step(dt)
        self._breath = (self._breath + dt * 2.6) % (2 * math.pi)
        self._sync_geometry()
        speed = 1 + 2 * sp["level"].value
        d = wave_dir(self._state)
        self._phase[0] -= d * dt * 5.0 * speed
        self._phase[1] -= d * dt * 3.1 * speed
        self._phase = [p % (2 * math.pi) for p in self._phase]
        want = self._interval()
        self.area.queue_draw()
        if want != self._timer_ms:
            self._timer = 0          # returning False below removes this source
            self._kick()
            return False
        return True

    # -------------------------------------------------------------- position
    def _screen_size(self) -> Tuple[int, int]:
        display = Gdk.Display.get_default()
        g = (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()
        return g.width, g.height

    def _fit_window(self) -> None:
        """The window holds the drop as it is now or will be: it grows at once and
        shrinks only as the drop does, so a resize never clips the water."""
        sp = self._sp["size"]
        w = window_size(math.ceil(max(sp.value, sp.target)))
        if w != self._w:
            self._w = self._drag.size = w
            self.area.set_size_request(w, w)
            self.resize(w, w)

    def _sync_geometry(self) -> None:
        """Re-apply the margins and the input region when the window size or the stowing
        spring moved."""
        self._fit_window()
        self._sync_input()
        if CompanionBubble._geometry(self) != self._applied:
            self._apply_position()

    def _sync_input(self) -> None:
        """The input region follows the drop's size and the stowing (see ``input_region``)."""
        d, drop = self._sp["dock"].value, self._sp["size"].value
        theme = _theme()
        own, shown, hit = theme.tab_len, shown_px(theme.reach, self._w), shown_px(theme.hit, self._w)
        tab_len = own(drop / DROP) if own else None
        key = (self._w, round(drop), d < 0.8, d > 0.7, self._edge, own, shown, hit)
        if key != self._hit:
            self._hit = key
            self.input_shape_combine_region(input_region(self._w, drop, d, self._edge, tab_len, shown, hit))

    def _geometry(self) -> tuple:
        """What the applied margins depend on."""
        return (self._w, round(self._sp["dock"].value, 3), self._pos, shown_px(_theme().reach, self._w))

    def _margin(self, axis: int, extent: int) -> int:
        """Where the window really is on that axis (0: margin-right, 1: margin-top):
        ``_pos`` blended toward the stowed margin by the spring."""
        d = self._sp["dock"].value
        if d <= 0.0005 or _vertical(self._edge) != bool(axis):
            return self._pos[axis]
        goal = docked_margin(self._edge, self._w, extent, shown_px(_theme().reach, self._w))
        return round(self._pos[axis] + (goal - self._pos[axis]) * d)

    def _margin_right(self, screen_w: int) -> int:
        return CompanionBubble._margin(self, 0, screen_w)

    def _margin_top(self, screen_h: int) -> int:
        return CompanionBubble._margin(self, 1, screen_h)

    def _apply_position(self) -> None:
        self._pos = clamp(self._pos, self._screen_size(), self._w)
        self._applied = CompanionBubble._geometry(self)
        screen = self._screen_size()
        mr = CompanionBubble._margin_right(self, screen[0])
        mt = CompanionBubble._margin_top(self, screen[1])
        if self._wl:
            # niri keeps a right-anchored surface on screen however large the margin:
            # past the left edge, hang it from the left with a negative margin instead.
            ml = screen[0] - self._w - mr
            edges = (GtkLayerShell.Edge.RIGHT, GtkLayerShell.Edge.LEFT)
            side, other = edges[::-1] if ml < 0 else edges
            GtkLayerShell.set_margin(self, side, ml if ml < 0 else mr)     # before the anchor: no jump
            GtkLayerShell.set_anchor(self, side, True)
            GtkLayerShell.set_anchor(self, other, False)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, mt)
        else:
            display = Gdk.Display.get_default()
            g = (display.get_primary_monitor() or display.get_monitor(0)).get_geometry()
            self.move(g.x + g.width - self._w - mr, g.y + mt)

    # ----------------------------------------------------------------- mouse
    def _rest_scale(self) -> None:
        """Press 0.95, hover 1.04, else 1; every change restarts from the shown value."""
        sc = self._sp["scale"]
        sc.target = 0.95 if self._press is not None else HOVER_SCALE if self._hover else 1.0
        sc.response, sc.damping = (0.4, 1.0) if self._press is None else (0.25, 0.8)
        self._kick()

    def _set_hover(self, on: bool) -> bool:
        self._hover = on
        if self._reveal_id:
            GLib.source_remove(self._reveal_id)
            self._reveal_id = 0
        if on and self._docked and self._press is None:
            self._reveal_id = GLib.timeout_add(HOVER_REVEAL_MS, self._hover_reveal)
        self._rest_scale()
        return False

    def _hover_reveal(self) -> bool:
        self._reveal_id = 0
        if self._hover and self._docked and self._press is None:
            self.undock()
        return False

    # ------------------------------------------------------------- stow / size
    def dock(self, edge: str, v: float = 0.0) -> None:
        """Stow against ``edge``: the blob motion. ``v`` (px/s along the edge's axis, + =
        rightwards or downwards) is handed to the spring, and only a throw gets a little
        bounce; a plain release settles."""
        sp = self._sp["dock"]
        self._docked, self._edge = True, edge
        self._over = over_bars(edge)
        screen, axis = self._screen_size(), int(_vertical(edge))
        toward = v * (1 if edge in ("right", "bottom") else -1)
        away = abs(docked_margin(edge, self._w, screen[axis]) - self._pos[axis]) or 1
        sp.velocity = max(0.0, toward) / away if sp.rest else sp.velocity
        sp.target = 1.0
        sp.response, sp.damping = 0.4, 0.8 if toward > 200 else 1.0
        save_position(at_edge(edge, self._pos, self._w, screen))
        save_dock(edge)
        self._kick()

    def undock(self) -> None:
        """Out again by the reverse motion, from wherever the stowing has got to."""
        if not self._docked:
            return
        self._docked = False
        sp = self._sp["dock"]
        if sp.value >= 0.99:      # fully stowed: come out where the edge puts it; halfway, from where we are
            self._pos = at_edge(self._edge, self._pos, self._w, self._screen_size())
        sp.target, sp.response, sp.damping = 0.0, 0.4, 0.85
        save_dock(None)
        self._kick()

    @run_on_main_thread
    def set_size(self, drop: int, save: bool = True) -> None:
        """Thread-safe. The drop's diameter in px, bounded; the window and the waves follow."""
        drop = clamp_drop(drop)
        if drop == self._drop:
            return
        self._drop = drop
        sp = self._sp["size"]
        sp.target, sp.response, sp.damping = float(drop), 0.25, 1.0
        if save:
            save_size(drop)
        self._kick()

    def _on_scroll(self, _w, ev) -> bool:
        if self._docked:
            return False
        if ev.direction == Gdk.ScrollDirection.UP:
            step = 1
        elif ev.direction == Gdk.ScrollDirection.DOWN:
            step = -1
        elif ev.direction == Gdk.ScrollDirection.SMOOTH and ev.delta_y:
            step = -1 if ev.delta_y > 0 else 1
        else:
            return False
        drop = clamp_drop(self._drop + step * DROP_STEP)
        self.set_size(drop)
        from loquivox.ui.settings_dialog import SettingsDialog
        SettingsDialog.follow_size(drop)        # an open Settings shows it too
        return True

    def _on_press(self, _w, ev) -> bool:
        if ev.button == 1:
            # X11: root coordinates, which do not move with the window.
            x, y = (ev.x, ev.y) if self._wl else (ev.x_root, ev.y_root)
            if self._docked:      # after a throw _pos is the release point: drag from the edge instead
                self._pos = at_edge(self._edge, self._pos, self._w, self._screen_size())
            self._drag.start(x, y, self._pos, None if self._wl else "click")
            self._trace = []
            self._press = True
            self._rest_scale()
        elif ev.button == 3:
            self._popup_menu(ev)
        return True

    def _on_motion(self, _w, ev) -> bool:
        if self._press is None:
            return False
        x, y = (ev.x, ev.y) if self._wl else (ev.x_root, ev.y_root)
        step = self._drag.motion(x, y, self._screen_size())
        if step is None:
            return True
        if self._docked:          # pulling the tab detaches it, the drop follows from there
            self.undock()
        self._over = False        # dragged away: back among the ordinary windows
        self._pos, (dx, dy) = step
        self._apply_position()
        sw = self._screen_size()[0]
        self._trace = (self._trace + [(GLib.get_monotonic_time() / 1e6,
                                       sw - self._w - self._pos[0], self._pos[1])])[-8:]
        self._stretch_toward(dx, dy)
        return True

    def _stretch_toward(self, dx: float, dy: float) -> None:
        """Lean into the motion: up to 8 % along the direction of travel."""
        now = GLib.get_monotonic_time() / 1e6
        dt = max(now - self._last_move, 1e-3) if self._last_move else 0.016
        self._last_move = now
        speed = math.hypot(dx, dy) / dt
        if speed > 1:
            self._angle = math.atan2(dy, dx)
        sp = self._sp["stretch"]
        sp.response, sp.damping = 0.12, 1.0
        sp.target = min(0.08, speed / 12000)
        self._kick()

    def _on_release(self, _w, ev) -> bool:
        if ev.button != 1 or self._press is None:
            return False
        self._press = None
        sp = self._sp["stretch"]
        sp.target, sp.response, sp.damping = 0.0, 0.4, 1.0
        self._rest_scale()
        if self._drag.dragging:
            pos = clamp(self._pos, self._screen_size(), self._w)
            v = velocity(self._trace)
            edge = release_edge(pos, v, self._drop, self._screen_size())
            if edge:
                self.dock(edge, v[_vertical(edge)])
            else:
                save_position(pos)
        elif self._docked:        # a click on the tab brings the drop out, nothing else
            self.undock()
        elif self._on_click:
            self._on_click()
        return True

    def _build_menu(self) -> Gtk.Menu:
        menu, now = Gtk.Menu(), self._current()
        extras = self._extras()   # once: it asks who holds the microphone
        for kind, label, *rest in extras:
            item = Gtk.MenuItem(label=label)
            if kind == "note":
                item.set_sensitive(False)
            elif kind == "item":
                item.connect("activate", lambda _i, cb=rest[0]: cb())
            else:
                sub = Gtk.Menu()
                hint = Gtk.MenuItem(label=rest[1])
                hint.set_sensitive(False)
                sub.append(hint)
                for text, active, cb in rest[0]:
                    c = Gtk.CheckMenuItem(label=text, active=active)
                    c.set_draw_as_radio(True)
                    c.connect("activate", lambda w, cb=cb: w.get_active() and cb())
                    sub.append(c)
                item.set_submenu(sub)
            menu.append(item)
        if extras:
            menu.append(Gtk.SeparatorMenuItem())
        for i, (label, cb) in enumerate(self._modes):
            item = Gtk.CheckMenuItem(label=label, active=i == now)
            item.set_draw_as_radio(True)
            item.connect("activate", lambda _i, cb=cb: cb())
            menu.append(item)
        return menu

    @run_on_main_thread
    def say(self, text: str) -> None:
        """A short message beside the bubble, gone by itself (a refusal, say)."""
        if self._note is not None:
            self._note.destroy()
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL if self._wl else Gtk.WindowType.POPUP)
        win.set_accept_focus(False)
        win.add(note_widget(text))
        screen = self._screen_size()
        mr = max(0, min(CompanionBubble._margin_right(self, screen[0]), screen[0] - NOTE_WIDTH))
        mt = CompanionBubble._margin_top(self, screen[1])
        top = mt + self._w if mt + self._w + NOTE_ROOM < screen[1] else max(0, mt - NOTE_ROOM)
        if self._wl:
            GtkLayerShell.init_for_window(win)
            GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_namespace(win, "loquivox-companion-note")
            GtkLayerShell.set_keyboard_mode(win, GtkLayerShell.KeyboardMode.NONE)
            for edge, margin in ((GtkLayerShell.Edge.RIGHT, mr), (GtkLayerShell.Edge.TOP, top)):
                GtkLayerShell.set_anchor(win, edge, True)
                GtkLayerShell.set_margin(win, edge, margin)
        else:
            win.set_keep_above(True)
            win.move(max(0, screen[0] - NOTE_WIDTH - mr), top)
        win.show_all()
        self._note = win

        def gone():
            if self._note is win:
                self._note = None
                win.destroy()
            return False
        GLib.timeout_add_seconds(NOTE_SEC, gone)

    def _popup_menu(self, ev) -> None:
        menu = self._build_menu()
        menu.show_all()
        menu.popup_at_pointer(ev)

    # ----------------------------------------------------------------- paint
    def look(self) -> Look:
        sp, anim = self._sp, self._anim()
        a = sp["appear"].value
        return Look(
            rgb=tuple(max(0.0, min(1.0, sp[k].value)) for k in "rgb"),
            alpha=max(0.0, min(1.0, sp["alpha"].value)),
            level=max(0.0, min(1.0, sp["level"].value)),
            amp=max(0.0, sp["calm"].value) if anim else 0.0,
            phase=tuple(self._phase),
            scale=(0.6 + 0.4 * a) * sp["scale"].value * (1 + sp["bump"].value),
            opacity=max(0.0, min(1.0, a)),
            stretch=sp["stretch"].value, angle=self._angle,
            speaking=max(0.0, min(1.0, sp["glow"].value)),
            thinking=max(0.0, min(1.0, sp["think"].value)), state=self._state,
            gaze=(sp["gx"].value, sp["gy"].value) if anim else (0.0, 0.0))

    def _on_draw(self, _w, cr: cairo.Context) -> bool:
        from loquivox.ui.companion_bubble_styles import current_tab, draw_current
        snap = not self._anim()
        sp, vertical = self._sp, _vertical(self._edge)
        e = 1 if self._edge in ("right", "bottom") else -1
        live = self._state in ("cloud", "listening", "thinking", "speaking")
        pulse = min(1.0, (0.5 + 0.5 * math.sin(self._breath)) * 0.6 * live
                    + sp["level"].value + 12 * max(0.0, sp["bump"].value))
        screen = self._screen_size()
        if vertical:        # where the screen edge falls in the window, along that axis
            mt = self._margin_top(screen[1])
            edge_x = screen[1] - mt if e > 0 else -mt
        else:
            mr = self._margin_right(screen[0])
            edge_x = self._w + mr if e > 0 else self._w + mr - screen[0]
        paint_window(cr, self.look(), w=self._w, unit=max(0.1, sp["size"].value / DROP),
                     dock=sp["dock"].value, edge=e, vertical=vertical, edge_x=edge_x, pulse=pulse,
                     draw=lambda c, look: draw_current(c, look, snap),   # the shipped drop unless
                     tab=current_tab(snap), shown=shown_px(_theme().reach, self._w))  # another is chosen
        if STATE.meeting == "recording" or (STATE.active_listening and self._state != "silent"):
            paint_listening(cr, self._w, sp["dock"].value, e, vertical, edge_x,
                            shown_px(_theme().reach, self._w))
        return True


if __name__ == "__main__":
    import argparse
    import itertools
    import random
    import sys
    ap = argparse.ArgumentParser(description="Companion bubble demo (the only life it has outside the app)")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--style", help="goutte (default), orbe, plasma, radar, reacteur, regard, signal")
    ap.add_argument("--state", help="pin one state instead of cycling (e.g. idle, to measure CPU)")
    ap.add_argument("--gallery", action="store_true", help="all the styles side by side")
    ap.add_argument("--frames", metavar="DIR", help="render PNG frames of every style and exit")
    args = ap.parse_args()
    # `-m` runs this file as __main__: share it, or the styles would import a second copy.
    sys.modules.setdefault("loquivox.ui.companion_bubble", sys.modules["__main__"])
    from loquivox.ui import companion_bubble_styles as styles
    if args.frames:
        styles.render_frames(args.frames)
        sys.exit()
    if args.gallery:
        styles.gallery()
        sys.exit()
    if args.style:
        styles.set_style(args.style)
    bubble = CompanionBubble(on_click=lambda: print("click"),
                             modes=[(m, lambda m=m: print("mode", m)) for m in ("Veille", "Toujours à l'écoute", "Muet")])
    states = itertools.cycle((args.state,) if args.state else ("idle", "cloud", "listening", "thinking", "speaking", "silent"))
    clock = [0.0]

    def _next():
        s = next(states)
        print("state:", s)
        bubble.set_state(s)
        bubble.pulse() if s == "cloud" else None
        return True

    def _audio():
        clock[0] += 0.05
        s = bubble._state
        talking = s in ("listening", "speaking")
        bubble.set_level(abs(math.sin(clock[0] * 3)) * random.uniform(0.4, 1.0) if talking else 0.0)
        return True

    GLib.timeout_add(3000, _next)
    GLib.timeout_add(50, _audio)
    bubble.connect("destroy", Gtk.main_quit)
    Gtk.main()
