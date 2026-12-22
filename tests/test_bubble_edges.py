"""
Stowing the companion bubble against any of the four edges.

    python tests/test_bubble_edges.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cairo

from loquivox.ui import companion_bubble as cb
from loquivox.ui import companion_bubble_styles as st

EDGES = ("left", "right", "top", "bottom")
SCREEN = (1920, 1080)
SIZES = range(cb.DROP_MIN, cb.DROP_MAX + 1)


def against(edge, w, free=(600, 400)):
    """(margin-right, top) of a window dragged flat against ``edge``."""
    far = {"right": (0, free[1]), "left": (9999, free[1]), "top": (free[0], 0), "bottom": (free[0], 9999)}
    return cb.clamp(far[edge], SCREEN, w)


# ---- a release against each of the four edges stows, at every size --------------
for drop in SIZES:
    w = cb.window_size(drop)
    for edge in EDGES:
        got = cb.release_edge(against(edge, w), (0, 0), drop, SCREEN)
        assert got == edge, (drop, edge, got)
    assert cb.release_edge((600, 400), (0, 0), drop, SCREEN) is None, drop
    for edge in EDGES:      # well clear of the edge: stays out
        x, y = against(edge, w)
        away = {"right": (x + 40, y), "left": (x - 40, y), "top": (x, y + 40), "bottom": (x, y - 40)}[edge]
        assert cb.release_edge(away, (0, 0), drop, SCREEN) is None, (drop, edge)
print("✓ four edges, every size")

# a throw is projected on both axes (+x rightwards, +y downwards)
for edge, v, pos in (("right", (1700, 0), (150, 400)), ("left", (-1700, 0), (1920 - 88 - 150, 400)),
                     ("top", (0, -1700), (600, 150)), ("bottom", (0, 1700), (600, 1080 - 88 - 150))):
    assert cb.release_edge(pos, v, 56, SCREEN) == edge, edge
    assert cb.release_edge(pos, (-v[0], -v[1]), 56, SCREEN) is None, edge
# in a corner one edge wins: the side one on a plain release, the thrown one otherwise
assert cb.release_edge((0, 0), (0, 0), 56, SCREEN) == "right"
assert cb.release_edge((0, 0), (0, -900), 56, SCREEN) == "top"
print("✓ throws and corners")

# ---- stowed at the top or bottom: a visible, clickable, horizontal tab ---------
for edge, extent in (("top", 1080), ("bottom", 1080), ("left", 1920), ("right", 1920)):
    margin = cb.docked_margin(edge, 88, extent, 14)
    on_screen = 88 + margin if edge in ("top", "right") else extent - margin
    assert on_screen == 14, (edge, on_screen)


def stowed(name, edge, drop, state, level=0.0):
    sim, rig = st.Sim(), st.Rig()
    w, theme = cb.window_size(drop), st.theme(name)
    shown = cb.shown_px(theme.reach, w)
    e = 1 if edge in ("right", "bottom") else -1
    for i in range(20):
        look = sim.step(1 / 20, state, level)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, w)
        cb.paint_window(cairo.Context(surf), look, w=w, unit=drop / cb.DROP, dock=1.0, edge=e,
                        vertical=edge in ("top", "bottom"), edge_x=shown if e > 0 else w - shown,
                        tab=st.tab_hook(name, rig, i / 20), shown=shown)
    return surf


def alpha(surf, x, y):
    return surf.get_data()[y * surf.get_stride() + x * 4 + 3]


assert len(st.CHOICES) == 7, st.CHOICES
for name in st.CHOICES:
    theme = st.theme(name)
    for drop in range(cb.DROP_MIN, cb.DROP_MAX + 1, cb.DROP_STEP):
        w = cb.window_size(drop)
        shown, hit = cb.shown_px(theme.reach, w), cb.shown_px(theme.hit, w)
        tab_len = theme.tab_len(drop / cb.DROP) if theme.tab_len else None
        for edge in ("top", "bottom"):
            region = cb.input_region(w, drop, 1.0, edge, tab_len, shown, hit)
            rows = range(w - shown, w) if edge == "top" else range(0, shown)     # on screen
            surf = stowed(name, edge, drop, "listening", 0.8)
            solid = [(x, y) for y in rows for x in range(w) if alpha(surf, x, y) > 100]
            assert solid, (name, drop, edge, "no visible tab")
            assert any(region.contains_point(x, y) for x, y in solid), (name, drop, edge, "not clickable")
            wide = max(x for x, _ in solid) - min(x for x, _ in solid)
            tall = max(y for _, y in solid) - min(y for _, y in solid)
            assert wide > tall, (name, drop, edge, "not horizontal", wide, tall)
            box = region.get_extents()
            assert box.width > box.height and box.y >= rows[0] and box.y + box.height <= rows[-1] + 1, \
                (name, drop, edge, box.x, box.y, box.width, box.height)
            assert not region.contains_point(w // 2, w // 2), (name, drop, edge, "offscreen part")
    # the tab takes the state's colour: blue-ish on standby, red/coral in a session
    for edge in ("top", "bottom"):
        a, b = stowed(name, edge, 56, "idle"), stowed(name, edge, 56, "listening", 0.8)
        assert bytes(a.get_data()) != bytes(b.get_data()), (name, edge)
print("✓ top and bottom tabs, all 7 styles, every size")

# ---- the stowed tab keeps its proportions at every size, on every edge -----------
def visible(name, edge, drop):
    """(px into the screen, px along the edge) of the stowed tab's solid part."""
    w, shown = cb.window_size(drop), cb.shown_px(st.theme(name).reach, cb.window_size(drop))
    surf = stowed(name, edge, drop, "listening", 0.8)
    far = edge in ("right", "bottom")                      # on screen: the window's first ``shown`` px
    band = range(0, shown) if far else range(w - shown, w)
    pts = [(a, b) for a in band for b in range(w)
           if alpha(surf, *((b, a) if edge in ("top", "bottom") else (a, b))) > 100]
    edge_px = shown if far else w - shown
    deep = max(abs(edge_px - a - (0.5 if far else -0.5)) for a, _ in pts) + 0.5
    return deep, max(b for _, b in pts) - min(b for _, b in pts) + 1


