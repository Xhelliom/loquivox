"""
The two tracks of a meeting: "me" (the microphone) and "others" (everything the
computer plays). No interface and nothing written to disk: the caller gets the
samples and is told when a track stops being worth anything.

Never through ``AudioService`` or ``media.mic_opened``, which lower the other
applications' sound, the call's included. Headphones are advised: on speakers
the microphone hears the others too.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, Dict, Optional

import numpy as np

from loquivox.platform import get_capture

RATE = 16000
TRACKS = ("me", "others")
OK, SILENT, DEAD = "ok", "silent", "dead"

#: seconds of exact digital zeros before a track is called silent. A live
#: microphone is never exactly zero; an output is whenever nobody speaks.
SILENT_AFTER = {"me": 5.0, "others": 30.0}
DEAD_AFTER = 3.0      # no sample at all
RESTART_AFTER = 5.0   # a recorder still giving nothing is replaced


class _Track:
    def __init__(self, name: str) -> None:
        self.name = name
        self.proc = None
        self.state = OK
        self.opened = self.data = self.sound = 0.0


class MeetingCapture:
    """
    ``on_audio(track, at, samples)`` gets int16 mono at ``RATE``, ``at`` seconds
    after ``start()`` (a gap in a track is a gap in ``at``). ``on_state(track,
    state)`` gets every change: ``ok``, ``silent`` or ``dead``. Both are called
    on the capture's threads.
    """

    def __init__(self, on_audio: Callable[[str, float, np.ndarray], None],
                 on_state: Callable[[str, str], None]) -> None:
        self._on_audio, self._on_state = on_audio, on_state
        self._tracks: Dict[str, _Track] = {name: _Track(name) for name in TRACKS}
        self._backend = get_capture()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._watch: Optional[threading.Thread] = None
        self._start = 0.0

    def state(self, track: str) -> str:
        return self._tracks[track].state

    def start(self) -> None:
        """Raises RuntimeError when the system cannot record both tracks."""
        self._start = time.monotonic()
        for t in self._tracks.values():
            t.sound = self._start
            if not self._open(t):
                self.stop()
                raise RuntimeError("meeting capture needs PipeWire's pw-record")
        self._watch = threading.Thread(target=self._watchdog, daemon=True)
        self._watch.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            procs = [t.proc for t in self._tracks.values() if t.proc]
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=2)
            except Exception:
                p.kill()

    def _open(self, t: _Track) -> bool:
        with self._lock:   # never a recorder opened behind stop()'s back
            if self._stop.is_set():
                return False
            try:
                t.proc = self._backend.open(output=t.name == "others", rate=RATE)
            except OSError:
                t.proc = None
            t.opened = t.data = time.monotonic()
        if t.proc is not None:
            threading.Thread(target=self._read, args=(t, t.proc), daemon=True).start()
        return t.proc is not None

    def _read(self, t: _Track, proc) -> None:
        fd, rest = proc.stdout.fileno(), b""
        while not self._stop.is_set():
            data = os.read(fd, 65536)
            if not data:
                break
            data = rest + data
            rest = data[len(data) & ~1:]
            samples = np.frombuffer(data[:len(data) & ~1], dtype=np.int16)
            if not len(samples) or self._stop.is_set():
                continue
            now = t.data = time.monotonic()
            if samples.any():
                t.sound = now
            self._on_audio(t.name, max(0.0, now - self._start - len(samples) / RATE), samples)
        proc.stdout.close()

    def _watchdog(self) -> None:
        while not self._stop.wait(0.5):
            now = time.monotonic()
            for t in self._tracks.values():
                gone = t.proc is None or t.proc.poll() is not None
                if gone or now - t.data > DEAD_AFTER:
                    state = DEAD
                elif now - t.sound > SILENT_AFTER[t.name]:
                    state = SILENT
                elif t.state == DEAD and t.data == t.opened:
                    state = DEAD   # reopened, nothing received yet
                else:
                    state = OK
                self._set(t, state)
                if state == DEAD and now - t.opened > RESTART_AFTER:
                    if not gone:
                        t.proc.kill()
                        t.proc.wait()
                    self._open(t)

    def _set(self, t: _Track, state: str) -> None:
        if state == t.state or self._stop.is_set():
            return
        t.state = state
        print(f"🎙️  Meeting track '{t.name}': {state}")
        self._on_state(t.name, state)
