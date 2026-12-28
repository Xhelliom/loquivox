"""
Audio recording and transcription service.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable, Optional

import numpy as np
import sounddevice as sd

from loquivox import config as config_module
from loquivox.config import CFG
from loquivox.decorators import safe_execute
from loquivox.state import STATE
from loquivox.services import dictation_grab, media
from loquivox.transcription import get_dispatcher


def list_input_devices() -> list[str]:
    """Names of the available capture devices (those with input channels).

    De-duplicated, capture order preserved. Returns ``[]`` if PortAudio can't be
    queried (no audio backend, headless, …) — callers fall back to the default.
    """
    names: list[str] = []
    try:
        seen = set()
        for dev in sd.query_devices():
            if dev.get("max_input_channels", 0) > 0:
                name = (dev.get("name") or "").strip()
                if name and name not in seen:
                    seen.add(name)
                    names.append(name)
    except Exception:
        pass
    return names


def resolve_input_device():
    """Map the configured device NAME to a PortAudio index, or ``None`` (default).

    Read from the live config module (not the import-time ``CFG``) so a change in
    the settings dialog takes effect on the next recording without a restart.
    An empty/unknown/disconnected name resolves to ``None`` = system default.
    """
    name = (config_module.CFG.INPUT_DEVICE or "").strip()
    if not name:
        return None
    try:
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0 and (dev.get("name") or "").strip() == name:
                return idx
    except Exception:
        pass
    return None


#: guards the hand-over of a session opened in the background
_opening_lock = threading.Lock()


class _Opening:
    """A live session being opened on a thread of its own. It goes to the
    recording still running, else to whoever stopped it, else it is closed."""

    def __init__(self, open_session: Callable[[], Any]) -> None:
        self.session = None
        self.discarded = False
        self.thread = threading.Thread(target=self._run, args=(open_session,), daemon=True)

    def _run(self, open_session: Callable[[], Any]) -> None:
        session = open_session()
        with _opening_lock:
            if STATE.stream_opening is self:
                STATE.stream_opening, STATE.stream_session = None, session
                return
            if not self.discarded:
                self.session = session      # the stopper is waiting for it
                return
        if session is not None:
            session.close()


class AudioService:
    """Audio recording and transcription service."""

    @staticmethod
    def audio_callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        """Capture audio chunks into buffer while recording (skipped if paused)."""
        STATE.audio_at = time.monotonic()   # paused or not: the mic is there
        if not STATE.recording or STATE.paused:
            return

        data_copy = indata.copy()
        mono = data_copy[:, 0]

        # Always buffer: the batch path needs it, and it's the safety net the
        # streaming path falls back to if the live session fails.
        STATE.audio_buffer.append(data_copy)

        # Feed the turn detector, if talk mode is listening.
        detector = STATE.vad
        if detector is not None:
            try:
                detector.feed(mono)
            except Exception:
                pass

        # Feed the live streaming session everything it has not had yet: it
        # opens ~1s after the microphone is armed, and what is said in that
        # second is the start of a sentence, not silence. Only this callback
        # touches stream_fed, so the catch-up needs no lock.
        AudioService._feed_session()

        # Feed the visualization queue (skip if full). Sent whole, NOT
        # downsampled: PortAudio blocks are small and vary wildly (4–139 frames
        # at 16 kHz), so thinning them left the overlay with near-empty chunks.
        try:
            if STATE.viz_queue.qsize() < 5:
                STATE.viz_queue.put_nowait(mono)
        except Exception:
            pass

    @staticmethod
    def _feed_session() -> None:
        """Hand the live session every block it has not had yet.

        Called by the callback AND by ``stop_recording``: the session opens
        ~1s after the microphone, so a key released right after it opened
        stops the stream before any callback could catch up, and the session
        was committed empty ("buffer too small") with the audio sitting in the
        buffer. Only one thread at a time calls it (the callback, or the
        stopper once the stream has stopped).
        """
        session = STATE.stream_session
        if session is None:
            return
        try:
            for chunk in STATE.audio_buffer[STATE.stream_fed:]:
                session.feed(chunk[:, 0])
            STATE.stream_fed = len(STATE.audio_buffer)
        except Exception:
            pass

    @staticmethod
    def start_recording(*, semantic_turns: bool = False, stream: bool = True,
                        prefix: Optional[np.ndarray] = None,
                        background_stream: bool = False,
                        detector: Optional[Callable[[int], Any]] = None) -> None:
        """
        Start audio recording stream (and a live session if the backend streams).

        ``semantic_turns`` asks a streaming backend to detect turn boundaries
        itself (OpenAI Realtime's semantic VAD) instead of transcribing one
        push-to-talk segment — talk mode only; every other mode wants the
        recording to end exactly when the key is released.

        ``stream=False`` captures without opening a live session: talk mode
        listens that way while the assistant is speaking, where the only
        question is whether the user is cutting in — sending the reply's own
        echo to a transcription API would be both wrong and paid for.

        ``prefix`` seeds the buffer with audio captured before this recording
        started — the words that interrupted a reply, which belong to the turn
        about to be recorded, not to the one that was cut off.

        ``background_stream`` opens the live session on a thread and returns at
        once: for the keyboard listener, which must go on reading keys (and
        hold them) while a cloud backend connects.

        ``detector`` builds the turn detector from the capture rate, and is
        installed here rather than by the caller because WHEN matters: see the
        comment below.
        """
        STATE.audio_buffer = [prefix.reshape(-1, 1)] if prefix is not None else []
        STATE.stream_fed = 0
        STATE.stream_session = None
        STATE.stream_opening = None
        STATE.paused = False
        AudioService._clear_viz_queue()

        dispatcher = get_dispatcher()
        streaming_backend = dispatcher.streaming_backend()
        # A streaming backend captures at its own wire rate (avoids resampling);
        # everything else stays at the configured capture rate.
        rate = streaming_backend.stream_sample_rate if streaming_backend else CFG.SAMPLE_RATE
        STATE.capture_rate = rate

        media.mic_opened()
        STATE.stream = sd.InputStream(
            samplerate=rate,
            channels=1,
            dtype='float32',
            device=resolve_input_device(),  # None = system default mic
            callback=AudioService.audio_callback
        )
        STATE.stream.start()
        STATE.audio_at = time.monotonic()
        STATE.recording = True
        STATE.recording_generation += 1
        AudioService._tray_icon()

        # Arm the turn detector BEFORE opening the live session. That open
        # takes about a second on a cloud backend, and a detector installed
        # after it would spend its calibration window a second into the turn —
        # in the middle of a sentence the user began the moment the microphone
        # opened. Calibrating on speech leaves the level above their voice, and
        # the turn then either never ends or ends mid-sentence.
        if detector is not None:
            STATE.vad = detector(rate)

        # Open the live session AFTER recording is armed so early audio is
        # buffered (and replayable via fallback) even if the session is slow.
        if stream and streaming_backend is not None:
            def open_session():
                return dispatcher.start_stream(
                    rate, AudioService._on_partial, semantic_turns=semantic_turns
                )
            if background_stream:
                STATE.stream_opening = opening = _Opening(open_session)
                opening.thread.start()
            else:
                STATE.stream_session = open_session()  # None → silently uses batch fallback

    @staticmethod
    def _tray_icon() -> None:
        from loquivox.ui.tray import TrayManager  # lazy: GTK
        TrayManager.refresh_icon()

    @staticmethod
    def stop_recording(discard: bool = False) -> Optional[np.ndarray]:
        """
        Stop recording and return audio data.

        A live session still opening is waited for, so that it gets the audio;
        ``discard`` (a cancel) drops it instead, without waiting.
        """
        with _opening_lock:
            STATE.recording = False
            opening, STATE.stream_opening = STATE.stream_opening, None
            if opening is not None:
                opening.discarded = discard
        dictation_grab.release()   # first: nothing below is typed with the keyboard held
        STATE.paused = False
        AudioService._tray_icon()
        if STATE.stream:
            STATE.stream.stop()
            STATE.stream.close()
            STATE.stream = None
            media.mic_closed()
            if opening is not None and not discard:
                opening.thread.join()   # keyboard already released
                STATE.stream_session = opening.session
            AudioService._feed_session()  # the stream is stopped: no callback races us
            if STATE.stream_session is not None:
                rate = STATE.capture_rate or 1
                sent = sum(len(c) for c in STATE.audio_buffer[:STATE.stream_fed])
                total = sum(len(c) for c in STATE.audio_buffer)
                print(f"📤 Live session got {STATE.stream_fed}/{len(STATE.audio_buffer)} blocks, "
                      f"{sent * 1000 // rate} of {total * 1000 // rate} ms recorded")

        if STATE.audio_buffer:
            return np.concatenate(STATE.audio_buffer, axis=0)
        return None

    @staticmethod
    def snapshot_tail(seconds: float) -> Optional[np.ndarray]:
        """
        The last ``seconds`` of the recording in progress, float32 mono at
        ``STATE.capture_rate`` — what the semantic turn detector reads while
        the microphone is still open.

        Reads backwards from a snapshot of the buffer's LENGTH rather than
        copying the list: the callback thread only ever appends, so every index
        below that length stays valid and only the newest chunk can be missed.
        Cost is proportional to the tail asked for, not to the whole recording.
        """
        buffer = STATE.audio_buffer
        index = len(buffer)
        if not index:
            return None
        needed = max(1, int(seconds * STATE.capture_rate))
        tail, total = [], 0
        while index and total < needed:
            index -= 1
            chunk = buffer[index]
            tail.append(chunk)
            total += len(chunk)
        data = np.concatenate(tail[::-1], axis=0)
        if data.ndim > 1:
            data = data[:, 0]
        return data[-needed:] if len(data) > needed else data

    @staticmethod
    def _on_partial(text: str) -> None:
        """
        Live-transcript callback from a streaming session → update the overlay,
        and in talk mode the bubble too: what is being said is the first half
        of the exchange it exists to show.
        """
        # Late import to avoid a circular import at module load.
        from loquivox.managers.overlay import OverlayManager
        OverlayManager.set_live_text(text)
        if STATE.talk_active:
            from loquivox.managers.chat import ChatManager
            ChatManager.stream("user", text)

    @staticmethod
    def _clear_viz_queue() -> None:
        """Clear the visualization queue."""
        while not STATE.viz_queue.empty():
            try:
                STATE.viz_queue.get_nowait()
            except queue.Empty:
                break

    @staticmethod
    @safe_execute("Transcription")
    def transcribe(audio_data: np.ndarray) -> Optional[str]:
        """
        Transcribe a finished recording via the configured backend.

        Backend selection, the short-clip guard and offline fallback all live
        in the dispatcher (see ``loquivox.transcription``); this stays a
        thin entry point so the recording flow is backend-agnostic.
        """
        return get_dispatcher().transcribe(audio_data, STATE.capture_rate)