for name in st.CHOICES:
    for edge in EDGES:
        deep0, long0 = visible(name, edge, cb.DROP)
        for drop in (cb.DROP_MIN, 44, 76, cb.DROP_MAX):
            k = drop / cb.DROP
            deep, long = visible(name, edge, drop)
            assert abs(deep - deep0 * k) <= 1.6, (name, edge, drop, "thickness", deep, deep0 * k)
            assert abs(long - long0 * k) <= 2.5, (name, edge, drop, "length", long, long0 * k)
print("✓ the tab follows the size, all styles, four edges")

# ---- stowing then coming out leaves the size alone ------------------------------
for drop in (cb.DROP_MIN, cb.DROP, cb.DROP_MAX):
    w = cb.window_size(drop)
    for edge in EDGES:
        size = cb.Spring(float(drop))
        b = NS(_sp={"dock": cb.Spring(0.0, 0.4), "size": size}, _drop=drop, _w=w, _docked=False,
               _edge="right", _pos=against(edge, w), _kick=lambda: None, _screen_size=lambda: SCREEN,
               area=None, resize=None)                     # a resize would raise
        with tempfile.TemporaryDirectory() as d:
            object.__setattr__(cb.CFG, "SETTINGS_FILE", Path(d) / "settings.json")
            for move in (lambda: cb.CompanionBubble.dock(b, edge), lambda: cb.CompanionBubble.undock(b)):
                move()
                for _ in range(120):
                    b._sp["dock"].step(1 / 60)
                    cb.CompanionBubble._fit_window(b)
        assert (b._drop, b._w, size.value, size.target) == (drop, w, drop, drop), (drop, edge)
print("✓ stow and unstow keep the size")

