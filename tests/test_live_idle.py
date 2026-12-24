"""
A Live session is not idle while the companion works or is heard: the idle delay
starts again at the end of the work and of the reply played. Both Live engines.
No network, no audio device.

    python tests/test_live_idle.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import threading
import types

from test_companion_thinking import LOUD_PCM, _play, _user_stops, _wait

from loquivox.handlers.mode import ModeHandler
from loquivox.services import live_audio
from loquivox.services.gemini_live import GeminiLive
from loquivox.services.live_talk import LiveTalk
from loquivox.services.talk import TalkSession

#: longer than any idle_timeout
LONG = 60.0


def _elapse(talk, seconds: float = LONG) -> None:
    """As if nothing had happened for that long, work included."""
    talk._last_activity -= seconds
    talk._renewed -= seconds
    for key in talk._working:
        talk._working[key] -= seconds


def _queue(talk) -> None:
    talk._chunks.append((LOUD_PCM, True))
    talk._queued += len(LOUD_PCM)
    talk._audible += 1


def _gemini(release):
    session = TalkSession(write=False)
    session.consult = lambda: release.wait(5) and "Il est midi."
    talk = GeminiLive(session)

    class _Conn:
        async def send_tool_response(self, **kw): pass
    talk._conn = _Conn()
    threading.Thread(target=talk._loop.run_forever, daemon=True).start()
    talk._handle(types.SimpleNamespace(tool_call=types.SimpleNamespace(function_calls=[
        types.SimpleNamespace(id="c1", name="ask_loquivox", args={})])))
    return talk


def _openai(release):
    session = TalkSession(write=False)
    session.consult = lambda: release.wait(5) and "Il est midi."
    talk = LiveTalk(session, delegation="client")
    talk.SETTLE_FIRST = 0.05
    talk._append = lambda *a, **k: None
    _user_stops(talk)
    talk._handle(types.SimpleNamespace(
        type="session.delegation.created",
        delegation=types.SimpleNamespace(id="d1", target="client")))
    talk._close_turn("user")
    return talk


def _stop(talk) -> None:
    if isinstance(talk, GeminiLive):
        talk._loop.call_soon_threadsafe(talk._loop.stop)


def _engine(start) -> None:
    release = threading.Event()
    talk = start(release)
    _elapse(talk)
    assert talk.idle_for() == 0.0, "work in flight is not silence"
    release.set()
    assert _wait(lambda: not talk._working)
    assert talk.idle_for() < 1, "the delay starts again when the work ends"
    _queue(talk)                      # the reply arrives at once…
    _elapse(talk)
    _play(talk, LOUD_PCM)             # …and is heard long after
    assert talk.idle_for() < 1, "the delay starts again when the reply has been heard"
    _elapse(talk)
    assert talk.idle_for() >= LONG, "nothing going on: the session must close"
    _stop(talk)


def _stuck(start) -> None:
    release = threading.Event()
    talk = start(release)
    _elapse(talk, live_audio.work_max() + 1)
    assert talk.idle_for() > live_audio.work_max(), "stuck work must not hold the session"
    release.set()
    assert _wait(lambda: not talk._working)
    _stop(talk)


def test_gemini_live():
    _engine(_gemini)


def test_openai_live():
    _engine(_openai)


def test_stuck_work_gemini():
    _stuck(_gemini)


def test_stuck_work_openai():
    _stuck(_openai)


def test_stuck_plugin_answer():
    talk = types.SimpleNamespace(idle_for=lambda: LONG)
    session = types.SimpleNamespace(desks=types.SimpleNamespace(coming=lambda: True, works=lambda: []))
    seen = [float("-inf")]
    assert ModeHandler._companion_idle(talk, session, seen) == 0.0
    seen[0] -= live_audio.work_max() + 1
    seen[1] -= live_audio.work_max() + 1
    assert ModeHandler._companion_idle(talk, session, seen) >= LONG


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
