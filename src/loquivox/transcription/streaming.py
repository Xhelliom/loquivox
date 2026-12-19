"""
Streaming transcription primitives shared by the live backends.

A ``StreamingSession`` is opened at the start of a recording, fed audio chunks
as they are captured, and finalized at the end to yield the full transcript.
Interim (partial) results are pushed to an ``on_partial`` callback so the
overlay can show text appearing live.

Audio contract: ``feed`` receives float32 mono at the session's sample rate;
each backend converts to the wire format it needs (both current providers use
little-endian 16-bit PCM, hence ``float32_to_pcm16``).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional

import numpy as np

#: callback signature: receives the best-so-far transcript (finals + interim)
PartialCallback = Callable[[str], None]


def float32_to_pcm16(audio: np.ndarray) -> bytes:
    """Convert a float32 [-1, 1] mono array to little-endian 16-bit PCM bytes."""
    if audio.ndim > 1:
        audio = audio.reshape(audio.shape[0], -1).mean(axis=1)
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def finish_timeout(audio_sec: float) -> float:
    """
    How long to wait for the final transcript of ``audio_sec`` of speech: on a
    slow uplink the audio is still being sent when the key is released, and the
    backlog grows with what was said.
    """
    return min(60.0, 8.0 + 0.5 * audio_sec)


class StreamingSession(ABC):
    """A live transcription session for a single recording."""

    #: True when the backend closes turns itself (server-side semantic VAD).
    #: Talk mode then follows ``turn_ended`` instead of its local detection.
    semantic_turns: bool = False

    @property
    def turn_ended(self) -> bool:
        """
        True once the backend has decided the speaker's turn is over. Always
        False unless ``semantic_turns`` — the default session knows nothing
        about turns, only about the recording it was opened for.
        """
        return False

    @abstractmethod
    def feed(self, audio: np.ndarray) -> None:
        """Push a captured audio chunk (float32 mono @ session rate). Non-blocking."""

    @abstractmethod
    def finish(self, timeout: Optional[float] = None) -> Optional[str]:
        """
        Signal end-of-audio, wait for the final transcript (``timeout`` s, default
        :func:`finish_timeout`) and return it (or ``None`` if nothing was
        transcribed). Raise ``BackendUnavailable`` if the session failed or the
        final transcript did not arrive in time: never return a partial one, the
        caller still holds the whole audio and transcribes it instead.
        """

    def close(self) -> None:
        """Best-effort teardown; safe to call multiple times."""
        return None
