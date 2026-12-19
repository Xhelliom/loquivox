"""A live session never hands back a partial text: fake server, absent or late
final transcript, slow connection → BackendUnavailable → fallback on all the audio.

    python tests/test_stream_timeout.py
"""
import _hermetic  # noqa: F401  (first: isolates HOME)

import asyncio
import contextlib
import io
import os
import sys
import threading
import time
import types
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import numpy as np  # noqa: E402

from loquivox.transcription import deepgram_backend, openai_realtime_backend as rt  # noqa: E402
from loquivox.transcription.base import BackendUnavailable  # noqa: E402
from loquivox.transcription.dispatcher import TranscriptionDispatcher  # noqa: E402
from loquivox.transcription.streaming import finish_timeout  # noqa: E402

AUDIO = np.zeros(24000, "float32")
P = "conversation.item.input_audio_transcription."
B = "input_audio_buffer."


def delta(text):
    return NS(type=P + "delta", delta=text)


def completed(text):
    return NS(type=P + "completed", transcript=text)


def committed(item):
    return NS(type=B + "committed", item_id=item)


class Conn:
    """A server: ``on_commit`` = [(delay, event)] sent back after a commit."""

    def __init__(self, on_commit=(), on_open=(), slow=0.0):
        self.on_commit, self.on_open, self.slow = on_commit, on_open, slow
        self.commits = 0
        self.session = NS(update=self._update)
        self.input_audio_buffer = NS(append=self._append, commit=self._commit)

    async def __aenter__(self):
        await asyncio.sleep(self.slow)
        self.events = asyncio.Queue()
        return self

    async def __aexit__(self, *a):
        pass

    async def _update(self, **kw):
        for event in self.on_open:
            self.events.put_nowait(event)

    async def _append(self, **kw):
        pass

    async def _commit(self):
        self.commits += 1
        loop = asyncio.get_running_loop()
        for delay, event in self.on_commit:
            loop.call_later(delay, self.events.put_nowait, event)

    async def close(self):
        self.events.put_nowait(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.events.get()
        if event is None:
            raise StopAsyncIteration
        return event


def session(conn, semantic=False):
    fake = types.ModuleType("openai")
    fake.AsyncOpenAI = lambda: NS(realtime=NS(connect=lambda **kw: conn))
    sys.modules["openai"] = fake
    s = rt.OpenAIRealtimeSession("gpt-4o-transcribe", "fr", None,
                                 semantic_turns=semantic)
    s.feed(AUDIO)
    time.sleep(0.1)  # let the opening events land
    return s


def refused(call):
    try:
        text = call()
    except BackendUnavailable as e:
        return str(e)
    raise AssertionError(f"texte partiel rendu : {text!r}")


def test_push_to_talk():
    assert "no final" in refused(lambda: session(Conn([(0, delta("Bonjour"))])).finish(0.4))
    def late():
        return Conn([(0, delta("Bon")), (1.0, completed("Bonjour à tous"))])

    assert "no final" in refused(lambda: session(late()).finish(0.4))
    assert session(late()).finish(3) == "Bonjour à tous"


def test_semantic():
    started = NS(type=B + "speech_started", item_id="a")
    stopped = NS(type=B + "speech_stopped", item_id="a")
    first = [started, stopped, committed("a"), completed("Un.")]

    def by_key(*on_commit):
        conn = Conn(on_commit, on_open=first)
        s = session(conn, True)
        s._turn_ended = False  # ended by key, on a phrase not heard of yet
        return conn, s

    # the tail is committed by hand, its transcript never comes
    conn, s = by_key((0, committed("b")))
    assert "no final" in refused(lambda: s.finish(0.8))
    assert conn.commits == 1
    # nor does the server even answer the commit (still uploading)
    assert "no final" in refused(lambda: by_key()[1].finish(0.8))
    s = by_key((0, committed("b")), (0.6, completed("Deux.")))[1]
    assert s.finish(3) == "Un. Deux."
    empty = NS(type="error", error=NS(code="input_audio_buffer_commit_empty"))
    assert by_key((0, empty))[1].finish(3) == "Un."
    # closed by the server's VAD: no commit, but its transcript is still waited for
    conn = Conn(on_open=[started, stopped, committed("a"), delta("Un")])
    assert "no final" in refused(lambda: session(conn, True).finish(0.8))
    assert conn.commits == 0


def test_slow_connection():
    rt.CONNECT_TIMEOUT = 0.3
    assert "connect timed out" in refused(lambda: session(Conn(slow=2)))
    rt.CONNECT_TIMEOUT = 10.0


def test_deepgram():
    events = types.ModuleType("deepgram.core.events")
    events.EventType = NS(MESSAGE="message", ERROR="error")
    sys.modules.update({"deepgram": types.ModuleType("deepgram"),
                        "deepgram.core": types.ModuleType("deepgram.core"),
                        "deepgram.core.events": events})

    def result(text):
        return NS(is_final=True, channel=NS(alternatives=[NS(transcript=text)]))

    def make(delay):
        closed, handlers = threading.Event(), {}

        def listen():
            handlers["message"](result("Un."))
            closed.wait()
            time.sleep(delay)
            handlers["message"](result("Deux."))

        conn = NS(on=handlers.__setitem__, start_listening=listen,
                  send_media=lambda b: None, send_finalize=lambda: None,
                  send_close_stream=closed.set)
        client = NS(listen=NS(v1=NS(connect=lambda **kw: contextlib.nullcontext(conn))))
        s = deepgram_backend.DeepgramSession(client, "nova-3", "fr", 16000, None)
        s.feed(AUDIO)
        return s

    assert "no final" in refused(lambda: make(2.0).finish(0.3))
    assert make(0.1).finish(3) == "Un. Deux."


def test_fallback_and_log():
    heard = []
    d = TranscriptionDispatcher.__new__(TranscriptionDispatcher)
    d.language = "fr"
    d.fallback = NS(name="local", is_available=lambda: True,
                    transcribe=lambda a, r, l: heard.append(len(a)) or "tout l'audio")
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        s = session(Conn([(0, delta("tout"))]))
        finish = s.finish
        s.finish = lambda: finish(0.3)
        assert d.finish_stream(s, AUDIO, 24000) == "tout l'audio"
    assert heard == [len(AUDIO)]
    assert "no final transcript within" in log.getvalue(), log.getvalue()


def test_wait_grows_with_the_dictation():
    assert finish_timeout(1) < finish_timeout(30) <= finish_timeout(600) == 60


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("ok")
