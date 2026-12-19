"""
Deepgram live streaming backend → real-time transcription.

Uses the Deepgram Python SDK's synchronous WebSocket (``client.listen.v1``).
The connection's context manager is owned by a dedicated worker thread that
pulls captured audio from a queue and pushes it with ``send_media``; interim and
final results arrive via the MESSAGE event callback.

Optional dependency (``pip install -e '.[deepgram]'``) and ``DEEPGRAM_API_KEY``
in the environment. When either is missing, ``is_available()`` is False and the
dispatcher transparently uses the offline fallback.

Batch transcription is intentionally unsupported here (``transcribe`` raises),
so if the live stream fails the dispatcher's batch chain skips straight to the
offline fallback.
"""
from __future__ import annotations

import os
import queue
import threading
from typing import Optional

import numpy as np

from .base import BackendUnavailable, TranscriptionBackend
from .streaming import (PartialCallback, StreamingSession, finish_timeout,
                        float32_to_pcm16)

_FINISH = object()  # sentinel queued by finish() to end the send loop


class DeepgramSession(StreamingSession):
    """A single live Deepgram WebSocket transcription session."""

    def __init__(self, client, model: str, language: str, sample_rate: int,
                 on_partial: Optional[PartialCallback],
                 keyterms: Optional[list] = None) -> None:
        self._queue: "queue.Queue" = queue.Queue()
        self._on_partial = on_partial
        self._finals: list[str] = []
        self._interim = ""
        self._error: Optional[Exception] = None
        self._done = threading.Event()
        self._complete = False  # the server flushed everything and closed
        self._rate = sample_rate
        self._samples = 0
        self._timeout = finish_timeout(0)
        self._thread = threading.Thread(
            target=self._run, args=(client, model, language, sample_rate, keyterms),
            daemon=True,
        )
        self._thread.start()

    def _run(self, client, model: str, language: str, sample_rate: int,
             keyterms: Optional[list]) -> None:
        try:
            from deepgram.core.events import EventType

            opts: dict = {
                "model": model,
                "encoding": "linear16",
                "sample_rate": sample_rate,
                "interim_results": True,
                "punctuate": True,
                # Without a language, Deepgram defaults to English and will
                # mis-transcribe other languages — use multilingual autodetect
                # (nova-3) so e.g. French stays French. A forced language wins.
                "language": language or "multi",
            }
            if keyterms:
                # Keyterm prompting: boosts rare words the model would otherwise
                # drop. nova-3 only (nova-2 and older reject it); supported on
                # language=multi since Nov 2025, up to 500 tokens.
                opts["keyterm"] = keyterms

            with client.listen.v1.connect(**opts) as conn:
                conn.on(EventType.MESSAGE, self._on_message)
                conn.on(EventType.ERROR, self._on_error)
                # start_listening() BLOCKS — it runs the receive loop. Run it in
                # its own thread so we can send audio concurrently; otherwise no
                # audio is ever sent and Deepgram closes with a 1011 timeout.
                listener = threading.Thread(target=conn.start_listening, daemon=True)
                listener.start()
                while True:
                    item = self._queue.get()
                    if item is _FINISH:
                        try:
                            # Flush any buffered audio into a final result, then
                            # signal end-of-stream.
                            conn.send_finalize()
                            conn.send_close_stream()
                        except Exception as e:
                            self._error = e
                        break
                    try:
                        conn.send_media(item)
                    except Exception as e:
                        self._error = e
                        break
                # Let final transcripts arrive before the context closes the socket.
                listener.join(timeout=self._timeout)
                # The server closes the socket once every result is out.
                self._complete = not listener.is_alive()
        except Exception as e:
            self._error = e
        finally:
            self._done.set()

    def _on_message(self, message) -> None:
        text, is_final = _extract_transcript(message)
        if not text:
            return
        if is_final:
            self._finals.append(text)
            self._interim = ""
        else:
            self._interim = text
        if self._on_partial:
            self._on_partial(self._best_text())

    def _on_error(self, error) -> None:
        self._error = error if isinstance(error, Exception) else RuntimeError(str(error))

    def _best_text(self) -> str:
        return " ".join([*self._finals, self._interim]).strip()

    def feed(self, audio: np.ndarray) -> None:
        self._samples += len(audio)
        self._queue.put(float32_to_pcm16(audio))

    def finish(self, timeout: Optional[float] = None) -> Optional[str]:
        seconds = self._samples / self._rate
        self._timeout = finish_timeout(seconds) if timeout is None else timeout
        self._queue.put(_FINISH)
        self._done.wait(self._timeout + 0.5)
        if self._error:
            raise BackendUnavailable(f"Deepgram stream error: {self._error}")
        if not self._complete:
            raise BackendUnavailable(
                f"Deepgram: no final transcript within {self._timeout:.0f}s "
                f"for {seconds:.1f}s of audio")
        return " ".join(self._finals).strip() or None

    def close(self) -> None:
        if not self._done.is_set():
            self._queue.put(_FINISH)


