"""
OpenAI Realtime streaming backend → real-time transcription.

The OpenAI Realtime SDK is async (``AsyncOpenAI().realtime.connect``), so the
session runs an asyncio event loop in a dedicated thread. Captured audio is
handed across via ``asyncio.run_coroutine_threadsafe``; transcription deltas
arrive as ``conversation.item.input_audio_transcription.delta`` events and the
final text as ``...transcription.completed``.

OpenAI Realtime audio is 24 kHz mono PCM16 → ``stream_sample_rate = 24000`` so
capture matches the wire format with no resampling.

Two modes of turn detection:
  - push-to-talk (default, every mode but talk): ``turn_detection: null`` — the
    buffer is committed by hand when the key is released, one segment, one
    transcript.
  - ``semantic_turns=True`` (talk mode): ``turn_detection: semantic_vad`` — the
    server decides when the speaker has finished from what they actually said,
    chunks the audio itself and emits one transcript per chunk. ``turn_ended``
    then carries that decision to the talk loop, and the chunks are joined.

Optional dependency (``pip install -e '.[openai]'``) and ``OPENAI_API_KEY`` in
the environment. Missing either → ``is_available()`` False → offline fallback.
Batch ``transcribe`` raises so a stream failure lands on the offline fallback.
"""
from __future__ import annotations

import asyncio
import base64
import os
import threading
import time
from typing import List, Optional

import numpy as np

from .base import BackendUnavailable, TranscriptionBackend
from .streaming import (PartialCallback, StreamingSession, finish_timeout,
                        float32_to_pcm16)

#: how long a closing handshake may take before the session task is cancelled
CLOSE_TIMEOUT = 5.0
#: how long opening the session may take
CONNECT_TIMEOUT = 10.0


