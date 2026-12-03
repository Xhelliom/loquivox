"""
Checks for the companion bubble's alternative styles.

    python tests/test_companion_bubble_styles.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cairo

from loquivox.ui import companion_bubble as cb
from loquivox.ui import companion_bubble_styles as st

assert len(st.VARIANTS) == 4 and "goutte-plus" not in st.VARIANTS, st.VARIANTS
assert st.CHOICES == ("goutte", "plasma", "radar", "reacteur", "signal"), st.CHOICES
c = cb.SIZE // 2


def frame(name, state, t, level=0.0, rig=None, sim=None):
    """Draw ``state`` at time ``t`` after a warm-up, as the bubble would have it."""
    sim, rig = sim or st.Sim(), rig or st.Rig()
    look = None
    for i in range(int(t * 20) + 1):
        look = sim.step(1 / 20, state, level)
        st.draw(name, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)), look, rig, i / 20)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cb.SIZE, cb.SIZE)
    st.draw(name, cairo.Context(surf), look, rig, t)
    return surf


def alpha(surf, x, y):
    return surf.get_data()[y * surf.get_stride() + x * 4 + 3]


# every style × every state draws something visible, inside the frame
for name in st.VARIANTS:
    for state in st.DEMO_STATES:
        s = frame(name, state, 1.0, 0.7 if state in ("listening", "speaking") else 0.0)
        assert alpha(s, 0, 0) == 0 and alpha(s, cb.SIZE - 1, cb.SIZE - 1) == 0, (name, state, "corners")
        assert any(s.get_data()[3::4]), (name, state, "blank")

# each state shows in motion, not only in colour: standby moves, silent is still
for name in st.VARIANTS:
    assert bytes(frame(name, "idle", 1.0).get_data()) != bytes(frame(name, "idle", 1.4).get_data()), name
    sim, rig = st.Sim(), st.Rig()
    for i in range(80):                                   # settle into silence
        look = sim.step(1 / 20, "silent", 0.0)
        st.draw(name, cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)), look, rig, i / 20)
    a, b = (bytes(frame(name, "silent", t, rig=rig, sim=sim).get_data()) for t in (4.0, 4.5))
    assert a == b, (name, "silent must be still")

# the voice changes the picture, and listening/speaking turn opposite ways
for name in st.VARIANTS:
    assert bytes(frame(name, "speaking", 1.0, 0.0).get_data()) != \
        bytes(frame(name, "speaking", 1.0, 0.9).get_data()), name
rig = st.Rig()
for state, sign in (("listening", 1), ("speaking", -1)):
    rig, look = st.Rig(), st.Sim().step(0.05, state, 0.0)
    look.amp = 1.0
    for i in range(20):
        rig.step(look, i / 20)
    assert rig.spin * sign > 0, (state, rig.spin)

# the shipped look stays the default and is exactly cb.paint
os.environ.pop("LOQUIVOX_BUBBLE_STYLE", None)
st._style = None
assert st.current_style() == st.DEFAULT_STYLE == "goutte"
look = cb.Look(rgb=cb.STATES["idle"], level=0.3)
a, b = (cairo.ImageSurface(cairo.FORMAT_ARGB32, cb.SIZE, cb.SIZE) for _ in range(2))
cb.paint(cairo.Context(a), look)
st.draw(st.DEFAULT_STYLE, cairo.Context(b), look, st.Rig(), 0.0)
assert bytes(a.get_data()) == bytes(b.get_data())
# the choice comes from config.toml, unknown -> goutte, and follows reload_config()
from loquivox import config as cfgmod
os.environ.pop("LOQUIVOX_BUBBLE_STYLE", None)
st._style = None
for value, want in (("radar", "radar"), ("goutte-plus", "goutte"), ("nope", "goutte"), ("signal", "signal"), ("plasma", "plasma")):
    cfgmod._load_user_toml = lambda v=value: {"companion": {"bubble_style": v}}
    cfgmod.CFG = cfgmod._build_config()
    assert st.current_style() == want, (value, st.current_style())

# --demo --style goutte must force the default, not fall back to config.toml
cfgmod._load_user_toml = lambda: {"companion": {"bubble_style": "radar"}}
cfgmod.CFG = cfgmod._build_config()
st.set_style("goutte")
assert st.current_style() == "goutte"
st._style = None

# ------------------------------------------------------------------ signal
sig = st.theme("signal")
levels = {"listening": 0.7, "speaking": 0.7}


def pixels(name, state, t=3.0, level=None):
    return bytes(frame(name, state, t, levels.get(state, 0.0) if level is None else level).get_data())


def grey(data):
    return bytes((data[i] + data[i + 1] + data[i + 2]) // 3 for i in range(0, len(data), 4))


# each state has its own SHAPE (without colour); "cloud" (session opening) shows the three
# dots in a whole ring, "thinking" breaks that ring into a turning arc
shapes = {s: grey(pixels("signal", s)) for s in st.DEMO_STATES}
assert len(set(shapes.values())) == 6

# the pictograms crossfade: just after a change the picture is neither the old one nor the new one
def after(first, then, seconds):
    sim, rig = st.Sim(), st.Rig()
    scratch = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
    for i in range(40):
        st.draw("signal", scratch, sim.step(1 / 20, first, 0.0), rig, i / 20)
    t = 39 / 20
    for _ in range(max(1, round(seconds * 60))):
        t += 1 / 60
        st.draw("signal", scratch, sim.step(1 / 60, then, 0.0), rig, t)
    return rig


rig = after("idle", "listening", 0.05)
assert 0.1 < rig.w["listening"] < 0.9 and 0.1 < rig.w["idle"] < 0.9, rig.w
rig = after("idle", "silent", sig.fade)
assert rig.w["silent"] > 0.98, rig.w
# a frame coming late (slow standby, no timer) must not skip the fade
rig = after("idle", "idle", 0.1)
st.draw("signal", cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)),
        st.Sim().step(0.05, "listening", 0.0), rig, rig.t + 5.0)
assert rig.w["listening"] < 0.5, rig.w
# ...and with GTK animations off nothing fades: the new state is there at once
st.draw("signal", cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)),
        st.Sim().step(0.05, "speaking", 0.0), rig, rig.t, snap=True)
assert rig.w["speaking"] == 1.0 and rig.w["idle"] == 0.0, rig.w

# standby has its own cadence, deaf to the room; the other styles keep the drop's
iv = cb.tick_interval
kw = dict(moving=False, anim=True, visible=True)
for loud in (False, True):
    assert iv("idle", loud=loud, rates=sig.rates, **kw) >= 250 or iv("idle", loud=loud, rates=sig.rates, **kw) == 0
assert iv("idle", loud=False, **kw) == 66 and iv("idle", loud=True, **kw) == 16
assert iv("cloud", loud=False, rates=sig.rates, **kw) == 16, "the rolling dots need 60 fps"
assert iv("silent", loud=False, rates=sig.rates, **kw) == 0
assert iv("idle", loud=False, rates=sig.rates, docked=True, **kw) == 0
assert iv("idle", loud=False, rates=sig.rates, **dict(kw, moving=True)) == 16
for name in ("goutte", "plasma", "radar", "reacteur"):
    t = st.theme(name)
    assert not t.rates and t.tab is None and t.tab_len is None and not t.fade, name
# the standby dot breathes at the speed of the clock, however slow the frames
sim, a, b = st.Sim(), st.Rig(), st.Rig()
scratch = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
look = sim.step(0.05, "idle", 0.0)
look.amp = 1.0
for i in range(9):
    st.draw("signal", scratch, look, a, i * 0.25)
for i in range(121):
    st.draw("signal", scratch, look, b, i / 60)
assert abs(a.sig_breath - b.sig_breath) < 1e-6 and a.sig_breath > 1.5, (a.sig_breath, b.sig_breath)


# stowed: signal's own tab (dark capsule, a stroke that grows with the voice), on both edges
def stowed(state, edge, w=cb.SIZE, unit=1.0, level=0.0):
    sim, rig = st.Sim(), st.Rig()
    for i in range(40):
        look = sim.step(1 / 20, state, level)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, w)
        edge_x = cb.TAB_HIT if edge > 0 else w - cb.TAB_HIT
        cb.paint_window(cairo.Context(surf), look, w=w, unit=unit, dock=1.0, edge=edge, edge_x=edge_x,
                        tab=st.tab_hook("signal", rig, i / 20))
    return surf


def bgra(surf, x, y):
    o = y * surf.get_stride() + x * 4
    return tuple(surf.get_data()[o:o + 4])


assert st.tab_hook("goutte", st.Rig(), 0.0) is None
for edge, x in ((1, 4), (-1, cb.SIZE - 5)):
    s = stowed("idle", edge)
    px = bgra(s, x, cb.SIZE // 2 - 16)
    assert px[3] > 200 and max(px[:3]) < 60, ("dark capsule", edge, px)
    assert bytes(s.get_data()) != bytes(stowed("listening", edge, level=0.8).get_data())
# the click zone follows the tab, at every size, and the drop's disc is unchanged
for drop in range(cb.DROP_MIN, cb.DROP_MAX + 1, cb.DROP_STEP):
    w, unit = cb.window_size(drop), drop / cb.DROP
    for edge, e in (("right", 1), ("left", -1)):
        reg = cb.input_region(w, drop, 1.0, edge, tab_len=sig.tab_len(unit))
        xs = range(0, cb.TAB_HIT) if e > 0 else range(w - cb.TAB_HIT, w)
        surf = stowed("speaking", e, w=w, unit=unit, level=1.0)
        drawn = [(x, y) for x in xs for y in range(w) if bgra(surf, x, y)[3] > 60]
        assert drawn and all(reg.contains_point(x, y) for x, y in drawn), (drop, edge)
        assert not any(reg.contains_point(x, y) for x in xs for y in (0, w - 1)), (drop, edge)

# the live bubble: choosing signal changes its click zone; on standby the mic wakes nothing
from types import SimpleNamespace as NS
shapes_set, kicks = [], []
big = cb.window_size(cb.DROP_MAX)
live = NS(_sp={"dock": cb.Spring(1.0), "size": cb.Spring(float(cb.DROP_MAX))}, _edge="right", _w=big, _hit=None,
          input_shape_combine_region=shapes_set.append, _state="idle", _loud=False, _kick=None)
live._deaf = lambda: cb.CompanionBubble._deaf(live)
st.set_style("goutte")
cb.CompanionBubble._sync_input(live)
st.set_style("signal")
cb.CompanionBubble._sync_input(live)
top = int(big / 2 - sig.tab_len(cb.DROP_MAX / cb.DROP) / 2)      # signal's tab is the longer one
assert len(shapes_set) == 2 and shapes_set[1].contains_point(2, top) and not shapes_set[0].contains_point(2, top)
idle_add, cb.GLib.idle_add = cb.GLib.idle_add, lambda f, *a: kicks.append(1)
cb.CompanionBubble.set_level(live, 0.5)
assert not kicks and live._deaf()
live._state = "listening"
cb.CompanionBubble.set_level(live, 0.0)
assert kicks
st.set_style("goutte")
live._state = "idle"
assert not live._deaf()
cb.GLib.idle_add = idle_add
st._style = None

# Apply repaints the live bubble even when it has no timer (silent)
from loquivox.handlers import companion as comp
kicked = []
class _Bubble:
    def _kick(self): kicked.append(1)
comp._companion = comp.Companion.__new__(comp.Companion)
comp._companion.bubble = _Bubble()
comp.restyle()
assert kicked, "restyle() must repaint the bubble"
src = (Path(__file__).parent.parent / "src/loquivox/ui/settings_dialog.py").read_text()
assert "companion.restyle()" in src.split("def _on_apply_companion")[1].split("def ")[0]

print("✓ companion bubble styles OK")
