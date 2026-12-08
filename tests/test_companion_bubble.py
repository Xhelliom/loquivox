"""
Checks for the companion bubble: states, colours, and the remembered position.

    python tests/test_companion_bubble.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import json
import math as _m
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loquivox.ui import companion_bubble as cb

_tau = 2 * _m.pi

# Every state is there; the water says the cost: blue standby, red for any cloud
# session (cloud, listening, speaking), grey when silent.
assert set(cb.STATES) == {"idle", "listening", "thinking", "speaking", "cloud", "silent"}, cb.STATES
def _is_red(c): return c[0] > 0.8 and c[1] < 0.4 and c[2] < 0.4
for k in ("cloud", "listening", "thinking", "speaking"):
    assert _is_red(cb.STATES[k]), k
assert not _is_red(cb.STATES["idle"]) and not _is_red(cb.STATES["silent"])
assert cb.STATES["idle"][2] > cb.STATES["idle"][0], "standby reads blue"
assert cb.SILENT_ALPHA == 0.6 and cb.DROP == 56 and cb.SIZE >= 84

# Springs: critical damping never overshoots; an underdamped one does; both settle.
s1 = cb.Spring(0.0, response=0.3, damping=1.0); s1.target = 1.0
peak = 0.0
for _ in range(120):
    s1.step(1 / 60); peak = max(peak, s1.value)
assert peak <= 1.001 and s1.rest, (peak, s1.value)
s2 = cb.Spring(0.0, response=0.25, damping=0.7); s2.target = 1.0
peak = 0.0
for _ in range(120):
    s2.step(1 / 60); peak = max(peak, s2.value)
assert peak > 1.0 and s2.rest
assert cb.Spring(0.5).rest

# Who talks, without colour: user → rightwards, companion → leftwards.
assert cb.wave_dir("listening") == 1 and cb.wave_dir("speaking") == -1
assert cb.wave_dir("idle") == 1

# The level is clamped to 0..1 and the draw never fails.
import cairo
def render(**kw):
    look = cb.Look(**kw)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cb.SIZE, cb.SIZE)
    cb.paint(cairo.Context(surf), look)
    return surf
def alpha_at(surf, x, y):
    return surf.get_data()[y * surf.get_stride() + x * 4 + 3]
for st in cb.STATES:
    surf = render(rgb=cb.STATES[st], alpha=1.0, level=0.8, amp=1.0, speaking=st == "speaking")
c = cb.SIZE // 2
surf = render(rgb=cb.STATES["idle"], alpha=1.0, level=0.0, amp=1.0)
assert alpha_at(surf, c, c) > 100, "the drop is opaque enough to be seen"
assert alpha_at(surf, c, c + cb.DROP // 2 + 3) > 0, "the shadow/rim reaches past the glass"
assert alpha_at(surf, 0, 0) == 0, "the corners stay transparent"
# a silent drop and a loud one differ only in the water
assert render(rgb=(1, 0, 0), alpha=1, level=0.0, amp=0.0).get_data() != \
    render(rgb=(0, 0, 1), alpha=1, level=0.0, amp=0.0).get_data()

# The position survives a restart, and saving it keeps the other settings.
from loquivox.state import SettingsManager, AppState

with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "settings.json"
    object.__setattr__(cb.CFG, "SETTINGS_FILE", f)   # CFG is frozen
    assert cb.load_position() == cb.DEFAULT_POSITION
    f.write_text(json.dumps({"color_scheme": "x"}))
    cb.save_position((12, 345))
    assert cb.load_position() == (12, 345)
    assert json.loads(f.read_text())["color_scheme"] == "x"
    # SettingsManager.save (every settings toggle) must not wipe the position.
    SettingsManager.save(AppState())
    assert cb.load_position() == (12, 345), "SettingsManager.save erased the position"
    f.write_text("{not json")
    assert cb.load_position() == cb.DEFAULT_POSITION

# A drag cannot push the bubble off screen.
assert cb.clamp((-50, 9999), (1920, 1080)) == (0, 1080 - cb.SIZE)
# Clicks: a press/release without travel is a click, a drag is not.
from types import SimpleNamespace as NS

saved, clicks = [], []
cb.save_position = saved.append
bubble = NS(_on_click=lambda: clicks.append(1), _press=None, _docked=False, _w=cb.SIZE, _drop=cb.DROP, _trace=[],
            _edge="right", _sp={"stretch": cb.Spring()}, _drag=cb.Drag(), _wl=True, _pos=(24, 24),
            _screen_size=lambda: (1920, 1080), 
            _apply_position=lambda: None, _rest_scale=lambda: None, _stretch_toward=lambda dx, dy: None,
            _popup_menu=lambda ev: clicks.append("menu"))
bubble._on_press = lambda ev: cb.CompanionBubble._on_press(bubble, None, ev)
bubble._on_motion = lambda ev: cb.CompanionBubble._on_motion(bubble, None, ev)
bubble._on_release = lambda ev: cb.CompanionBubble._on_release(bubble, None, ev)
ev = lambda b, x=10, y=10: NS(button=b, x=x, y=y, x_root=x, y_root=y)

bubble._on_press(ev(1)); bubble._on_release(ev(1))
assert clicks == [1] and not saved, (clicks, saved)
bubble._on_press(ev(1)); bubble._on_motion(ev(1, 10 + cb.DRAG_THRESHOLD + 5)); bubble._on_release(ev(1))
assert clicks == [1] and saved == [bubble._pos], (clicks, saved)
bubble._on_press(ev(3))
assert clicks == [1, "menu"], clicks

# Stowed by a throw, _pos is still the release point: pulling the tab must drag from the edge.
bubble._docked, bubble._edge, bubble._pos = True, "right", (700, 300)
bubble.undock = lambda: setattr(bubble, "_docked", False); bubble.dock = lambda e, vx=0.0: None
bubble._on_press(ev(1)); bubble._on_motion(ev(1, 10 + cb.DRAG_THRESHOLD + 5))
assert bubble._pos[0] <= cb.rest_margin("right", cb.SIZE, 1920) + cb.DRAG_THRESHOLD + 5, bubble._pos
bubble._on_release(ev(1)); bubble._docked = False

# The render timer: ~60 fps only while something moves, 15 fps for the idle
# sway, none when silent and settled, hidden, or when GTK animations are off.
iv = cb.tick_interval
assert iv("listening", moving=False, loud=False, anim=True, visible=True) == 16
assert iv("speaking", moving=False, loud=False, anim=True, visible=True) == 16
assert iv("idle", moving=True, loud=False, anim=True, visible=True) == 16
assert iv("idle", moving=False, loud=True, anim=True, visible=True) == 16
assert iv("idle", moving=False, loud=False, anim=True, visible=True) == 66
assert iv("cloud", moving=False, loud=False, anim=True, visible=True) == 66
assert iv("silent", moving=False, loud=False, anim=True, visible=True) == 0
assert iv("silent", moving=True, loud=False, anim=True, visible=True) == 16
assert iv("idle", moving=True, loud=True, anim=True, visible=False) == 0
assert iv("speaking", moving=True, loud=True, anim=False, visible=True) == 0

# Drag: pos = pos at press + (pointer - press point), whatever the coordinates
# are relative to. Simulate a pointer moving right 3 px per event, 60 events
# (the first few events may be misread while the surface has barely moved;
# the formula is absolute, so the position converges once the mode is known).
SCREEN = (3840, 2160)
def run(mode_of_coords, forced=None):
    d = cb.Drag(); d.start(40, 40, (1000, 100), forced)
    moved, pos = 0, (1000, 100)
    for i in range(1, 61):
        t = 3 * i                               # real pointer travel, px
        x = 40 + t if mode_of_coords == "click" else 40 + t - moved
        step = d.motion(x, 40, SCREEN)
        if step is None:
            continue
        pos, _ = step
        moved = 1000 - pos[0]                    # surface displacement, screen axes
    assert pos[0] == 1000 - t, (mode_of_coords, pos)   # bubble under the pointer
    assert d.mode == (forced or mode_of_coords), d.mode
    return pos
assert run("click") == (820, 100)
assert run("surface") == (820, 100)
assert run("click", "click") == (820, 100)       # X11: root coordinates
d = cb.Drag(); d.start(40, 40, (100, 100))
assert d.motion(41, 41, SCREEN) is None and not d.dragging, "below threshold = a click"
d = cb.Drag(); d.start(40, 40, (10, 10), "click")
assert d.motion(500, 40, SCREEN)[0] == (0, 10), "clamped inside the screen"
print("drag ok")

# ---- stowing against an edge, and the size ---------------------------------------
# No periodic render at rest once stowed; only a session's tab breathes (~30 fps).
dk = dict(moving=False, loud=False, anim=True, visible=True, docked=True)
assert iv("idle", **dk) == 0 and iv("silent", **dk) == 0
assert iv("idle", **{**dk, "loud": True}) == 0, "the standby mic's noise must not wake a stowed tab"
assert iv("cloud", **dk) == 33 and iv("listening", **dk) == 33 and iv("speaking", **dk) == 33
assert iv("idle", **{**dk, "moving": True}) == 16, "the slide itself is smooth"
assert iv("cloud", **{**dk, "anim": False}) == 0, "GTK animations off: no timer"

# The size is bounded, and the window follows the drop (the shadow margin is proportional).
assert (cb.DROP_MIN, cb.DROP_MAX) == (32, 96) and cb.clamp_drop(5) == 32 and cb.clamp_drop(500) == 96
assert cb.window_size(cb.DROP) == cb.SIZE and cb.window_size(96) > cb.window_size(32)

# A release stows against the nearer edge, or not at all; a throw is projected.
W, SW = cb.window_size(56), 1920
assert cb.release_edge((0, 100), (0, 0), 56, (SW, 1080)) == "right"
assert cb.release_edge((SW - W, 100), (0, 0), 56, (SW, 1080)) == "left"
assert cb.release_edge((600, 100), (0, 0), 56, (SW, 1080)) is None, "the middle of the screen stays put"
assert cb.release_edge((150, 100), (0, 0), 56, (SW, 1080)) is None
assert cb.release_edge((150, 100), (1700, 0), 56, (SW, 1080)) == "right", "a flick toward the edge counts"
assert cb.release_edge((150, 100), (-1700, 0), 56, (SW, 1080)) is None, "...and one away from it does not"
assert cb.velocity([(0.0, 0, 0), (0.05, 100, 0)])[0] == 2000 and cb.velocity([]) == (0.0, 0.0)
# Stowed, exactly TAB_HIT px of the window stay on screen, on either edge.
assert SW - W - cb.docked_margin("right", W, SW) == SW - cb.TAB_HIT
assert SW - W - cb.docked_margin("left", W, SW) == -(W - cb.TAB_HIT)

# Painting: dock 0 is the plain drop, dock 1 leaves only the tab in the state's colour.
def frame(dock, edge=1, w=cb.SIZE, rgb=cb.STATES["cloud"], pulse=0.0, unit=1.0):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, w)
    edge_x = w + (0 if edge > 0 else -w) if dock < 1 else (cb.TAB_HIT if edge > 0 else w - cb.TAB_HIT)
    cb.paint_window(cairo.Context(surf), cb.Look(rgb=rgb, alpha=1.0), w=w, dock=dock,
                    edge=edge, edge_x=edge_x, pulse=pulse, unit=unit)
    return surf
def px(surf, x, y):
    i = y * surf.get_stride() + x * 4
    d = surf.get_data(); a = d[i + 3]
    k = 255 / a if a else 0
    return d[i + 2] * k, d[i + 1] * k, d[i] * k, a   # straight r, g, b (Cairo premultiplies), a
assert frame(0.0).get_data() == render(rgb=cb.STATES["cloud"], alpha=1.0).get_data(), "dock 0 = the plain drop"
for edge, x in ((1, cb.TAB_HIT - 2), (-1, cb.SIZE - cb.TAB_HIT + 2)):
    r, g, b, a = px(frame(1.0, edge), x, cb.SIZE // 2)
    assert a > 150 and r > 200 and b < 120, ("the tab is red in a cloud session", edge, (r, g, b, a))
    assert px(frame(1.0, edge), cb.SIZE // 2, cb.SIZE // 2)[3] == 0, "nothing of the drop is left"
assert px(frame(1.0, 1, rgb=cb.STATES["idle"]), cb.TAB_HIT - 2, cb.SIZE // 2)[2] > 200, "blue on standby"
assert any(px(frame(0.5), x, cb.SIZE // 2)[3] for x in range(cb.SIZE)), "mid-flight the blob is drawn"
big = frame(1.0, 1, w=cb.window_size(96))
assert px(big, cb.TAB_HIT - 2, cb.window_size(96) // 2)[3] > 150, "the tab scales to any window"

# The bubble's own geometry (no display needed: a stand-in with the real methods).
from loquivox.state import SettingsManager
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "settings.json"
    object.__setattr__(cb.CFG, "SETTINGS_FILE", f)
    assert cb.load_size() == cb.DROP and cb.load_dock() is None
    cb.save_size(500); cb.save_dock("left")
    assert cb.load_size() == 96 and cb.load_dock() == "left", "size and edge survive a restart"
    cb.save_dock(None); assert cb.load_dock() is None
    SettingsManager.save(AppState())
    assert cb.load_size() == 96, "SettingsManager.save erased the size"

calls = []
stub = NS(_sp={"dock": cb.Spring(0.0, 0.4), "size": cb.Spring(56.0)}, _docked=False, _edge="right", _w=cb.SIZE,
          _pos=(100, 50), _drag=cb.Drag(), _screen_size=lambda: (1920, 1080), _kick=lambda: calls.append("kick"),
          _drop=56)
stub._margin_right = lambda sw: cb.CompanionBubble._margin_right(stub, sw)
stub.undock = lambda: cb.CompanionBubble.undock(stub)
saved_dock = []
cb.save_dock = saved_dock.append; cb.save_position = lambda p: None
cb.CompanionBubble.dock(stub, "right", 800.0)
assert stub._docked and saved_dock == ["right"] and stub._sp["dock"].target == 1.0
assert stub._sp["dock"].damping < 1.0, "a throw bounces a little"
stub._sp["dock"].value = 1.0
assert stub._margin_right(1920) == cb.docked_margin("right", cb.SIZE, 1920)
stub._sp["dock"].value = 0.4                     # undocking restarts from what is on screen
before = stub._margin_right(1920)
cb.CompanionBubble.undock(stub)
assert not stub._docked and saved_dock[-1] is None and stub._sp["dock"].target == 0.0
assert stub._sp["dock"].value == 0.4 and stub._margin_right(1920) == before, "no jump mid-way"
stub._docked = True; stub._sp["dock"].value = 1.0
cb.CompanionBubble.undock(stub)
assert stub._pos[0] == cb.rest_margin("right", cb.SIZE, 1920), "fully stowed: out at the edge"
stub._docked = False; cb.CompanionBubble.dock(stub, "left", 0.0)
assert stub._sp["dock"].damping == 1.0, "a plain release settles without bounce"
print("dock ok")

# ---- the input region: only what is drawn takes the pointer -----------------------
# The window is bigger than the drop (shadow margin): clicks there go to the window below.
sizes = range(cb.DROP_MIN, cb.DROP_MAX + 1, cb.DROP_STEP)
for drop in sizes:
    w = cb.window_size(drop)
    c, r = w / 2, drop / 2
    for edge in ("left", "right"):
        reg = cb.input_region(w, drop, 0.0, edge)
        hit = lambda x, y: reg.contains_point(int(x), int(y))
        assert hit(c, c), drop
        for k in range(16):          # the whole drop, hovered (1.04) too, takes click and drag
            a = k * _tau / 16
            for rr in (r - 0.5, r * 1.04 - 0.5):
                assert hit(c + rr * _m.cos(a), c + rr * _m.sin(a)), (drop, k, rr)
            far = r * 1.04 + 3
            assert not hit(c + far * _m.cos(a), c + far * _m.sin(a)), ("margin", drop, k)
        for x, y in ((0, 0), (w - 1, 0), (0, w - 1), (w - 1, w - 1), (1, c), (w - 2, c)):
            assert not hit(x, y), ("margin", drop, x, y)

    # stowed: the on-screen strip of the window, along the tab (breathing included), nothing else
    for edge, e in (("right", 1), ("left", -1)):
        reg = cb.input_region(w, drop, 1.0, edge)
        xs = range(0, cb.TAB_HIT) if e > 0 else range(w - cb.TAB_HIT, w)
        for pulse in (0.0, 1.0):
            surf = frame(1.0, e, w=w, pulse=pulse, unit=drop / cb.DROP)
            drawn = [(x, y) for x in xs for y in range(w) if px(surf, x, y)[3] > 60]
            assert drawn and all(reg.contains_point(x, y) for x, y in drawn), (drop, edge, pulse)
        assert all(reg.contains_point(x, w // 2) for x in xs), "the whole TAB_HIT width is the target"
        assert not any(reg.contains_point(x, y) for x in xs for y in (0, 2, w - 3, w - 1)), "above and below the tab"
        assert not any(reg.contains_point(x, w // 2) for x in range(w) if x not in xs), "offscreen part"
# mid-way (the slide is interruptible): the drop still takes a click while it is drawn
assert cb.input_region(cb.SIZE, cb.DROP, 0.5, "right").contains_point(cb.SIZE // 2, cb.SIZE // 2)
print("input region ok")

# The bubble keeps the region up to date with the size and the stowing, and only on change.
shapes = []
live = NS(_sp={"dock": cb.Spring(0.0), "size": cb.Spring(56.0)}, _edge="right", _w=cb.SIZE, _hit=None,
          input_shape_combine_region=shapes.append)
sync = lambda: cb.CompanionBubble._sync_input(live)
sync(); sync()
assert len(shapes) == 1 and not shapes[-1].contains_point(1, cb.SIZE // 2), "set once"
live._sp["size"].value, live._w = 96.0, cb.window_size(96)
sync()
assert len(shapes) == 2 and shapes[-1].contains_point(live._w // 2 + 47, live._w // 2), "follows the size"
live._sp["dock"].value = 1.0
sync()
assert len(shapes) == 3 and shapes[-1].contains_point(1, live._w // 2), "follows the stowing"
assert not shapes[-1].contains_point(live._w // 2, live._w // 2)
synced = []
still = NS(_fit_window=lambda: None, _sync_input=lambda: synced.append(1), _w=1, _sp={"dock": cb.Spring()},
           _pos=(0, 0))
still._applied = cb.CompanionBubble._geometry(still)      # nothing moved
cb.CompanionBubble._sync_geometry(still)
assert synced == [1], "every geometry pass (kick and tick) refreshes the region"
print("live region ok")

print("✓ companion bubble OK")
