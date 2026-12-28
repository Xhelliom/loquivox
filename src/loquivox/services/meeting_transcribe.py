"""
A meeting written down as it goes: each track is cut into sentences on its
pauses, each sentence is transcribed by the local whisper.cpp and appended to
``transcript.md``, and its sound is erased at once. Driven by ``handlers/meeting.py``;
``meeting_notes`` takes over from the file.

Nothing goes through the transcription dispatcher (whose primary is a cloud
one), nothing is downloaded, the sound never touches the disk, and no line of
text is ever printed: the log keeps what is printed.
"""
from __future__ import annotations

import collections
import itertools
import os
import queue
import resource
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import numpy as np

import loquivox.config as config_module
from loquivox.services import meeting_capture as mc
from loquivox.transcription.whispercpp_backend import WhisperCppBackend

RATE = mc.RATE
WHO = {"me": "moi", "others": "autres"}

FRAME = RATE * 30 // 1000
SILENCE = 0.8        # a pause this long ends a sentence
MIN_SPEECH = 0.3     # less voiced sound than this is a click: never sent
LEAD = 0.3           # sound kept before the first voiced frame
MAX_SENTENCE = 25.0  # cut anyway, at the quietest point of the last seconds
CUT_WINDOW = 5.0
MERGED = 28.0        # a late worker takes neighbours together, within whisper's window
GAP = 0.5            # a hole this long in a track ends the sentence
THRESHOLD = 0.008    # RMS under which nothing is speech (a call's sound can be low)
MAX_THRESHOLD = 0.06
NOISE_MARGIN = 3.0
NOISE_FRAMES = 1000  # the room is the quiet end of the last 30 s

Sentence = Tuple[float, np.ndarray]  # seconds since the start, int16 samples


class Segmenter:
    """One track's samples in, its sentences out. Silence is never kept."""

    def __init__(self, emit: Callable[[float, np.ndarray], None]) -> None:
        self._emit = emit
        self._rest = np.zeros(0, np.int16)
        self._next = 0.0   # where the next sample is expected
        self._levels: collections.deque = collections.deque(maxlen=NOISE_FRAMES)
        self._threshold = THRESHOLD
        self._count = 0
        self._lead: collections.deque = collections.deque(maxlen=round(LEAD * RATE / FRAME))
        self._reset()

    def _reset(self) -> None:
        self._frames: List[np.ndarray] = []
        self._rms: List[float] = []
        self._start = 0.0
        self._speech = self._quiet = 0

    def feed(self, at: float, samples: np.ndarray) -> None:
        if at - self._next > GAP:
            self.flush()
            self._rest = self._rest[:0]
            self._lead.clear()
            self._next = at
        data = np.concatenate([self._rest, samples])
        start = self._next - len(self._rest) / RATE
        self._next += len(samples) / RATE
        whole = len(data) // FRAME
        for i in range(whole):
            self._frame(start + i * FRAME / RATE, data[i * FRAME:(i + 1) * FRAME].copy())
        self._rest = data[whole * FRAME:].copy()

    def _frame(self, at: float, frame: np.ndarray) -> None:
        x = frame.astype(np.float32) / 32768
        rms = float(np.sqrt(x @ x / len(x)))
        self._levels.append(rms)
        self._count += 1
        if self._count % 30 == 0:
            floor = float(np.percentile(self._levels, 10))
            self._threshold = min(MAX_THRESHOLD, max(THRESHOLD, floor * NOISE_MARGIN))
        voiced = rms >= self._threshold
        if not self._frames:
            if not voiced:
                self._lead.append(frame)
                return
            self._start = at - len(self._lead) * FRAME / RATE
            self._frames = [*self._lead, frame]
            self._rms = [0.0] * len(self._lead) + [rms]
            self._lead.clear()
            self._speech = 1
            return
        self._frames.append(frame)
        self._rms.append(rms)
        self._speech += voiced
        self._quiet = 0 if voiced else self._quiet + 1
        if self._quiet * FRAME >= SILENCE * RATE:
            self.flush()
        elif len(self._frames) * FRAME >= MAX_SENTENCE * RATE:
            self._cut()

    def _cut(self) -> None:
        first = len(self._frames) - int(CUT_WINDOW * RATE / FRAME)
        at = first + int(np.argmin(self._rms[first:])) + 1
        frames, rms, start = self._frames[at:], self._rms[at:], self._start + at * FRAME / RATE
        del self._frames[at:]
        self.flush()
        self._frames, self._rms, self._start = frames, rms, start
        self._speech = sum(r >= self._threshold for r in rms)

    def flush(self) -> None:
        """End the sentence in progress, if any."""
        if self._speech * FRAME >= MIN_SPEECH * RATE:
            self._emit(self._start, np.concatenate(self._frames))
        for frame in self._frames:
            frame[:] = 0
        self._reset()


