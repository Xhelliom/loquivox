"""
Platform abstraction layer.

Detects the display session type (X11 or Wayland) at import time
and provides factory functions for platform-specific backends.

Usage:
    from loquivox.platform import get_clipboard, get_input, get_screenshot
    clipboard = get_clipboard()
    clipboard.copy("Hello")
"""
from __future__ import annotations

import os
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loquivox.platform.base import (AwayBackend, ClipboardBackend, InputBackend,
                                         LoopbackCaptureBackend, ScreenshotBackend)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Session detection
# ---------------------------------------------------------------------------

def detect_session_type() -> str:
    """
    Detect the display session type from the environment.

    Returns:
        'wayland' or 'x11'
    """
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session == "wayland":
        return "wayland"
    if session == "x11":
        return "x11"
    # Fallback heuristics
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    # Conservative default
    return "x11"


SESSION_TYPE: str = detect_session_type()

logger.info("Detected session type: %s", SESSION_TYPE)

# ---------------------------------------------------------------------------
# Singleton backend instances (lazy-initialized)
# ---------------------------------------------------------------------------

_clipboard: ClipboardBackend | None = None
_input: InputBackend | None = None
_screenshot: ScreenshotBackend | None = None
_away: AwayBackend | None = None


def get_clipboard() -> ClipboardBackend:
    """Get the platform-specific clipboard backend (singleton)."""
    global _clipboard
    if _clipboard is None:
        if SESSION_TYPE == "wayland":
            from loquivox.platform.wayland import WaylandClipboard
            _clipboard = WaylandClipboard()
        else:
            from loquivox.platform.x11 import X11Clipboard
            _clipboard = X11Clipboard()
    return _clipboard


def get_input() -> InputBackend:
    """Get the platform-specific input simulation backend (singleton)."""
    global _input
    if _input is None:
        if SESSION_TYPE == "wayland":
            from loquivox.platform.wayland import WaylandInput
            _input = WaylandInput()
        else:
            from loquivox.platform.x11 import X11Input
            _input = X11Input()
    return _input


def get_screenshot() -> ScreenshotBackend:
    """Get the platform-specific screenshot backend (singleton)."""
    global _screenshot
    if _screenshot is None:
        if SESSION_TYPE == "wayland":
            from loquivox.platform.wayland import WaylandScreenshot
            _screenshot = WaylandScreenshot()
        else:
            from loquivox.platform.x11 import X11Screenshot
            _screenshot = X11Screenshot()
    return _screenshot


def get_away() -> AwayBackend:
    """Get the platform-specific lock/idle watcher (singleton)."""
    global _away
    if _away is None:
        if SESSION_TYPE == "wayland":
            from loquivox.platform.wayland import WaylandAway
            _away = WaylandAway()
        else:
            from loquivox.platform.logind import LogindAway   # X11: lock only, no idle
            _away = LogindAway()
    return _away


def get_capture() -> LoopbackCaptureBackend:
    """Meeting capture. It depends on the sound server, not on X11 or Wayland."""
    from loquivox.platform.pipewire import PipeWireCapture   # the only one so far
    return PipeWireCapture()
