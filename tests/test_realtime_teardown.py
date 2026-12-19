"""
Self-check: an OpenAI Realtime dictation session never outlives its event loop.

    python tests/test_realtime_teardown.py

A fake ``openai`` stands in for the SDK (nothing leaves the machine): its
connection has a pending read and a keepalive task, like the real websocket.
"""
import _hermetic  # noqa: F401  (first: isolates HOME before loquivox)

import asyncio
import gc
import logging
import os
import sys
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

CONNS = []
OPTS = {}


class Conn:
    def __init__(self):
        self.events = None
        self.closed = False
        self.session = types.SimpleNamespace(update=self._noop)
        self.input_audio_buffer = types.SimpleNamespace(append=self._noop,
                                                        commit=self._commit)

    async def _noop(self, **_):
        pass

    async def _commit(self):
        if OPTS.get("answer", True):
            self.events.put_nowait(types.SimpleNamespace(
                type="conversation.item.input_audio_transcription.completed",
                transcript="bonjour"))

    async def __aenter__(self):
        self.loop = asyncio.get_running_loop()
        self.events = asyncio.Queue()
        self.keepalive = asyncio.ensure_future(asyncio.sleep(3600))
        if OPTS.get("hang_connect"):
            await asyncio.sleep(3600)
        return self

    async def __aexit__(self, *_):
        await self.close()

    async def __aiter__(self):
        while True:
            event = await self.events.get()
            if event is None:
                return
            yield event

    async def close(self):
        if OPTS.get("deaf"):  # the server never answers the close handshake
            await asyncio.sleep(3600)
        self.closed = True
        self.keepalive.cancel()
        self.events.put_nowait(None)


class Client:
    def __init__(self):
        self.realtime = types.SimpleNamespace(connect=self._connect)

    def _connect(self, **_):
        CONNS.append(Conn())
        return CONNS[-1]


sys.modules["openai"] = types.SimpleNamespace(AsyncOpenAI=Client)

from loquivox.transcription import openai_realtime_backend as rt  # noqa: E402


class Catch(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def run(name, act, *, semantic=False, within=1.0, **opts):
    OPTS.clear()
    OPTS.update(opts)
    catch, unraisable = Catch(), []
    logging.getLogger("asyncio").addHandler(catch)
    sys.unraisablehook = lambda u: unraisable.append(repr(u.exc_value))
    try:
        session = rt.OpenAIRealtimeSession("gpt-4o-transcribe", "fr", None,
                                           semantic_turns=semantic)
        act(session)
        session._thread.join(within)
        alive = session._thread.is_alive()
        assert not alive, f"{name}: session still running {within}s after the end"
        pending = [t for t in asyncio.all_tasks(session._loop) if not t.done()]
        assert not pending, f"{name}: tasks left pending: {pending}"
        assert session._loop.is_closed(), f"{name}: loop left open"
        assert session._error is None, f"{name}: error {session._error!r}"
        CONNS.clear()
        del session, pending
        gc.collect()
        assert not catch.lines, f"{name}: asyncio logged {catch.lines}"
        assert not unraisable, f"{name}: unraisable {unraisable}"
    finally:
        logging.getLogger("asyncio").removeHandler(catch)
        sys.unraisablehook = sys.__unraisablehook__
    print(f"ok  {name}")


def finished(session):
    assert session.finish(timeout=2.0) == "bonjour"


def semantic_finished(session):
    session._segments.append("bonjour")
    session._turn_ended = True  # closed by the server's VAD: nothing to commit
    assert session.finish(timeout=2.0) == "bonjour"


def unanswered(session):
    try:  # no final transcript: raise (batch fallback), never a partial
        session.finish(timeout=0.2)
    except rt.BackendUnavailable:
        return
    raise AssertionError("finish() returned without a final transcript")


def cancelled(session):
    session.close()
    session.close()  # safe to call twice


if __name__ == "__main__":
    run("dictation finished", finished)
    run("dictation cancelled", cancelled)
    run("talk turn (semantic VAD) finished", semantic_finished, semantic=True)
    run("no transcript before the timeout", unanswered, answer=False)
    # The backstop, shortened: a close handshake nobody answers is cancelled.
    rt.CLOSE_TIMEOUT = 0.3
    real_close = Conn.close

    async def deaf_once(self):
        # First close (ours) hangs; the one __aexit__ makes on the way out returns.
        if not getattr(self, "tried", False):
            self.tried = True
            await asyncio.sleep(3600)
        OPTS["deaf"] = False
        await real_close(self)

    Conn.close = deaf_once
    run("close handshake never answered", cancelled, within=7.0)
    Conn.close = real_close
    # Connect too slow: the constructor gives up and leaves no thread behind.
    OPTS.clear()
    OPTS["hang_connect"] = True
    rt.CONNECT_TIMEOUT = 0.2
    before = rt.threading.active_count()
    try:
        rt.OpenAIRealtimeSession("gpt-4o-transcribe", "fr", None)
        raise AssertionError("a connect timeout must raise")
    except rt.BackendUnavailable:
        pass
    deadline = time.monotonic() + 2.0
    while rt.threading.active_count() > before and time.monotonic() < deadline:
        time.sleep(0.02)
    assert rt.threading.active_count() == before, "connect timeout: thread left running"
    print("ok  connect timed out")
    print("realtime teardown: all good")
