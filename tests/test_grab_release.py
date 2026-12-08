"""
Self-check for the exclusive grab, run without a keyboard:

    PYTHONPATH=src python tests/test_grab_release.py

A grab taken while a key is down swallows its release: the compositor saw the
press, never the release, and Ctrl or Alt stays stuck in every other app.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import loquivox.handlers.keyboard as kb  # noqa: E402
from evdev import ecodes  # noqa: E402
from loquivox.handlers.keyboard import GrabbedKeys, KeyboardHandler  # noqa: E402


class Dev:
    def __init__(self, *down):
        self.down, self.grabs, self.held_by_us, self.queue = list(down), 0, False, []

    def active_keys(self):
        return list(self.down)

    def grab(self):
        assert not self.down, f"grabbed with {self.down} still down"
        self.grabs += 1
        self.held_by_us = True

    def ungrab(self):
        self.held_by_us = False

    def read(self):
        events, self.queue = self.queue, []
        return events

    def press(self, code):
        self.queue.append(SimpleNamespace(type=ecodes.EV_KEY, code=code, value=1))

    def capabilities(self):
        return {ecodes.EV_KEY: [ecodes.KEY_A]}

    def close(self):
        pass


class Sel:
    def __init__(self, *devs):
        self.devs = list(devs)

    def register(self, dev, _events):
        self.devs.append(dev)

    def unregister(self, dev):
        pass

    def select(self, timeout=None):
        ready = [(SimpleNamespace(fileobj=d), 1) for d in self.devs if d.queue]
        if not ready:
            time.sleep(timeout or 0)
        return ready

    def close(self):
        pass


def grabbed_keys(*devs) -> GrabbedKeys:
    keys = GrabbedKeys.__new__(GrabbedKeys)
    keys._devices = keys._grabbable = list(devs)
    keys._selector, keys._grabbed = Sel(*devs), False
    return keys


kb.GRAB_WAIT_SEC = 0.2

# Held, then released: nothing is grabbed before the release, and the keys are
# answered meanwhile (CTRL held, SPACE pressed again to cycle).
ctrl, other = Dev(ecodes.KEY_LEFTCTRL), Dev()
keys = grabbed_keys(ctrl, other)
with keys.exclusive():
    assert not ctrl.grabs and not other.grabs, "grabbed while a key is down"
    assert keys.grabbed, "a pending grab reads as the user flipping the switch"
    ctrl.press(ecodes.KEY_SPACE)
    assert keys.poll({ecodes.KEY_SPACE: "cycle"}, 0.05) == "cycle"
    assert not ctrl.grabs and not other.grabs
    ctrl.down = []
    assert keys.poll({}, 0.05) is None
    assert ctrl.held_by_us and other.held_by_us, "released, and still no grab"
assert not ctrl.held_by_us and not keys.grabbed
print("✓ held then released: the grab waits for the release")

# Expired: no grab at all, even after a late release; the keys still answer.
ctrl = Dev(ecodes.KEY_LEFTALT)
keys = grabbed_keys(ctrl)
with keys.exclusive():
    keys.poll({}, 0.3)
    keys.follow(True)                    # re-asking does not restart the wait
    ctrl.down = []
    keys.poll({}, 0.05)
    assert not ctrl.grabs, "grabbed after the wait expired"
    ctrl.press(ecodes.KEY_ENTER)
    assert keys.poll({ecodes.KEY_ENTER: "confirm"}, 0.05) == "confirm"
with keys.exclusive():
    assert ctrl.held_by_us, "the next wait gave up for good"
print("✓ wait expired: no grab, the keys still answer")

# Dropped mid-wait while pending (the bubble's keyboard switch).
ctrl = Dev(ecodes.KEY_LEFTCTRL)
keys = grabbed_keys(ctrl)
keys.follow(True)
keys.follow(False)
ctrl.down = []
keys.poll({}, 0.05)
assert not ctrl.grabs and not keys.grabbed
print("✓ follow(False) cancels a pending grab")

# The settings capture button can be pressed with Enter: same rule.
enter = Dev(ecodes.KEY_ENTER)
real_select, real_find = kb.selectors.DefaultSelector, KeyboardHandler._find_keyboards
real_sleep = time.sleep
try:
    kb.selectors.DefaultSelector = Sel
    KeyboardHandler._find_keyboards = classmethod(lambda cls: [enter])

    def release_on_sleep(seconds):
        enter.down = []
        enter.press(ecodes.KEY_F3)
        time.sleep = real_sleep
        real_sleep(seconds)

    time.sleep = release_on_sleep
    assert KeyboardHandler.capture_next_key(timeout=0.5) == "F3"
    assert enter.grabs == 1, enter.grabs
finally:
    kb.selectors.DefaultSelector, time.sleep = real_select, real_sleep
    KeyboardHandler._find_keyboards = real_find
print("✓ hotkey capture waits for the release too")

print("\n✓ grab checks pass")