# ---- stow, restart, come out at the same place ---------------------------------
with tempfile.TemporaryDirectory() as d:
    object.__setattr__(cb.CFG, "SETTINGS_FILE", Path(d) / "settings.json")
    for edge in EDGES:
        w = cb.SIZE

        def bubble():
            b = NS(_sp={"dock": cb.Spring(0.0, 0.4)}, _w=w, _drag=cb.Drag(), _kick=lambda: None,
                   _screen_size=lambda: SCREEN)
            cb.CompanionBubble._restore(b)
            return b

        cb.save_position(against(edge, w, free=(500, 300)))
        cb.save_dock(None)
        live = bubble()
        assert not live._docked
        released = live._pos = against(edge, w, free=(500, 300))
        cb.CompanionBubble.dock(live, edge)
        assert cb.load_dock() == edge
        again = bubble()                                       # restart
        assert again._docked and again._edge == edge and again._sp["dock"].value == 1.0, edge
        assert again._pos == released, (edge, again._pos, released)
        mr = cb.CompanionBubble._margin_right(again, SCREEN[0])
        mt = cb.CompanionBubble._margin_top(again, SCREEN[1])
        shown = cb.shown_px(st.current_theme().reach, w)
        along = {"left": (cb.docked_margin("left", w, SCREEN[0], shown), released[1]),
                 "right": (cb.docked_margin("right", w, SCREEN[0], shown), released[1]),
                 "top": (released[0], cb.docked_margin("top", w, SCREEN[1], shown)),
                 "bottom": (released[0], cb.docked_margin("bottom", w, SCREEN[1], shown))}[edge]
        assert (mr, mt) == along, (edge, (mr, mt), along)
        again._sp["dock"].value = 1.0
        cb.CompanionBubble.undock(again)
        assert again._pos == released and cb.load_dock() is None, (edge, again._pos)
        assert cb.load_position() == released, edge
print("✓ restart keeps the stowed edge and place")

# ---- what the compositor is asked: never a window left of the screen via RIGHT ---
# niri keeps a right-anchored surface on screen however large margin-right is, so a
# window that sticks out on the left must hang from the LEFT with a negative margin.
class Shell:
    Edge = NS(LEFT="left", RIGHT="right", TOP="top", BOTTOM="bottom")

    def __init__(self):
        self.anchor, self.margin = {"right": True, "top": True}, {}

    def set_anchor(self, _w, edge, on):
        self.anchor[edge] = on

    def set_margin(self, _w, edge, px):
        self.margin[edge] = px


real, cb.GtkLayerShell = getattr(cb, "GtkLayerShell", None), Shell()
w, (sw, sh) = cb.SIZE, SCREEN
shown = cb.shown_px(st.current_theme().reach, w)
live = NS(_wl=True, _w=w, _sp={"dock": cb.Spring(1.0)}, _screen_size=lambda: SCREEN)


def applied(edge, dock, pos):
    live._edge, live._pos, live._sp["dock"].value = edge, pos, dock
    cb.CompanionBubble._apply_position(live)
    on = {e for e, v in cb.GtkLayerShell.anchor.items() if v}
    assert len(on) == 2 and "top" in on, (edge, on)
    side = (on - {"top"}).pop()
    return side, cb.GtkLayerShell.margin[side], cb.GtkLayerShell.margin["top"]


assert applied("left", 1.0, (sw - w, 300)) == ("left", -(w - shown), 300)
assert applied("left", 0.0, (sw - w, 300)) == ("right", sw - w, 300), "out again: as before"
assert applied("left", 1.0, (sw - w, 300))[0] == "left"
assert applied("right", 1.0, (0, 300)) == ("right", -(w - shown), 300)
assert applied("top", 1.0, (500, 0)) == ("right", 500, -(w - shown))
assert applied("bottom", 1.0, (500, sh - w)) == ("right", 500, sh - shown)
cb.GtkLayerShell = real
print("✓ stowed on the left, the window hangs from the left")

# a bar (layer-shell, TOP layer) cannot hide a tab stowed at the top or bottom
for edge in EDGES:
    assert cb.over_bars(edge) == (edge in ("top", "bottom")), edge
print("✓ bubble edges OK")
