"""
Self-check for a lost key release, without a keyboard:

    PYTHONPATH=src python tests/test_phantom_modifier.py

A release that never reaches the listener must not leave ALT "held" for ever,
or a bare SPACE starts the ALT+SPACE dictation.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import loquivox.config as config_module  # noqa: E402
from evdev import ecodes  # noqa: E402
from loquivox.handlers.keyboard import KeyboardHandler as K  # noqa: E402

ALT, SPACE = ecodes.KEY_LEFTALT, ecodes.KEY_SPACE

K.reload_hotkeys(replace(config_module.CFG, HOTKEYS_ACTIVE="all", HOTKEY_DEFS={
    **config_module.CFG.HOTKEY_DEFS,
    "dictation": ("ALT+SPACE", ["ALT+SPACE"]),
    "pause": ("SPACE", ["SPACE"]),
}))

fired = []
K._on_press = classmethod(lambda cls, mode: fired.append(mode))
K._on_release = classmethod(lambda cls, mode: None)


class Dev:
    def __init__(self, path, *down, broken=False):
        self.path, self.down, self.broken = path, list(down), broken

    def active_keys(self):
        if self.broken:
            raise OSError("gone")
        return list(self.down)

    def close(self):
        pass


def event(code, value):
    K._handle_key_event(SimpleNamespace(type=ecodes.EV_KEY, code=code, value=value))


def listen(*devs, held=()):
    fired.clear()
    K._held, K._active = set(held), {}
    K._listened = {dev.path: dev for dev in devs}
    return K._listened


# ALT left in _held, the kernel has no key down but the SPACE being pressed.
listen(Dev("a", SPACE), Dev("b"), held=[ALT])
event(SPACE, 1)
assert fired == ["pause"], f"a phantom ALT started {fired}"
assert ALT not in K._held, K._held
print("✓ phantom ALT: no dictation, _held purged")

# Really held, on the same keyboard or on another one: dictation still starts.
for devs in ((Dev("a", ALT, SPACE),), (Dev("a", ALT), Dev("b", SPACE))):
    listen(*devs)
    event(ALT, 1)
    event(SPACE, 1)
    assert fired == ["dictation"], fired
print("✓ ALT+SPACE really held still dictates")

# The kernel cannot be asked: keep the previous behaviour.
listen(Dev("a", broken=True), held=[ALT])
event(SPACE, 1)
assert fired == ["dictation"], fired
print("✓ unreadable state: unchanged")

# A keyboard goes away with ALT down: nothing of it stays in _held.
for rest in ([], [Dev("b")], [Dev("b", broken=True)]):
    gone = Dev("a", broken=True)
    registered = listen(gone, *rest, held=[ALT])
    K._drop_device(SimpleNamespace(unregister=lambda d: None), registered, gone)
    assert not K._held, K._held
print("✓ a vanished keyboard leaves nothing held")

# ... but a key still down on another keyboard survives it.
gone = Dev("a", broken=True)
registered = listen(gone, Dev("b", ALT), held=[ALT, ecodes.KEY_LEFTCTRL])
K._drop_device(SimpleNamespace(unregister=lambda d: None), registered, gone)
assert K._held == {ALT}, K._held
print("✓ keys held elsewhere survive")

print("\n✓ phantom modifier checks pass")