def _extract_transcript(message) -> tuple[str, bool]:
    """Pull (transcript, is_final) out of a Deepgram results message, defensively."""
    try:
        alt = message.channel.alternatives[0]
        text = getattr(alt, "transcript", "") or ""
    except Exception:
        return "", False
    is_final = bool(getattr(message, "is_final", False))
    return text.strip(), is_final


class DeepgramBackend(TranscriptionBackend):
    """Streaming live transcription via Deepgram."""

    name = "deepgram"
    supports_streaming = True
    stream_sample_rate = 16000

    def __init__(self, model: str, vocabulary: str = "") -> None:
        self._model = model
        self._keyterms = self._parse_keyterms(model, vocabulary)

    @staticmethod
    def _parse_keyterms(model: str, vocabulary: str) -> list:
        """
        Split the comma-separated vocabulary into Deepgram keyterms.

        Only nova-3 accepts `keyterm` — older models reject the request outright,
        so anything else transcribes without it rather than failing.
        """
        if not vocabulary or not model.startswith("nova-3"):
            return []
        return [term.strip() for term in vocabulary.split(",") if term.strip()]

    def is_available(self) -> bool:
        if not os.environ.get("DEEPGRAM_API_KEY"):
            return False
        try:
            import deepgram  # noqa: F401
        except ImportError:
            return False
        return True

    def _client(self):
        try:
            from deepgram import DeepgramClient
        except ImportError as e:
            raise BackendUnavailable(
                "deepgram-sdk not installed — run pip install -e '.[deepgram]'"
            ) from e
        return DeepgramClient(api_key=os.environ["DEEPGRAM_API_KEY"])

    def start_stream(self, sample_rate: int, language: str,
                     on_partial: PartialCallback,
                     *, semantic_turns: bool = False) -> StreamingSession:
        # Deepgram segments on its own endpointing rather than a semantic model,
        # so the flag is accepted and ignored: talk mode falls back to the local
        # detector (session.semantic_turns stays False).
        return DeepgramSession(self._client(), self._model, language, sample_rate,
                               on_partial, self._keyterms)

    def transcribe(self, audio: np.ndarray, sample_rate: int, language: str) -> Optional[str]:
        # Streaming-only here: force the dispatcher's offline batch fallback.
        raise BackendUnavailable("deepgram is streaming-only; use start_stream")


if __name__ == "__main__":
    # Self-check for the pure keyterm parsing (no SDK / key / network needed).
    parse = DeepgramBackend._parse_keyterms
    assert parse("nova-3", "Loquivox, pull request ,, ") == ["Loquivox", "pull request"]
    assert parse("nova-2", "Loquivox") == []   # older models reject keyterm outright
    assert parse("nova-3", "") == []
    print("✓ _parse_keyterms OK")
