"""
Presence — the always-on, strictly local listener behind the companion mode.

It keeps one microphone stream open outside any session, watches it for a wake
word with openwakeword and for voice with the energy VAD, and tells the caller
when someone is addressing the assistant. Nothing is recorded, nothing leaves
the machine: the cloud session (``services/live_talk.py``) opens only after
``on_wake`` fires.

openwakeword is optional (``pip install -e '.[wake]'``, or Settings → Companion,
which installs it ``--no-deps``: its ``tflite-runtime`` requirement has no wheel
for Python 3.12+ and only the ONNX engine is used here). Without it — or without
its model files, fetched once with ``openwakeword.utils.download_models()`` —
the listener still runs, says so once, and only the hotkey starts a session.

The microphone is shared with nobody: ``LiveTalk.start`` opens its own
``sd.InputStream`` (and waits for a Bluetooth headset to switch profile), so
the caller must ``release()`` the device first and ``resume()`` afterwards.
``release`` really closes the stream; ``resume`` reopens it and clears the wake
model's memory so the phrase that woke us cannot fire a second time.

Threading: the PortAudio callback does the cheap work only; ``on_wake`` runs on
its own thread, so it may block (and call ``release``).
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import threading
import time
from typing import Callable, Optional

import numpy as np
import sounddevice as sd

from loquivox.services.audio import resolve_input_device
from loquivox.services.turn_detector import turn_complete
from loquivox.services.vad import VoiceActivityDetector

RATE: int = 16000
#: openwakeword scores 80 ms frames
BLOCK: int = 1280
#: built-in openwakeword model; the French phrase is the owner's call (phase 1)
WAKE_MODEL: str = "hey_jarvis"
WAKE_THRESHOLD: float = 0.5
#: what openwakeword's ONNX engine really imports; installed beside it ``--no-deps``
WAKE_DEPS = ("onnxruntime", "scipy", "scikit-learn", "tqdm", "requests")


def load_wake_model(name: str):
    """The ONNX model for ``name``; raises with the cause if the package or its files are missing."""
    from openwakeword.model import Model
    return Model(wakeword_models=[name], inference_framework="onnx")


def wake_problem(name: str) -> str:
    """Why ``name`` cannot be loaded, or "" when it can — the only test a ✓ may rest on."""
    try:
        load_wake_model(name)
    except Exception as exc:
        return f"openwakeword unavailable ({exc})"
    return ""
#: after a wake, ignore further ones for this long (seconds)
REFRACTORY: float = 2.0
#: longest stretch kept after a wake word (seconds)
TAIL_MAX: int = 30
#: less voice than this never closes a turn (the VAD's min_speech_ms)…
MIN_SPEECH: float = 0.3
#: …so after this long a pause it is given up
SHORT_PAUSE: float = 2.0
#: at most one near-miss line per this many seconds
NEAR_MISS_EVERY: float = 5.0


class Presence:
    HEARTBEAT = 2.0
    SILENT_AFTER = 10.0

    def __init__(self, on_wake: Callable[[], None], *, model=None,
                 wake_model: str = WAKE_MODEL, threshold: float = WAKE_THRESHOLD,
                 stream_factory=None) -> None:
        self.on_wake = on_wake
        self.wake_error = ""  # why the wake word is off, "" when it is not
        self.wake_model = wake_model
        self.threshold = threshold
        self._model = model
        self._warned = False
        self._stream_factory = stream_factory or self._open_input
        self._stream = None
        self._vad = VoiceActivityDetector(RATE)
        self._last_wake = -REFRACTORY
        self._last_near = float("-inf")
        self._lock = threading.Lock()
        #: True while someone is talking (energy VAD), whatever the wake word says
        self.speaking = False
        #: called from the audio callback with the voice level 0..1 (0 when quiet)
        self.on_level: Optional[Callable[[float], None]] = None
        #: audio heard since the wake word, handed to the cloud session by take_tail()
        self._tail: Optional[list] = None
        #: follow-up window: until when, who gets the utterance, and its blocks so far
        self._follow_until = float("-inf")
        self._follow_cb: Optional[Callable[[list], None]] = None
        self._utt: list = []
        self._trimmed: Optional[list] = None   # the utterance whose start was already cut
        #: permanent listening: who gets every utterance, while ``keep_all()`` says so
        self.on_utterance: Optional[Callable[[list], None]] = None
        self.keep_all: Callable[[], bool] = lambda: False
        self._last_block = time.monotonic()
        self._err_logged = False
        self._dog_gen = 0

    @property
    def listening(self) -> bool:
        return self._stream is not None

    @staticmethod
    def _open_input(callback):
        return sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                              blocksize=BLOCK, device=resolve_input_device(),
                              callback=callback)

    def _load_model(self):
        try:
            model = load_wake_model(self.wake_model)
            self.wake_error = ""
            return model
        except Exception as exc:  # missing package or missing model files
            self.wake_error = f"openwakeword unavailable ({exc})"
            if not self._warned:
                print(f"⚠️  Presence: openwakeword unavailable ({exc}) — "
                      "wake word off, hotkey only")
                self._warned = True
            return None

    def set_wake_model(self, name: str) -> None:
        """Swap the wake word without closing the microphone."""
        self.wake_model = name
        self._warned = False
        self._model = self._load_model()

    def start(self) -> None:
        self.resume()

    def stop(self) -> None:
        self.release()

    def release(self) -> None:
        """Close the microphone for real, so another InputStream can open."""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        self.speaking = False
        self._follow_until = float("-inf")   # a session (or a silence) closes the window
        # after a wake word the sentence under way is in the tail, not lost
        self._drop("micro relâché (séance ou silence)" if self._tail is None else "")

    def open_follow_up(self, seconds: float, callback: Callable[[list], None]) -> None:
        """For ``seconds``, hand ``callback`` each utterance the VAD keeps and Smart
        Turn closes (float32 blocks, on its own thread). Outside it nothing is kept."""
        self._utt = []
        self._follow_cb = callback
        self._last_block = time.monotonic()
        self._follow_until = time.monotonic() + seconds

    def keep_tail(self, blocks: list) -> None:
        """Make ``blocks`` what ``take_tail`` returns: the utterance that opened the session."""
        self._tail = list(blocks)

    def drop_utterance(self, why: str = "") -> bool:
        """Forget the sentence being heard: it is not for us (a dictation, a talk session).
        ``why`` goes to the journal; True when there was a sentence to give up."""
        heard = self._vad.speech_started
        self._drop(why)
        if heard:
            self._vad = VoiceActivityDetector(RATE)
        return heard and bool(why)

    def _drop(self, why: str) -> None:
        """Empty the sentence being collected; one journal line if it held a voice."""
        if why and self._utt and self._vad.speech_started:
            self._say_dropped(why)
        self._utt = []

    @staticmethod
    def _say_dropped(why: str) -> None:
        print(f"🫧 Companion: énoncé abandonné : {why}")

    def _listener(self) -> Optional[Callable[[list], None]]:
        """Who gets the sentence being heard: the follow-up window, else the permanent
        listener, else nobody."""
        if self._follow_cb is not None and time.monotonic() > self._follow_until:
            self._follow_cb = None
        if self._follow_cb is not None:
            return self._follow_cb
        return self.on_utterance if self.keep_all() else None

    def _collect(self, block: np.ndarray, cb: Callable[[list], None]) -> None:
        # local ref: open_follow_up()/release() rebind it from another thread
        utt = self._utt
        utt.append(block.copy())
        vad = self._vad
        if not vad.speech_started:
            del utt[:-5]   # a little pre-roll, not the silence before the voice
            return
        if len(utt) > TAIL_MAX * RATE // BLOCK:   # a voice that never pauses (a radio, a call)
            del utt[:-(TAIL_MAX * RATE // BLOCK)]
            if self._trimmed is not utt:
                self._trimmed = utt
                self._say_dropped(f"début jeté, plus de {TAIL_MAX} s sans pause")
        if not vad.ended and vad.speech_seconds < MIN_SPEECH and vad.silent_for > SHORT_PAUSE:
            self.drop_utterance(f"trop court (moins de {MIN_SPEECH * 1000:.0f} ms de voix)")
            return
        # ponytail: Smart Turn runs in the audio callback (one ONNX pass per pause); move it to a thread if it ever overruns
        if vad.ended and turn_complete(vad, lambda: np.concatenate(utt)[-8 * RATE:], RATE):
            self._utt = []
            threading.Thread(target=cb, args=(utt,), daemon=True).start()

    def take_tail(self) -> list:
        """What was said since the wake word (float32 blocks); empties the buffer."""
        tail, self._tail = self._tail or [], None
        return tail

    def resume(self) -> None:
        with self._lock:
            if self._stream is not None:
                return
            self._tail = None
            if self._model is None:  # started in silence: start() never ran
                self._model = self._load_model()
            if self._model is not None:
                self._model.reset()
            self._vad = VoiceActivityDetector(RATE)
            self._stream = self._stream_factory(self._on_audio)
            self._stream.start()
            self._last_block = time.monotonic()
            self._dog_gen += 1
            threading.Thread(target=self._watch, args=(self._dog_gen,), daemon=True).start()

    def _watch(self, gen: int) -> None:
        """Heartbeat: listening but no block for SILENT_AFTER s → reopen the stream."""
        while True:
            time.sleep(self.HEARTBEAT)
            if gen != self._dog_gen or self._stream is None:
                return
            if time.monotonic() - self._last_block > self.SILENT_AFTER:
                print(f"⚠️  Presence: no audio for {self.SILENT_AFTER:.0f}s while listening — reopening the stream")
                self.release()
                try:
                    self.resume()
                except Exception as exc:
                    print(f"⚠️  Presence: reopen failed ({exc})")
                return

    def _on_audio(self, indata, frames, time_info, status) -> None:
        # An exception here kills the PortAudio callback, and the wake word with it:
        # the side work (VAD, tail, follow-up, level) and the score are guarded apart,
        # so a broken side never deafens the wake word.
        block = np.asarray(indata, dtype=np.float32).reshape(-1)
        try:
            self._side(block)
        except Exception:
            self._report("side work")
            self._drop("erreur audio")
            # start over from a clean state, or the same error comes back each block
            self._vad, self._follow_cb, self._utt = VoiceActivityDetector(RATE), None, []
            self.speaking = False
        try:
            self._score(block)
            self._last_block = time.monotonic()   # only a block scored without error counts for the heartbeat
        except Exception:
            self._report("wake scoring")

    def _report(self, what: str) -> None:
        if not self._err_logged:
            self._err_logged = True
            import traceback
            print(f"⚠️  Presence: audio callback error in {what} (listening continues)\n"
                  + traceback.format_exc())

    def _side(self, block: np.ndarray) -> None:
        if self._vad.ended:   # one detector per utterance: start over
            self._vad = VoiceActivityDetector(RATE)
        self._vad.feed(block)
        # ponytail: capped at TAIL_MAX seconds; the session opens in a few
        if self._tail is not None and len(self._tail) < TAIL_MAX * RATE // BLOCK:
            self._tail.append(block.copy())
        cb = self._listener()
        if cb is not None:
            self._collect(block, cb)
        elif self._utt:
            self._drop("écoute coupée ou fenêtre de relance fermée")
        self.speaking = self._vad.speech_started and not self._vad.ended
        if self.on_level:
            rms = float(np.sqrt(np.mean(block ** 2))) if block.size else 0.0
            self.on_level(min(1.0, rms * 6) if self.speaking else 0.0)

    def _score(self, block: np.ndarray) -> None:
        if self._model is None:
            return
        pcm = (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)
        scores = self._model.predict(pcm)
        now = time.monotonic()
        name, best = max(scores.items(), key=lambda kv: kv[1], default=(self.wake_model, 0.0))
        if best >= self.threshold and now - self._last_wake >= REFRACTORY:
            print(f"👂 wake {name} {best:.2f} >= {self.threshold}")
            self._last_wake = now
            self._tail = []
            threading.Thread(target=self.on_wake, daemon=True).start()
        elif (self.threshold / 2 < best < self.threshold
                and now - self._last_near >= NEAR_MISS_EVERY):
            self._last_near = now
            print(f"👂 wake near-miss {name} {best:.2f} < {self.threshold}")


if __name__ == "__main__":
    import runpy
    import sys
    from pathlib import Path
    tests = Path(__file__).resolve().parents[3] / "tests"
    sys.path.insert(0, str(tests))   # for its ``import _hermetic``
    runpy.run_path(str(tests / "test_presence.py"), run_name="__main__")