class MeetingTranscriber:
    """
    ``feed`` (any thread) cuts, one worker transcribes and appends to ``path``,
    in the order the sentences end. ``started`` is the wall clock of second 0.
    """

    def __init__(self, path: Path, backend, language: str,
                 started: Optional[float] = None) -> None:
        self.path = path
        self._backend, self._language = backend, language
        self.started = time.time() if started is None else started
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)
        self._out = os.fdopen(fd, "a", encoding="utf-8")
        self._queue: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False
        self._tracks = {name: Segmenter(lambda at, s, n=name: self._queue.put((n, at, s)))
                        for name in mc.TRACKS}
        #: (seconds of sound, seconds from the end of the sentence to its line)
        self.delays: List[Tuple[float, float]] = []
        self.failed = 0
        self._worker = threading.Thread(target=self._work, daemon=True)
        self._worker.start()

    def feed(self, track: str, at: float, samples: np.ndarray) -> None:
        with self._lock:
            if not self._closed:
                self._tracks[track].feed(at, samples)

    def flush(self) -> None:
        """End the sentences in progress: nothing more is coming for now."""
        with self._lock:
            for segmenter in self._tracks.values():
                segmenter.flush()

    def backlog(self) -> int:
        return self._queue.qsize()

    def close(self) -> None:
        """Transcribe what is left, then close the file."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            for segmenter in self._tracks.values():
                segmenter.flush()
            self._queue.put(None)
        self._worker.join()
        self._out.close()

    def _work(self) -> None:
        held: collections.deque = collections.deque()
        while True:
            item = held.popleft() if held else self._queue.get()
            if item is None:
                return
            while not self._queue.empty():
                held.append(self._queue.get())
            track, at, samples = item
            parts = [samples]
            end = at + len(samples) / RATE
            # Late: the same speaker's next sentences go in the same run.
            while (held and held[0] and held[0][0] == track
                   and sum(map(len, parts)) + len(held[0][2]) <= MERGED * RATE):
                _, later, more = held.popleft()
                parts.append(more)
                end = later + len(more) / RATE
            self._write(track, at, end, parts)

    def _write(self, track: str, at: float, end: float, parts: List[np.ndarray]) -> None:
        audio = np.concatenate(parts).astype(np.float32) / 32768
        try:
            seconds = len(audio) / RATE
            text = self._backend.transcribe(audio, RATE, self._language) or ""
            clean = text.strip().lower().rstrip(".!?")
            if len(clean) >= 2 and clean not in config_module.CFG.HALLUCINATIONS:
                clock = datetime.fromtimestamp(self.started + at).strftime("%H:%M:%S")
                self._out.write(f"{clock} · {WHO[track]} · {text.strip()}\n")
                self._out.flush()
            self.delays.append((seconds, time.time() - self.started - end))
        except Exception as e:  # the type only: a message could quote the words
            self.failed += 1
            print(f"⚠️  Meeting: a sentence was not transcribed ({type(e).__name__})")
        finally:
            audio[:] = 0
            for part in parts:
                part[:] = 0


#: folders a meeting is still writing in
OPEN: set = set()


def no_core_dump() -> None:
    """A crash must not leave the sound or the words in a core file: for this process and
    what it starts from now on (systemd-coredump honours the limit)."""
    resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))


def meetings_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "loquivox" / "meetings"


def meeting_backend() -> WhisperCppBackend:
    """
    The configured model if it is on disk, else ``base``; never a download.
    Raises RuntimeError when the engine or both models are missing.
    """
    if not hasattr(os, "memfd_create"):  # some relocatable Pythons: never fall back to a file
        raise RuntimeError("meeting notes need a Python with os.memfd_create")
    cfg = config_module.CFG
    for model in dict.fromkeys((cfg.MEETING_MODEL, "base")):
        backend = WhisperCppBackend(model, n_threads=4, prompt=cfg.VOCABULARY, private=True)
        if backend.is_available() and backend.is_model_downloaded():
            if model != cfg.MEETING_MODEL:
                print(f"⚠️  Meeting: model '{cfg.MEETING_MODEL}' not downloaded, using '{model}'")
            return backend
    raise RuntimeError("meeting notes need whisper-cli and a downloaded model")


class Meeting:
    """Capture and transcription together, in a folder of their own."""

    def __init__(self, on_state: Callable[[str, str], None] = lambda track, state: None) -> None:
        backend = meeting_backend()
        no_core_dump()
        root = meetings_dir()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        for n in itertools.count(1):   # two in the same second: the next free name
            self.folder = root / (name if n == 1 else f"{name}-{n}")
            try:
                self.folder.mkdir(mode=0o700)
                break
            except FileExistsError:
                continue
        OPEN.add(self.folder)
        self.transcriber = MeetingTranscriber(self.folder / "transcript.md", backend,
                                              config_module.CFG.WHISPER_LANGUAGE)
        self._on_state = on_state
        self.capture = self._new_capture()

    def _new_capture(self, offset: float = 0.0) -> mc.MeetingCapture:
        """``offset``: where its second 0 falls in the meeting."""
        return mc.MeetingCapture(
            lambda track, at, samples: self.transcriber.feed(track, offset + at, samples),
            self._on_state)

    def start(self) -> None:
        self.transcriber.started = time.time()
        try:
            self.capture.start()
        except Exception:
            self.stop()
            raise

    def pause(self) -> None:
        """End the capture; what was heard is still written. ``resume`` or ``stop`` follows."""
        self.capture.stop()
        self.transcriber.flush()

    def resume(self) -> None:
        """Capture again, the pause counted in the times. Raises like ``start``."""
        self.capture = self._new_capture(time.time() - self.transcriber.started)
        self.capture.start()

    def stop(self) -> None:
        """Blocks until the last sentence is written."""
        self.capture.stop()
        self.transcriber.close()
        OPEN.discard(self.folder)
