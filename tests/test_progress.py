"""
What is said while a task runs, through the real Live engines, offline: no
session, no sound card.

    PYTHONPATH=src python tests/test_progress.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401

import asyncio
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

import loquivox.managers.chat as chat_module  # noqa: E402
from loquivox.services import interrupt, progress  # noqa: E402
from loquivox.services.consent import verdict  # noqa: E402
from loquivox.services.gemini_live import CONSULT_TOOL, GeminiLive  # noqa: E402
from loquivox.services.live_talk import LiveTalk  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402

bubble: list = []
chat_module.ChatManager.add_message = staticmethod(lambda role, text="", **k: bubble.append((role, text)))
chat_module.ChatManager.stream = staticmethod(lambda role, text: None)

sent: list = []


class Conn:
    async def send_tool_response(self, function_responses):
        sent.extend(function_responses)

    async def send_realtime_input(self, **kw):
        pass


def until(pred):
    end = time.monotonic() + 3
    while not pred():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def msg(**content):
    return NS(server_content=NS(**content))


def spoken(text):
    return msg(output_transcription=NS(text=text))


def engine():
    """A Gemini session with a consult call whose task runs until ``release`` is set."""
    session = TalkSession(write=False)
    talk = GeminiLive(session)
    talk._conn, talk._delegation = Conn(), "consult"
    release = threading.Event()

    def task(answer=None):
        progress.step("Je clique dans Fichiers.")
        release.wait(5)
        return "C'est prêt."

    session._consult_once = task
    threading.Thread(target=talk._loop.run_forever, daemon=True).start()
    sent.clear()
    call = threading.Thread(target=talk._call, args=(NS(id="c1", name=CONSULT_TOOL, args={}),), daemon=True)
    call.start()
    until(lambda: session.narrator is not None and session.narrator._step)
    return session, talk, release, call


def later(session, seconds):
    """Make the running task that much older."""
    n = session.narrator
    n._not_before -= seconds


# -- a task over in a few seconds says nothing but its result
session, talk, release, call = engine()
assert not talk.push_progress() and not sent
release.set()
call.join(5)
until(lambda: sent)
assert [r.get("will_continue") for r in sent] == [None] and sent[0]["scheduling"] == "WHEN_IDLE"
assert not talk.push_progress(), "something was said after the result"
print("✓ a short task: its result, nothing else")

# -- a long one: a note on the same call, which goes on; nothing after the result
session, talk, release, call = engine()
later(session, progress.FIRST_AFTER)
assert talk.push_progress()
until(lambda: sent)
note = sent[0]
assert note["id"] == "c1" and note["will_continue"] is True and note["scheduling"] == "WHEN_IDLE"
assert "Je clique dans Fichiers." in note["response"]["output"] and "NOT a result" in note["response"]["output"]
progress.step("J’écris dans Fichiers.")
assert not talk.push_progress(), "two sentences too close"
later(session, progress.EVERY)
assert talk.push_progress()
progress.step("Je clique dans Zen.")
release.set()
call.join(5)
until(lambda: len(sent) == 3)
assert sent[-1].get("will_continue") is None and sent[-1]["response"]["output"] == "C'est prêt."
assert not talk.push_progress(), "a stale note was kept for after the result"
print("✓ a long task: notes on the pending call, then the result, the last note dropped")

# -- the user keeps the floor
session, talk, release, call = engine()
later(session, progress.FIRST_AFTER)
talk._handle(msg(input_transcription=NS(text="attends")))
assert not talk.push_progress(), "spoken over the user"
talk._close_turn("user")
assert not talk.push_progress() and session.narrator._step == "", "the note outlived what the user said"
progress.step("J’écris dans Fichiers.")
later(session, 60)
talk._speaking = True               # a reply is playing
assert not talk.push_progress()
talk._speaking = False
assert talk.push_progress()
# …and cuts the note being said: the server's « interrupted » empties the speakers
talk._handle(msg(model_turn=NS(parts=[NS(inline_data=NS(data=b"\x00\x40" * 1200))])))
talk._handle(spoken("J’écris dans"))
assert talk._audible == 1
talk._handle(msg(interrupted=True))
assert talk._audible == 0 and not talk._chunks and talk._comment == 0
release.set()
call.join(5)
print("✓ the user's voice silences the commentary, being said or about to be")

# -- the companion's own voice is neither a stop, nor a yes, nor the question of a held action
halts: list = []
interrupt.subscribe(lambda kind, why: halts.append(kind) if kind == "stop" else None)
for phrase in ("Je clique sur « Stop » dans Fichiers.", "Je m’en occupe.", "J’ouvre Fichiers.",
               "Je clique sur « Oui » dans Fichiers."):
    assert not interrupt.is_halt(phrase) and verdict(phrase) == "other", phrase
session, talk, release, call = engine()
later(session, progress.FIRST_AFTER)
assert talk.push_progress()
# held back from the microphone while it plays: zeros, so the server never hears it
talk._speaking = talk._playing = True
out = talk._mic_chunks(np.full(480, 0.3, dtype=np.float32))
assert len(out) == 1 and not out[0].any(), "the commentary reached the model's ear"
talk._speaking = talk._playing = False
ran: list = []
session.desks.consent.spoken = True
# an action is held while the note is being said: the note is not its question
talk._handle(spoken("Je clique"))
held = session.desks.consent.act("t", lambda: ran.append(1) or "ok", phrase="effacer", doubt="vague",
                                 policy="always", frame=str, args={}, key="k")
talk._handle(spoken(" dans Fichiers."))
talk._handle(msg(turn_complete=True))
assert session.desks.consent.awaiting and not session.desks.consent._held.asked, "a note counted as the question"
assert not talk.push_progress(), "commented while a question waits"
session.add_user("oui")
assert not ran, "a yes to a question never asked ran the action"
assert not halts
assert not any("Je clique" in t["content"] for t in session.turns), "a note was kept as a turn"
assert ("assistant", "Je clique dans Fichiers.") in bubble
release.set()
call.join(5)
print("✓ its own voice: no halt, no yes, no question asked, no turn")

# -- a second call starts nothing and does not take the notes over
session, talk, release, call = engine()
talk._call(NS(id="c2", name=CONSULT_TOOL, args={}))
assert talk._task_call == "c1"
later(session, progress.FIRST_AFTER)
talk._on_cancellation(["c1"])
assert not talk.push_progress(), "a note to a call the server dropped"
release.set()
call.join(5)
print("✓ only the running call, while the server holds it")

# -- the model calling again on hearing a note, the task over: nothing runs a second time
session, talk, release, call = engine()
later(session, progress.FIRST_AFTER)
assert talk.push_progress()
release.set()
call.join(5)
ran_again: list = []
session._consult_once = lambda answer=None: ran_again.append(1) or "encore"
talk._comment = 2                       # the note is still being said
talk._handle(NS(tool_call=NS(function_calls=[NS(id="c3", name=CONSULT_TOOL, args={})])))
until(lambda: any(r["id"] == "c3" for r in sent))
assert not ran_again and [r["scheduling"] for r in sent if r["id"] == "c3"] == ["SILENT"]
print("✓ a call made on hearing a note starts nothing")

# -- gpt-live-1, client delegation: commentary on the delegation
appended: list = []
session = TalkSession(write=False)
talk = LiveTalk(session)
talk._conn = object()
talk._append = lambda kind, content, delegation_id=None: appended.append((kind, content, delegation_id))
talk._settle = lambda **k: None
release = threading.Event()


def task(answer=None):
    progress.step("Je clique dans Fichiers.")
    release.wait(5)
    return "C'est prêt."


session._consult_once = task
call = threading.Thread(target=talk._consult, args=("d1",), daemon=True)
call.start()
until(lambda: session.narrator is not None and session.narrator._step)
later(session, progress.FIRST_AFTER)
assert talk.push_progress()
release.set()
call.join(5)
assert appended[0][0] == "commentary" and appended[0][2] == "d1" and "Je clique" in appended[0][1], appended
assert appended[-1][1] == "C'est prêt." and not talk.push_progress()
print("✓ gpt-live-1: commentary on the delegation, then its result")
