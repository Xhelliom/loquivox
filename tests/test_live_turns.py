"""
One spoken reply is one assistant turn on the Live engine, even when its
transcript deltas leave longer gaps than ``TALK_LIVE_TURN_GAP`` while the audio
is still going. Replays the gaps measured on gpt-live-1 / 1.1 against a fake
clock.

No microphone, no sound card, no GTK, no network:

    python tests/test_live_turns.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import base64
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

import loquivox.managers.chat as chat  # noqa: E402
from loquivox.services import live_audio, live_talk  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402

chat.ChatManager.add_message = staticmethod(lambda *a, **k: None)
chat.ChatManager.stream = staticmethod(lambda *a, **k: None)

#: transcript-delta gaps inside one reply, as measured (the last two split it)
GAPS = (1.04, 1.16, 1.22, 1.25, 1.41, 1.44, 1.58, 1.69)
SPEECH = base64.b64encode(np.full(2400, 8000, np.int16).tobytes()).decode()
SILENCE = base64.b64encode(bytes(4800)).decode()


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


clock = Clock()
live_talk.time = live_audio.time = clock


def replay(talk, seconds, *, speaking, words=(), role="output"):
    """``seconds`` of server frames (100 ms), played and ticked as in a session."""
    due = sorted(words)
    start, buf = clock.now, bytearray(4800)
    for i in range(round(seconds * 10)):
        clock.now = start + i / 10
        talk._handle(SimpleNamespace(type="session.output_audio.delta",
                                     delta=SPEECH if speaking(i / 10) else SILENCE))
        while due and due[0] <= i / 10 + 1e-9:
            due.pop(0)
            talk._handle(SimpleNamespace(type=f"session.{role}_transcript.delta",
                                         delta=" mot"))
        talk._on_play(buf, 2400, None, None)
        talk.tick()
    clock.now = start + seconds


def assistant_turns(talk):
    return [t for t in talk._session.turns if t["role"] == "assistant"]


def test_a_reply_with_slow_transcript_deltas_is_one_turn():
    talk = live_talk.LiveTalk(TalkSession(write=False))
    words = [0.0]
    for gap in GAPS:
        words.append(words[-1] + gap)
    end = words[-1] + 0.5
    # the audio pauses 0.8 s (the longest measured on 1.1) inside the longest gap
    pause = (words[-2] + 0.4, words[-2] + 1.2)
    replay(talk, end, words=words,
           speaking=lambda t: not pause[0] <= t < pause[1])
    replay(talk, 5.0, speaking=lambda t: False)
    turns = assistant_turns(talk)
    assert len(turns) == 1, [t["content"] for t in turns]
    assert turns[0]["content"].split() == ["mot"] * len(words)
    print("✓ one reply, transcript gaps up to 1.69 s: one assistant turn")


def test_two_replies_stay_two_turns():
    talk = live_talk.LiveTalk(TalkSession(write=False))
    for _i in range(2):
        replay(talk, 2.0, words=[0.0, 1.0], speaking=lambda t: True)
        replay(talk, 3.0, speaking=lambda t: False)
    assert len(assistant_turns(talk)) == 2, talk._session.turns
    print("✓ two replies apart stay two turns, each closed without a flush")


def test_the_user_turn_does_not_wait_for_the_reply_audio():
    talk = live_talk.LiveTalk(TalkSession(write=False))
    replay(talk, 3.0, words=[0.0], role="input", speaking=lambda t: True)
    assert talk._session.user_turns == 1, talk._session.turns
    print("✓ the user's turn still closes on its own gap while audio plays")


if __name__ == "__main__":
    test_a_reply_with_slow_transcript_deltas_is_one_turn()
    test_two_replies_stay_two_turns()
    test_the_user_turn_does_not_wait_for_the_reply_audio()
