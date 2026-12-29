"""
One journal line per spoken request that called a tool: how long from the end of
the sentence to the call, to the first gesture sent, to the first visible action,
to the end. Times only, never a word of what was said or done.

    ⏱️  Request: speech → call 1.15 s → sent 1.40 s → first action 2.90 s → done 4.20 s

``sent`` and ``first action`` part when the gesture's effect takes time to show:
a launched application has its window only once it has started.

The engines report the sentence (``heard`` on each captured block, or
``speech_end``) and the calls (``call`` / ``end``); whatever really acts reports
``sent`` as the gesture goes and ``action`` when it can be seen. Nothing here names a plugin, and nothing waits.
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import threading
import time
from typing import Dict, Optional

import numpy as np

import loquivox.config as config_module

_lock = threading.Lock()
_floor = 1.0                    # the room, followed downwards at once, upwards slowly
_speech: Optional[float] = None
_request: Optional[Dict[str, Optional[float]]] = None


def heard(block: np.ndarray) -> None:
    """A captured block that is not the assistant's own voice: was the user speaking?"""
    global _floor, _speech
    if not block.size:
        return
    level = float(np.sqrt(np.mean(np.square(block))))
    _floor = min(_floor * 1.002, level) if level else _floor
    if level > max(config_module.CFG.TALK_VAD_THRESHOLD, 3 * _floor):
        _speech = time.monotonic()


def speech_end(at: Optional[float] = None) -> None:
    """For an engine that knows when the sentence ended."""
    global _speech
    _speech = time.monotonic() if at is None else at


def call() -> None:
    """A tool was called: a request is open. Further calls belong to it."""
    global _request
    with _lock:
        if _request is None:
            _request = {"speech": _speech, "call": time.monotonic(), "sent": None, "action": None}


def _first(key: str) -> None:
    with _lock:
        if _request is not None and _request[key] is None:
            _request[key] = time.monotonic()


def sent() -> None:
    """A gesture is on its way; only the first counts."""
    _first("sent")


def action() -> None:
    """Something the user can see has just been done; only the first counts."""
    _first("action")


def end() -> None:
    """The request's work is over: its line, once."""
    global _request
    with _lock:
        request, _request = _request, None
    if request is None:
        return
    now = time.monotonic()
    start = request["speech"]
    if start is None:           # typed, or the sentence was not heard locally
        start, first = request["call"], "call"
    else:
        first = f"speech → call {request['call'] - start:.2f} s"
    gone, acted = request["sent"], request["action"]
    print(f"⏱️  Request: {first} → "
          + (f"sent {gone - start:.2f} s → " if gone else "")
          + (f"first action {acted - start:.2f} s" if acted else "no action")
          + f" → done {now - start:.2f} s")


if __name__ == "__main__":
    import contextlib
    import io

    def said() -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            end()
        return buf.getvalue()

    assert said() == ""                                 # nothing called: no line
    heard(np.zeros(320, np.float32))
    heard(np.full(320, 0.0005, np.float32))
    assert _speech is None, "room noise read as speech"
    heard(np.full(320, 0.2, np.float32))
    assert _speech is not None
    call()
    sent()
    action()
    first = _request["action"]
    action()
    assert _request["action"] == first
    line = said()
    assert "speech → call" in line and "sent" in line and "first action" in line and "done" in line, line
    assert said() == ""
    call()
    assert "no action" in said()
    print("✓ request timing OK")
