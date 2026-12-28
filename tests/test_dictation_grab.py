"""
Self-check for the keyboard grab during a toggle-mode dictation, without a
keyboard or a microphone:

    PYTHONPATH=src python tests/test_dictation_grab.py

The real listener loop and the real AudioService run over fake devices. A fake
"application" receives every key the devices emit while they are not grabbed:
Esc and Space must never reach it while a toggle-mode dictation records, a grab
must never be taken with a key down, and every way out must give it back.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
from evdev import ecodes  # noqa: E402
from gi.repository import GLib  # noqa: E402

import loquivox.handlers.keyboard as kb  # noqa: E402
import loquivox.services.audio as audio  # noqa: E402
import loquivox.services.dictation_grab as dictation_grab  # noqa: E402
from loquivox.config import CFG  # noqa: E402
from loquivox.handlers.keyboard import KeyboardHandler  # noqa: E402
from loquivox.handlers.mode import ModeHandler  # noqa: E402
from loquivox.managers.overlay import OverlayManager  # noqa: E402
from loquivox.state import STATE  # noqa: E402

ALT, SPACE, ESC = ecodes.KEY_LEFTALT, ecodes.KEY_SPACE, ecodes.KEY_ESC


class Dev:
    """A keyboard, and what the application behind receives from it."""
    path, name = "/dev/input/fake", "fake"

    def __init__(self):
        self.down, self.grabbed, self.queue, self.app = set(), False, [], []
        self.broken = False

    def capabilities(self):
        return {ecodes.EV_KEY: [ecodes.KEY_A]}

    def active_keys(self):
        return list(self.down)

    def grab(self):
        assert not self.down, f"grabbed with {self.down} still down"
        self.grabbed = True

    def ungrab(self):
        self.grabbed = False

    def read(self):
        if self.broken:
            raise RuntimeError("boom")
        events, self.queue = self.queue, []
        return events

    def key(self, code, value):
        self.down.add(code) if value else self.down.discard(code)
        if not self.grabbed:
            self.app.append((code, value))
        self.queue.append(SimpleNamespace(type=ecodes.EV_KEY, code=code, value=value))

    def close(self):
        self.grabbed = False  # the kernel drops a grab with its fd


class Sel:
    def __init__(self):
        self.devs = []

    def register(self, dev, _events):
        self.devs.append(dev)

    def unregister(self, dev):
        self.devs.remove(dev)

    def select(self, timeout=None):
        ready = [(SimpleNamespace(fileobj=d), 1) for d in self.devs if d.queue or d.broken]
        if not ready:
            time.sleep(min(timeout or 0, 0.01))
        return ready

    def close(self):
        pass


class Stream:
    """A microphone delivering blocks until it is stopped, or lost."""
    lost = False

    def __init__(self, callback=None, **_kw):
        self.callback, self.alive = callback, True

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.alive:
            if not Stream.lost:
                self.callback(np.zeros((160, 1), np.float32), 160, None, None)
            time.sleep(0.01)

    def stop(self):
        self.alive = False

    def close(self):
        self.alive = False


def pump(seconds: float = 0.08) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(0.005)


dev = Dev()
grabbed_at_delivery = []
dispatcher = SimpleNamespace(streaming_backend=lambda: None)

kb.evdev.list_devices = lambda: [dev.path]
kb.InputDevice = lambda _path: dev
kb.selectors.DefaultSelector = Sel
audio.sd.InputStream = Stream
audio.get_dispatcher = lambda: dispatcher
audio.media.mic_opened = audio.media.mic_closed = lambda: None
audio.AudioService._tray_icon = staticmethod(lambda: None)
for name in ("show", "hide", "set_transcribing", "set_paused"):
    setattr(OverlayManager, name, staticmethod(lambda *a, **k: None))
ModeHandler.process_audio_async = staticmethod(
    lambda *a, **k: grabbed_at_delivery.append(dev.grabbed))
dictation_grab.MIC_SILENT_SEC = 0.3


def listen() -> threading.Thread:
    thread = threading.Thread(target=KeyboardHandler.run, daemon=True)
    thread.start()
    pump()
    return thread


def tap(code):
    dev.key(code, 1)
    pump()
    dev.key(code, 0)
    pump()


def chord():
    dev.key(ALT, 1)
    dev.key(SPACE, 1)
    pump()


def release_chord():
    dev.key(SPACE, 0)
    dev.key(ALT, 0)
    pump()


def start():
    chord()
    assert STATE.recording, "ALT+SPACE did not start the dictation"
    release_chord()


# the operator's dictation chord
KeyboardHandler.reload_hotkeys(replace(CFG, HOTKEY_DEFS={
    **CFG.HOTKEY_DEFS, "dictation": ("Alt+Space", ["ALT+SPACE"])}))
listener = listen()
STATE.toggle_mode = True

chord()
assert not dev.grabbed, "grabbed while the start chord is still down"
release_chord()
assert dev.grabbed, "keys released and still no grab"
print("✓ toggle mode: grabbed once every key of the start chord is up")

dev.app.clear()
tap(SPACE)
assert STATE.paused, "Space no longer pauses under the grab"
assert dev.grabbed, "the pause gave the keyboard back"
tap(SPACE)
assert not STATE.paused, "Space no longer resumes under the grab"
tap(ESC)
assert not STATE.recording, "Esc no longer cancels under the grab"
assert not dev.grabbed, "cancel kept the keyboard"
assert not [e for e in dev.app if e[1] == 1], f"the application was sent {dev.app}"
assert not grabbed_at_delivery, "a cancelled dictation was processed"
print("✓ Space and Esc act without reaching the application; cancel gives the keyboard back")

start()
chord()
assert not STATE.recording and grabbed_at_delivery == [False], \
    "the text was handed to transcription with the keyboard still grabbed"
release_chord()
assert not dev.grabbed
print("✓ normal stop: keyboard back before transcription, so before any paste")

start()
ModeHandler.stop_recording_safe()
pump()
assert not dev.grabbed, "silence stop kept the keyboard"
start()
ModeHandler.cancel_active()          # the button's path
pump()
assert not dev.grabbed, "the button's cancel kept the keyboard"
print("✓ silence stop and button cancel give it back")

start()
Stream.lost = True
pump(0.6)
assert not dev.grabbed, "a lost microphone kept the keyboard"
Stream.lost = False
pump()
ModeHandler.cancel_active()
pump()
print("✓ lost microphone gives it back")

start()
assert dev.grabbed
dev.broken = True                    # anything unexpected kills the listener loop
listener.join(2)
assert not listener.is_alive() and not dev.grabbed, "a dead listener kept the keyboard"
dev.broken, dev.queue = False, []
ModeHandler.cancel_active()
pump()
listener = listen()
print("✓ a crashed listener gives it back")

STATE.toggle_mode = False
KeyboardHandler._held.clear()
chord()
assert STATE.recording and not dev.grabbed
dev.key(SPACE, 0)                    # ALT still held: SPACE again pauses
pump()
assert not dev.grabbed, "grabbed in hold-to-talk"
release_chord()
ModeHandler.cancel_active()
pump()
print("✓ hold-to-talk: never grabbed (a key is down)")

STATE.toggle_mode, STATE.talk_active, STATE.current_mode = True, True, "talk"
audio.AudioService.start_recording()
pump()
assert not dev.grabbed, "a conversation's recording took the dictation grab"
audio.AudioService.stop_recording()
STATE.talk_active = False
print("✓ a conversation's turns are left to their own grab")

# -- a streaming backend whose session takes long to open -----------------------
class Session:
    def __init__(self):
        self.fed, self.closed = 0, False

    def feed(self, chunk):
        self.fed += len(chunk)

    def close(self):
        self.closed = True


opening, sessions = threading.Event(), []


def slow_start_stream(*_a, **_k):
    opening.wait(5)
    sessions.append(Session())
    return sessions[-1]


streamed = []
dispatcher.streaming_backend = lambda: SimpleNamespace(stream_sample_rate=16000)
dispatcher.start_stream = slow_start_stream
ModeHandler.process_stream_async = staticmethod(
    lambda mode, session, data, **k: streamed.append((session, data, dev.grabbed)))


def start_slow():
    opening.clear()
    KeyboardHandler._held.clear()
    chord()
    release_chord()
    assert STATE.recording, "ALT+SPACE did not start the dictation"
    assert dev.grabbed, "no grab while the live session is opening"


dev.app.clear()
start_slow()
dev.app.clear()
tap(SPACE)
assert STATE.paused, "Space not handled while the session is opening"
tap(SPACE)
tap(ESC)
assert not STATE.recording and not dev.grabbed, "Esc not handled while the session is opening"
assert not [e for e in dev.app if e[1] == 1], f"the application was sent {dev.app}"
opening.set()
pump(0.2)
assert sessions[-1].closed and STATE.stream_session is None, \
    "the session of a cancelled dictation was kept"
print("✓ slow live session: grabbed at once; Space and Esc act while it opens")

start_slow()
opening.set()
pump(0.3)
session = sessions[-1]
assert STATE.stream_session is session and not session.closed
chord()
release_chord()
got, data, grabbed_then = streamed.pop()
assert got is session and session.fed == len(data) and not grabbed_then
print("✓ slow live session, once open: it gets all the audio, from the first block")

start_slow()
pump(0.2)
threading.Timer(0.3, opening.set).start()
chord()                              # stopped before the session is open
pump(0.5)
release_chord()
got, data, grabbed_then = streamed.pop()
assert got is sessions[-1] and got.fed == len(data) > 0 and not grabbed_then, \
    "a dictation stopped early lost its live session"
print("✓ stopped while still opening: keyboard back, then the session gets the audio")

KeyboardHandler.stop()

# -- the cancel button ---------------------------------------------------------
import cairo  # noqa: E402
from loquivox.ui.recording_overlay import GtkOverlay  # noqa: E402

assert GtkOverlay.cancel_label_for("dictation")
assert GtkOverlay.cancel_label_for("talk") is None
assert GtkOverlay.cancel_label_for("ai") is None

label = GtkOverlay.cancel_label_for("dictation")
for style in ("pill", "classic"):
    for transcribing in (False, True):
        width = GtkOverlay.width(cancel=label)
        assert width > GtkOverlay.width()
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, width, CFG.OVERLAY_HEIGHT))
        rect = GtkOverlay.render_content(
            cr, width, CFG.OVERLAY_HEIGHT, scheme=CFG.COLOR_SCHEMES[CFG.DEFAULT_SCHEME],
            mode="dictation", text="x", bars=[0.0] * GtkOverlay.NUM_BARS, tick=0,
            font_family="Sans", transcribing=transcribing, style=style, cancel=label)
        x, y, w, h = rect
        assert CFG.OVERLAY_WIDTH - 10 <= x and x + w <= width and w > 30 and h >= 20, rect

overlay = GtkOverlay.__new__(GtkOverlay)     # no window
overlay._cancel_rect, overlay.choosing, overlay._closing = rect, False, False
hits = []
real = ModeHandler.cancel_active
ModeHandler.cancel_active = staticmethod(lambda: hits.append(1))
click = lambda px, py, button=1: overlay._on_click(None, SimpleNamespace(x=px, y=py, button=button))
click(x + w / 2, y + h / 2)
assert hits == [1], "a click on the button did not cancel"
click(5, 5)
click(x + w / 2, y + h / 2, button=3)
overlay.choosing = True
click(x + w / 2, y + h / 2)
assert hits == [1], "cancelled from outside the button, or under the chooser"
ModeHandler.cancel_active = real
print("✓ cancel button: dictation only, both styles, recording and transcribing")

print("\n✓ dictation grab checks pass")