class OpenAIRealtimeSession(StreamingSession):
    """A single OpenAI Realtime transcription session (async loop in a thread)."""

    def __init__(self, model: str, language: str, on_partial: Optional[PartialCallback],
                 *, semantic_turns: bool = False, eagerness: str = "auto") -> None:
        self._model = model
        self._language = language
        self._on_partial = on_partial
        self._semantic = bool(semantic_turns) and self._supports_turn_detection(model)
        self._eagerness = (eagerness or "auto").strip().lower()
        self._segments: List[str] = []
        self._turn_ended = False
        self._interim = ""
        self._final = ""
        self._completed = False   # push-to-talk: the final transcript arrived
        self._samples = 0         # audio handed to us, to size the final wait
        # Semantic turns: what the server still owes us.
        self._speaking = False    # a phrase is open (not committed yet)
        self._pending = 0         # committed phrases awaiting their transcript
        self._stopped: set = set()  # phrases the server's VAD closed itself
        self._flushing = False    # finish() committed the tail by hand
        self._flushed = False     # ... and the server has answered that commit
        self._error: Optional[Exception] = None
        self._ready = threading.Event()
        self._finished = threading.Event()
        self._loop = asyncio.new_event_loop()
        self._conn = None
        self._stop = False
        self._task = self._loop.create_task(self._session())
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        # Wait until the session is configured (or failed) before feeding audio.
        ready = self._ready.wait(timeout=CONNECT_TIMEOUT)
        if self._error:
            raise BackendUnavailable(f"OpenAI Realtime connect failed: {self._error}")
        if not ready:
            # feed() would drop everything said until the connection is up: give
            # up on the live session, the buffered audio is transcribed instead.
            self.close()
            raise BackendUnavailable(
                f"OpenAI Realtime connect timed out after {CONNECT_TIMEOUT:.0f}s")

    @staticmethod
    def _supports_turn_detection(model: str) -> bool:
        """
        False for the models the API rejects any turn_detection config on — it
        must be omitted or null there.

        These are exactly the models that transcribe *while* you speak: the
        4o family only emits its deltas once the buffer is committed, so a
        server-closed turn and a live transcript are mutually exclusive. Talk
        mode covers the gap with the local detector.
        """
        name = (model or "").lower()
        if "whisper" in name or "live" in name:
            print(f"ℹ️  {model} takes no server-side turn detection — "
                  "talk mode will use the local detector")
            return False
        return True

    @property
    def semantic_turns(self) -> bool:
        """True when the server is the one closing turns (semantic VAD)."""
        return self._semantic

    @property
    def turn_ended(self) -> bool:
        """True once the server's semantic VAD has closed the current turn."""
        return self._turn_ended

    def _turn_detection(self) -> Optional[dict]:
        """The session's ``turn_detection`` config: None = push-to-talk."""
        if not self._semantic:
            return None
        detection = {"type": "semantic_vad"}
        if self._eagerness and self._eagerness != "auto":
            detection["eagerness"] = self._eagerness
        return detection

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            self._ready.set()  # close() gave up on the session, on purpose
        except Exception as e:
            # A teardown error after close() is not a transcription failure.
            if not self._stop:
                self._error = e
            self._ready.set()
        finally:
            self._finished.set()
            try:
                self._drain()
            finally:
                self._loop.close()

    def _drain(self) -> None:
        """
        End whatever the session left behind before its loop goes: stray tasks
        (appends in flight, websocket keepalive) and the event iterator a
        ``break`` leaves suspended. Anything still pending at ``loop.close()``
        surfaces much later, when collected, as "Event loop is closed".
        """
        while True:
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            tasks = asyncio.all_tasks(self._loop)
            if not tasks:
                return
            for task in tasks:
                task.cancel()
            self._loop.run_until_complete(
                asyncio.gather(*tasks, return_exceptions=True))

    async def _session(self) -> None:
        from openai import AsyncOpenAI

        client = AsyncOpenAI()
        transcription: dict = {"model": self._model}
        if self._language:
            transcription["language"] = self._language
        try:
            # A transcription-only session connects with intent=transcription
            # (NOT a realtime model — passing gpt-4o-transcribe to connect is
            # rejected as invalid_model). The transcription model goes in the
            # session config below.
            async with client.realtime.connect(
                extra_query={"intent": "transcription"}
            ) as conn:
                self._conn = conn
                # GA Realtime transcription-session shape (openai>=2): audio
                # config is nested under audio.input; format is 24 kHz PCM.
                await conn.session.update(session={
                    "type": "transcription",
                    "audio": {
                        "input": {
                            "format": {"type": "audio/pcm", "rate": 24000},
                            "transcription": transcription,
                            # None = push-to-talk (commit by hand); semantic_vad
                            # = the server closes turns itself, for talk mode.
                            "turn_detection": self._turn_detection(),
                        }
                    },
                })
                self._ready.set()
                async for event in conn:
                    if self._handle_event(event):
                        # Release finish() here, not after the `async with`
                        # exits: the websocket close handshake takes ~2s more,
                        # and the transcript is already in hand.
                        self._finished.set()
                        break
        except Exception as e:
            if not self._stop:
                self._error = e
            self._ready.set()

    def _handle_event(self, event) -> bool:
        """Return True to stop the event loop (transcription complete)."""
        etype = getattr(event, "type", "")
        if etype.endswith("input_audio_buffer.speech_started"):
            self._turn_ended = False  # a new phrase began — the last turn is history
            self._speaking = True
        elif etype.endswith("input_audio_buffer.speech_stopped"):
            self._turn_ended = True   # the semantic VAD closed this phrase
            self._stopped.add(getattr(event, "item_id", None))
        elif etype.endswith("input_audio_buffer.committed"):
            self._speaking = False
            self._pending += 1
            # A commit the VAD did not announce is the one finish() sent.
            if self._flushing and getattr(event, "item_id", None) not in self._stopped:
                self._flushed = True
        elif etype.endswith("input_audio_transcription.delta"):
            self._interim += getattr(event, "delta", "") or ""
            if self._on_partial:
                self._on_partial(self._interim.strip())
        elif etype.endswith("input_audio_transcription.completed"):
            final = (getattr(event, "transcript", "") or self._interim).strip()
            if self._semantic:
                # One transcript per chunk: keep collecting, the session stays
                # open until the talk loop finishes the turn.
                if final:
                    self._segments.append(final)
                self._interim = ""
                self._pending = max(0, self._pending - 1)
                return False
            self._final = final
            self._completed = True
            return True
        elif etype.endswith("input_audio_transcription.failed") or etype == "error":
            code = getattr(getattr(event, "error", None), "code", "")
            if self._flushing and code == "input_audio_buffer_commit_empty":
                self._flushed = True  # nothing was left to commit
                return False
            self._error = RuntimeError(getattr(event, "error", etype))
            return True
        return False

    def _submit(self, coro) -> None:
        if self._loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop)

    def feed(self, audio: np.ndarray) -> None:
        self._samples += len(audio)
        if self._conn is None or self._error or self._stop:
            return
        b64 = base64.b64encode(float32_to_pcm16(audio)).decode("ascii")
        self._submit(self._conn.input_audio_buffer.append(audio=b64))

    async def _commit(self) -> None:
        await self._conn.input_audio_buffer.commit()

    def finish(self, timeout: Optional[float] = None) -> Optional[str]:
        if self._error:
            raise BackendUnavailable(f"OpenAI Realtime error: {self._error}")
        seconds = self._samples / OpenAIRealtimeBackend.stream_sample_rate
        if timeout is None:
            timeout = finish_timeout(seconds)
        if self._semantic:
            # A turn the server's VAD closed is already committed. Ended any
            # other way (key, time limit), the tail is still open on the server,
            # or still on its way there: commit it by hand.
            if not self._turn_ended and self._conn is not None:
                self._flushing = True
                self._submit(self._commit())
            complete = self._await_segment(timeout)
            text = " ".join(self._segments).strip()
        else:
            if self._conn is not None:
                self._submit(self._commit())
            # Wait for the .completed event (which ends the loop) or timeout.
            self._finished.wait(timeout)
            complete = self._completed
            text = self._final.strip()
        # Read before close(): stopping the loop can raise in the session
        # thread, and that late error must not shadow a good transcript.
        error = self._error
        self.close()
        if error:
            raise BackendUnavailable(f"OpenAI Realtime error: {error}")
        if not complete:
            # What came in so far (_interim) is a truncated text: never typed.
            raise BackendUnavailable(
                f"OpenAI Realtime: no final transcript within {timeout:.0f}s "
                f"for {seconds:.1f}s of audio")
        return text or None

    def _await_segment(self, timeout: float, grace: float = 0.4) -> bool:
        """
        Wait until the server owes nothing more for this turn, then a short
        ``grace`` in case the semantic VAD split it and another chunk follows.
        False if that did not happen within ``timeout``.
        """
        deadline = time.monotonic() + timeout
        settled: Optional[float] = None
        while time.monotonic() < deadline and not self._error:
            done = (not self._speaking and not self._pending
                    and (self._flushed or not self._flushing))
            if not done:
                settled = None
            elif settled is None:
                settled = time.monotonic() + grace
            elif time.monotonic() >= settled:
                return True
            if self._finished.is_set():
                return done
            time.sleep(0.05)
        return False

    def close(self) -> None:
        """
        End the session without waiting for it.

        Closing the connection is what releases the pending read: a cancelled
        dictation, or a talk turn the server never "completes", would otherwise
        listen for ever. The handshake takes ~2s that nothing waits for, so it
        runs on the session's own thread.
        """
        already, self._stop = self._stop, True
        # ``_finished``: the session is leaving ``async with`` on its own.
        if already or self._finished.is_set() or self._loop.is_closed():
            return
        coro = self._shutdown()
        try:
            asyncio.run_coroutine_threadsafe(coro, self._loop)
        except RuntimeError:  # the session ended on its own just now
            coro.close()

    async def _shutdown(self) -> None:
        """Close the connection; cancel the session if that does not end it."""
        if self._conn is not None:
            closing = asyncio.ensure_future(self._conn.close())
            await asyncio.wait({self._task}, timeout=CLOSE_TIMEOUT)
            closing.cancel()
        self._task.cancel()  # no-op once the session is over


