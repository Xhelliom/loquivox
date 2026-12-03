"""
The companion's "thinking" state: from the end of the user's sentence to the
first sound of the reply, a tool call included. No network, no audio device.

    python tests/test_companion_thinking.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import base64
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cairo  # noqa: E402

import loquivox.managers.chat as chat_module  # noqa: E402
from loquivox.config import CFG  # noqa: E402
from loquivox.handlers import companion as comp  # noqa: E402
from loquivox.handlers.mode import ModeHandler  # noqa: E402
from loquivox.services import events, live_audio  # noqa: E402
from loquivox.services.gemini_live import GeminiLive  # noqa: E402
from loquivox.services.live_talk import LiveTalk  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402
from loquivox.ui import companion_bubble as cb  # noqa: E402
from loquivox.ui import companion_bubble_styles as st  # noqa: E402

chat_module.ChatManager.add_message = staticmethod(lambda role, text="": None)
chat_module.ChatManager.stream = staticmethod(lambda role, text: None)

LOUD_PCM = (8000).to_bytes(2, "little", signed=True) * 1024
SOFT_PCM = bytes(2048)


class _Bubble:
    def __init__(self): self.states, self.levels = [], []
    def set_state(self, s): self.states.append(s)
    def set_level(self, x): self.levels.append(x)


def _wait(predicate):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _user_stops(talk):
    """The user said something, and has been quiet for a turn gap."""
    talk._on_delta("user", "quelle heure est-il ?")
    talk._last_delta["user"] -= CFG.TALK_LIVE_TURN_GAP + 0.1


def _play(talk, pcm):
    talk._primed = True
    talk._on_play(bytearray(len(pcm)), len(pcm) // 2, None, None)


def test_bubble_goes_thinking_then_speaking():
    presence = types.SimpleNamespace()
    bubble = _Bubble()
    c = comp.Companion(presence, bubble)
    seen = []
    sub = lambda name, data: seen.append(data.get("state"))
    events.subscribe(sub)
    due = [False]
    c.thinking = lambda: due[0]
    STATE.companion_session = True
    try:
        c.on_level("in", 0.4)
        due[0] = True
        c.on_level("in", 0.01)
        assert bubble.levels[-1] == 0.0, "thinking is not the microphone"
        c.on_level("out", 0.3)               # the first sound wins over a tool still running
        c._loud -= comp.SPEAK_HOLD + 0.1
        c.on_level("in", 0.0)                # "I'm looking" said, the tool still at work
        due[0] = False
        c.on_level("in", 0.0)
    finally:
        STATE.companion_session = False
        events._subscribers.remove(sub)
    want = ["listening", "thinking", "speaking", "thinking", "listening"]
    assert bubble.states == want and seen == want, (bubble.states, seen)
    assert "thinking" in events.EVENTS["companion.state"]["state"]


def test_the_companion_asks_the_engine_it_opens():
    c = comp.Companion(types.SimpleNamespace(), _Bubble())
    comp._companion = c
    got = []
    real = ModeHandler._talk_converse_server
    ModeHandler._talk_converse_server = staticmethod(
        lambda session, keys, engine, label: got.append(engine(session)))
    try:
        comp._converse(TalkSession(write=False))
    finally:
        ModeHandler._talk_converse_server = real
        comp._companion = None
    assert c.thinking == got[0].thinking, c.thinking


def _common(talk):
    assert not talk.thinking(), "nobody has asked anything"
    talk._on_delta("user", "quelle heure")
    assert not talk.thinking(), "the user is still talking"
    talk._close_turn("user")
    assert talk.thinking(), "turn over, no reply yet"
    talk._asked_at -= live_audio.REPLY_WAIT + 1
    assert not talk.thinking(), "a reply that never comes must not stick"
    _user_stops(talk)
    assert talk.thinking()


def test_openai_live_until_the_first_sound():
    talk = LiveTalk(TalkSession(write=False), delegation="client")
    _common(talk)
    talk._handle(types.SimpleNamespace(type="session.output_audio.delta",
                                       delta=base64.b64encode(LOUD_PCM).decode()))
    assert talk.thinking(), "received is not heard"
    _play(talk, LOUD_PCM)
    assert not talk.thinking()


def test_openai_live_client_delegation():
    session = TalkSession(write=False)
    release = threading.Event()
    session.consult = lambda: release.wait(5) and "Il est midi."
    talk = LiveTalk(session, delegation="client")
    talk.SETTLE_FIRST = 0.05
    _user_stops(talk)
    talk._handle(types.SimpleNamespace(
        type="session.delegation.created",
        delegation=types.SimpleNamespace(id="d1", target="client")))
    talk._chunks.append((LOUD_PCM, False))
    talk._queued += len(LOUD_PCM)
    _play(talk, LOUD_PCM)                     # "let me check"
    assert talk.thinking(), "the tool is still running"
    talk._on_delta("user", "et demain")
    assert not talk.thinking(), "the user has the floor"
    talk._close_turn("user")
    release.set()
    assert _wait(lambda: not talk._working)
    assert talk.thinking(), "answer handed over, not yet heard"
    talk._chunks.append((LOUD_PCM, False))
    talk._queued += len(LOUD_PCM)
    _play(talk, LOUD_PCM)
    assert not talk.thinking()


def test_openai_live_responses_delegation():
    talk = LiveTalk(TalkSession(write=False), delegation="responses")
    talk._handle(types.SimpleNamespace(
        type="session.delegation.created",
        delegation=types.SimpleNamespace(id="d1", target="responses")))
    assert talk.thinking()

    def nested(kind):
        talk._handle(types.SimpleNamespace(type="response.event", delegation_id="d1",
                                           event={"type": kind}))
    nested("response.completed")
    assert not talk._working and talk.thinking(), "the voice has yet to say it"
    talk._handle(types.SimpleNamespace(
        type="session.delegation.created",
        delegation=types.SimpleNamespace(id="d2", target="responses")))
    talk._handle(types.SimpleNamespace(type="response.event", delegation_id="d2",
                                       event={"type": "response.failed"}))
    assert not talk._working


def test_gemini_live():
    talk = GeminiLive(TalkSession(write=False))
    _common(talk)
    part = types.SimpleNamespace(inline_data=types.SimpleNamespace(data=LOUD_PCM))
    talk._handle(types.SimpleNamespace(server_content=types.SimpleNamespace(
        model_turn=types.SimpleNamespace(parts=[part]))))
    assert talk.thinking(), "received is not heard"
    _play(talk, LOUD_PCM)
    assert not talk.thinking()
    _user_stops(talk)                          # a turn the model ends without a word
    talk._handle(types.SimpleNamespace(
        server_content=types.SimpleNamespace(turn_complete=True)))
    assert not talk.thinking()


def test_gemini_function_call():
    session = TalkSession(write=False)
    release = threading.Event()
    session.consult = lambda: release.wait(5) and "Il est midi."
    talk = GeminiLive(session)
    sent = []

    class _Conn:
        async def send_tool_response(self, **kw): sent.append(kw)
    talk._conn = _Conn()
    threading.Thread(target=talk._loop.run_forever, daemon=True).start()
    call = types.SimpleNamespace(id="c1", name="ask_loquivox", args={})
    talk._handle(types.SimpleNamespace(
        tool_call=types.SimpleNamespace(function_calls=[call])))
    talk._handle(types.SimpleNamespace(
        server_content=types.SimpleNamespace(turn_complete=True)))
    assert talk.thinking(), "the tool is still running"
    release.set()
    assert _wait(lambda: not talk._working)
    assert talk.thinking(), "answer handed over, not yet heard"
    assert _wait(lambda: sent)
    talk._loop.call_soon_threadsafe(talk._loop.stop)


def _draw(name, state):
    sim, rig = st.Sim(), st.Rig()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cb.SIZE, cb.SIZE)
    for i in range(21):
        look = sim.step(1 / 20, state, 0.0)
        st.draw(name, cairo.Context(surf), look, rig, i / 20)
    return bytes(surf.get_data())


def test_every_style_shows_thinking():
    assert cb.STATES["thinking"] == cb.STATES["listening"], "still a billed cloud session"
    assert "thinking" in st.DEMO_STATES
    assert cb.tick_interval("thinking", moving=False, loud=False, anim=True, visible=True) == 16
    assert cb.tick_interval("thinking", moving=False, loud=False, anim=True, visible=True,
                            docked=True) == 33
    for name in st.CHOICES:
        assert _draw(name, "thinking") != _draw(name, "listening"), name
        assert _draw(name, "thinking") != _draw(name, "cloud"), name
    # the shipped drop, still (animations off): the shape alone tells them apart
    def still(state, think):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cb.SIZE, cb.SIZE)
        cb.paint(cairo.Context(surf), cb.Look(rgb=cb.STATES[state], amp=0.0,
                                              thinking=think, state=state))
        return bytes(surf.get_data())
    assert still("thinking", 1.0) != still("listening", 0.0)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
