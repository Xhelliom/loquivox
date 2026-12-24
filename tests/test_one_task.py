"""
One agent loop at a time, under both Live engines: a second call of the voice
model starts nothing and is still answered; a new sentence of the user's is read
by the running loop. No network, no audio device.

    python tests/test_one_task.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import json
import threading
import types

from test_companion_thinking import _wait

import loquivox.managers.chat as chat_module
from loquivox.services import plugins
from loquivox.services.ai import AIService
from loquivox.services.gemini_live import GeminiLive
from loquivox.services.live_talk import LiveTalk
from loquivox.services.talk import ALREADY_WORKING, TalkSession
from loquivox.state import STATE

chat_module.ChatManager.add_message = staticmethod(lambda *a, **k: None)
chat_module.ChatManager.stream = staticmethod(lambda *a, **k: None)

done: list = []            # gestures run, in order
inside, release = threading.Event(), threading.Event()


def _gesture(args):
    inside.set()
    assert release.wait(5)
    done.append(args.get("step"))
    return "clicked"


plugins.register(plugins.Plugin(
    name="gesture", description="d", parameters={"type": "object"}, run=_gesture,
    message=lambda a, r: {"role": "system", "content": r}))


class Model:
    """Clicks « a » then « b »; after a new sentence, « c » instead of « b »."""

    def __init__(self, late: str = "") -> None:
        self.requests: list = []
        self.late = late            # a sentence said while the last answer is written
        self.session = None

    def __call__(self, messages, tool_calls_out=None, **_kw):
        self.requests.append(messages)
        ran = sum(m.get("role") == "tool" for m in messages)
        replaced = any("While you were working" in str(m.get("content")) for m in messages)
        if ran < 2 and not (self.late and len(self.requests) > 3):
            step = "a" if not ran else "c" if replaced else "b"
            tool_calls_out.append({"id": f"c{len(self.requests)}", "name": "gesture",
                                   "arguments": json.dumps({"step": step})})
            return ""
        if self.late:
            said, self.late = self.late, ""
            self.session.add_user(said)
            return "Première réponse."
        return "C'est fait."


def _start(model):
    done.clear(), inside.clear(), release.clear()
    session = TalkSession(write=False)
    model.session = session
    AIService.complete = staticmethod(model)
    STATE.talk_session = session
    return session


def _gemini(session):
    """``(call, answers)``: ``call(id)`` is one function call of the voice model."""
    talk = GeminiLive(session)
    answers: dict = {}

    said: list = []

    class _Conn:
        async def send_client_content(self, turns, turn_complete):
            said.append((turns["parts"][0]["text"], turn_complete))

        async def send_tool_response(self, function_responses):
            for r in function_responses:
                answers[r["id"]] = (r["response"]["output"], r["scheduling"])
    talk._conn = _Conn()
    threading.Thread(target=talk._loop.run_forever, daemon=True).start()

    def call(key):
        talk._handle(types.SimpleNamespace(tool_call=types.SimpleNamespace(function_calls=[
            types.SimpleNamespace(id=key, name="ask_loquivox", args={})])))
    call.talk, call.said = talk, said
    return call, answers


def _openai(session):
    talk = LiveTalk(session, delegation="client")
    talk.SETTLE_FIRST = 0.05
    answers: dict = {}

    def append(kind, content, delegation_id=None):
        if "Already in hand" in content:
            answers[delegation_id] = (content, "SILENT" if kind == "thinking" else kind)
        elif kind == "commentary":
            answers[delegation_id] = (content, "WHEN_IDLE")
    talk._append = append

    def call(key):
        talk._handle(types.SimpleNamespace(
            type="session.delegation.created",
            delegation=types.SimpleNamespace(id=key, target="client")))
    return call, answers


def _duplicate(engine) -> None:
    model = Model()
    session = _start(model)
    session.add_user("fais les deux clics")
    call, answers = engine(session)
    call("one")
    call("two")                              # at once, nothing said in between
    assert inside.wait(5)
    assert _wait(lambda: "two" in answers), "the second call was left without an answer"
    assert answers["two"] == (ALREADY_WORKING, "SILENT"), answers
    assert "one" not in answers, "the running task was cut"
    release.set()
    assert _wait(lambda: "one" in answers)
    assert answers["one"] == ("C'est fait.", "WHEN_IDLE"), answers
    assert done == ["a", "b"], done          # one loop: each gesture once
    assert len(model.requests) == 3, len(model.requests)
    call("three")                            # the loop is free again
    assert _wait(lambda: "three" in answers) and answers["three"][0] != ALREADY_WORKING


def _new_sentence(engine) -> None:
    model = Model()
    session = _start(model)
    session.add_user("fais les deux clics")
    call, answers = engine(session)
    call("one")
    assert inside.wait(5)
    session.add_user("non, le troisième plutôt")
    call("two")
    assert _wait(lambda: "two" in answers) and answers["two"][0] == ALREADY_WORKING
    release.set()
    assert _wait(lambda: "one" in answers)
    assert done == ["a", "c"], done          # the running loop followed, nothing interleaved
    assert "non, le troisième plutôt" in json.dumps(model.requests[1], ensure_ascii=False)


def _late_sentence(engine) -> None:
    model = Model(late="et ferme la fenêtre")
    session = _start(model)
    session.add_user("fais les deux clics")
    release.set()
    call, answers = engine(session)
    call("one")
    assert _wait(lambda: "one" in answers)
    assert answers["one"][0] == "C'est fait.", ("said while the answer was written, then lost", answers)
    assert "et ferme la fenêtre" in json.dumps(model.requests[-1], ensure_ascii=False)
    assert "Première réponse." in json.dumps(model.requests[-1], ensure_ascii=False), "the answer was lost"


def test_gemini_duplicate():
    _duplicate(_gemini)


def test_live_duplicate():
    _duplicate(_openai)


def test_gemini_new_sentence():
    _new_sentence(_gemini)


def test_live_new_sentence():
    _new_sentence(_openai)


def test_gemini_sentence_during_the_answer():
    _late_sentence(_gemini)


def test_live_sentence_during_the_answer():
    _late_sentence(_openai)


def _cancel(talk, key) -> None:
    talk._handle(types.SimpleNamespace(tool_call_cancellation=types.SimpleNamespace(ids=[key])))


def test_gemini_cancelled_call_is_still_said():
    """The user speaks again, the server cancels the running call: not lost."""
    model = Model()
    session = _start(model)
    session.add_user("fais les deux clics")
    call, answers = _gemini(session)
    talk, said = call.talk, call.said
    call("one")
    assert inside.wait(5)
    session.add_user("non, le troisième plutôt")
    call("two")
    assert _wait(lambda: "two" in answers) and answers["two"][1] == "SILENT"
    _cancel(talk, "one")
    release.set()
    assert _wait(lambda: not talk._working)
    assert "one" not in answers, "answered a cancelled call: the server drops that"
    talk._live["user"] = "attends"
    assert not talk.push_result(), "said over the user"
    del talk._live["user"]
    assert talk.push_result(), "the result is never said"
    assert _wait(lambda: said)
    assert "C'est fait." in said[0][0] and said[0][1] is True, said
    assert not talk.push_result() and len(said) == 1, "said twice"


def test_gemini_cancellation_after_the_answer():
    """The cancellation crosses our response on the wire."""
    session = _start(Model())
    session.add_user("fais les deux clics")
    release.set()
    call, answers = _gemini(session)
    call("one")
    assert _wait(lambda: "one" in answers)
    assert not call.talk.push_result()
    _cancel(call.talk, "one")
    assert call.talk.push_result() and _wait(lambda: call.said)
    assert "C'est fait." in call.said[0][0]


def test_a_raising_loop_frees_the_session():
    session = _start(Model())
    session.add_user("x")
    AIService.complete = staticmethod(lambda *a, **k: 1 / 0)
    try:
        session.consult()
    except ZeroDivisionError:
        pass
    AIService.complete = staticmethod(lambda *a, **k: "ok")
    assert session.consult() == "ok"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