class OpenAIRealtimeBackend(TranscriptionBackend):
    """Streaming live transcription via the OpenAI Realtime API."""

    name = "openai_realtime"
    supports_streaming = True
    stream_sample_rate = 24000  # OpenAI Realtime input is 24 kHz PCM16 mono

    def __init__(self, model: str, eagerness: str = "auto") -> None:
        self._model = model
        self._eagerness = eagerness

    def is_available(self) -> bool:
        if not os.environ.get("OPENAI_API_KEY"):
            return False
        try:
            import openai  # noqa: F401
        except ImportError:
            return False
        return True

    def start_stream(self, sample_rate: int, language: str,
                     on_partial: PartialCallback,
                     *, semantic_turns: bool = False) -> StreamingSession:
        try:
            import openai  # noqa: F401
        except ImportError as e:
            raise BackendUnavailable(
                "openai not installed — run pip install -e '.[openai]'"
            ) from e
        return OpenAIRealtimeSession(self._model, language, on_partial,
                                     semantic_turns=semantic_turns,
                                     eagerness=self._eagerness)

    def transcribe(self, audio: np.ndarray, sample_rate: int, language: str) -> Optional[str]:
        # Streaming-only here: force the dispatcher's offline batch fallback.
        raise BackendUnavailable("openai_realtime is streaming-only; use start_stream")
