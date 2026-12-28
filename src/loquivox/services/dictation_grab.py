"""
The exclusive grab of the keyboard while a toggle-mode dictation records, so
that Esc and Space do not also reach the application behind.

The grab is taken on the listener's own devices, so every shortcut still
arrives there. The listener calls ``follow`` on each turn of its loop;
``release`` is called by whatever ends a recording, from any thread.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, List, Optional

from loquivox import config as config_module
from loquivox.state import STATE

#: a microphone that has delivered nothing for this long is lost
MIC_SILENT_SEC = 2.0

_lock = threading.Lock()
_grabbed: list = []


def wanted() -> bool:
    """True while the keyboard should be ours: a toggle-mode dictation that is
    capturing. In hold-to-talk a key is down, so it cannot be grabbed."""
    return bool(STATE.recording and STATE.toggle_mode and not STATE.talk_active
                and STATE.current_mode in config_module.CFG.RECORDING_MODES
                and time.monotonic() - STATE.audio_at < MIC_SILENT_SEC)


def follow(devices: Callable[[], List], grab: Callable[[List], Optional[List]]) -> None:
    """Take or give back the grab. ``grab`` refuses while a key is down, and is
    simply tried again at the next call."""
    with _lock:
        if not wanted():
            _ungrab()
        elif not _grabbed:
            _grabbed.extend(grab(devices()) or [])   # listed only when needed


def release() -> None:
    with _lock:
        _ungrab()


def _ungrab() -> None:
    for dev in _grabbed:
        try:
            dev.ungrab()
        except Exception:
            pass  # unplugged or closed: the kernel has dropped it
    _grabbed.clear()
