"""
Meeting mode: nothing is recorded before « they have been told », the companion
is silent until the end, the witness lives exactly as long as the capture, and a
lock or a sleep pauses until a click.

    python tests/test_meeting_mode.py

The real capture and transcription, with recorders that write zeros and a
stand-in whisper-cli: no microphone, no sound server, no window, no network.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import test_digest as digest  # noqa: E402
import test_meeting_transcribe as mtt  # noqa: E402

from loquivox.handlers import companion as comp  # noqa: E402
from loquivox.handlers import meeting as mm  # noqa: E402
from loquivox.handlers.keyboard import KeyboardHandler  # noqa: E402
from loquivox.platform import logind  # noqa: E402
from loquivox.services import meeting_capture as mc  # noqa: E402
from loquivox.services import meeting_transcribe as mt  # noqa: E402
from loquivox.state import STATE, SettingsManager  # noqa: E402

LOG: list = []        # what happened, in order: ("open", …) and the panel's views
PROCS: list = []


class _Recorders:
    """get_capture(): real processes, 0.1 s of zeros at a time."""
    fail = False

    def open(self, output, rate):
        LOG.append(("open", "others" if output else "me"))
        if self.fail:
            return None
        p = subprocess.Popen(["sh", "-c", "while head -c 3200 /dev/zero; do sleep 0.1; done"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        PROCS.append(p)
        return p


def running() -> int:
    return sum(p.poll() is None for p in PROCS)


class _Panel:
    """The views asked for, with the number of recorders alive at that moment."""
    visible = True

    def show(self, view, **_kw):
        LOG.append((view, running()))
        return self.visible

    def hide(self):
        LOG.append(("hidden", running()))

    def warn(self, text): pass

    def message(self, text, action=None): LOG.append(("message", text))


def views() -> list:
    return [name for name, _ in LOG if name not in ("open", "message")]


def said() -> list:
    return [text for name, text in LOG if name == "message"]


def opens() -> int:
    return sum(name == "open" for name, _ in LOG)


def make(presence_mode="active"):
    LOG.clear()
    PROCS.clear()
    _Recorders.fail, _Panel.visible = False, True
    mtt.install_fake()
    mc.get_capture = _Recorders
    c, heard = digest._setup()
    comp._companion = c
    c.bubble.say = lambda text: LOG.append(("message", text))
    c.bubble.restyle = lambda: None
    c.presence.release = lambda: setattr(c.presence, "listening", False)
    c.presence.resume = lambda: setattr(c.presence, "listening", True)
    c.presence.listening = presence_mode == "active"
    STATE.presence_mode = presence_mode
    SettingsManager.update("presence_mode", presence_mode)
    STATE.meeting = ""
    m = mm._mode = mm.MeetingMode(_Panel(), watch=False)
    return m, c, heard


def done(m) -> None:
    m.stop()
    m.settle()
    digest._teardown()
    comp._companion = mm._mode = None
    assert running() == 0 and STATE.meeting == ""


def test_nothing_is_recorded_before_they_have_been_told():
    m, _c, _ = make()
    root = mt.meetings_dir()
    before = set(root.iterdir()) if root.exists() else set()
    m.toggle()
    m.settle()
    time.sleep(0.5)
    assert views() == ["asking"] and opens() == 0 and not STATE.meeting, LOG
    assert (set(root.iterdir()) if root.exists() else set()) == before
    m.toggle()                                    # the key again: given up
    m.settle()
    assert views()[-1] == "hidden" and opens() == 0
    m.confirm()                                   # a late click on a closed panel
    m.settle()
    assert opens() == 0
    m.toggle()
    m.confirm()                                   # « they have been told »
    m.settle()
    assert opens() == 2 and running() == 2 and STATE.meeting == "recording"
    names = [name for name, _ in LOG]
    assert names.index("recording") < names.index("open"), "the witness comes first"
    done(m)


def test_silence_during_then_the_mode_before_and_one_summary():
    m, c, heard = make()
    try:
        m.toggle()
        m.settle()
        assert STATE.presence_mode == "active", "asking is not a meeting yet"
        m.confirm()
        m.settle()
        assert STATE.presence_mode == "silent" and not c.presence.listening
        assert SettingsManager.load()["presence_mode"] == "active", "not a preference"
        digest._feed("done A", "QUESTION B", "done C")
        c.ensure_mic()
        assert not c.announce_if_due() and not c.presence.listening
        for gesture in (c.on_wake, c.toggle_silence, c.click,
                        lambda: c.wake(force=True, cause="key"),
                        lambda: c.wake(cause="name"), lambda: c.wake(cause="follow_up")):
            gesture()
            assert STATE.presence_mode == "silent" and not STATE.companion_session, gesture
        assert any("meeting" in t.lower() for t in said()), "F7 and F8 say why"
        assert heard == []
        m.stop()
        m.settle()
        assert STATE.presence_mode == "active" and c.presence.listening
        assert c.announce_if_due() and len(heard) == 1, heard
        assert all(t in heard[0] for t in ("done A", "QUESTION B", "done C"))
    finally:
        done(m)


def test_a_user_already_silent_stays_silent():
    m, c, heard = make("silent")
    m.toggle(); m.confirm(); m.settle()
    digest._feed("done A", "done B")
    m.stop(); m.settle()
    assert STATE.presence_mode == "silent" and not c.announce_if_due() and heard == []
    done(m)


def test_a_mode_picked_in_the_meeting_is_for_after():
    m, c, _ = make()
    m.toggle(); m.confirm(); m.settle()
    c.set_mode("silent"); c.set_mode("off")
    assert STATE.presence_mode == "silent"
    m.stop(); m.settle()
    assert STATE.presence_mode == "off" and SettingsManager.load()["presence_mode"] == "off"
    done(m)


def test_the_witness_lives_as_long_as_the_capture():
    m, _c, _ = make()
    m.toggle(); m.confirm(); m.settle()
    assert ("recording", 0) in LOG and running() == 2
    m.stop(); m.settle()
    assert [x for x in LOG if x[0] == "hidden"] == [("hidden", 0)], "hidden before the capture ended"
    done(m)

    m, _c, _ = make()                             # no witness, no recording
    m.toggle(); m.settle()
    _Panel.visible = False
    m.confirm(); m.settle()
    assert opens() == 0 and not STATE.meeting and STATE.presence_mode == "active", LOG
    done(m)

    m, _c, _ = make()                             # the capture does not open
    _Recorders.fail = True
    m.toggle(); m.confirm(); m.settle()
    assert views()[-1] == "hidden" and not STATE.meeting and said(), LOG
    assert STATE.presence_mode == "active"
    done(m)


def test_lock_and_sleep_pause_until_a_click():
    for reason in ("lock", "sleep"):
        m, c, _ = make()
        fed: list = []
        m.toggle(); m.confirm(); m.settle()
        feed = m.meeting.transcriber.feed
        m.meeting.transcriber.feed = lambda t, at, s: (fed.append(at), feed(t, at, s))
        m.away(reason, True)
        m.settle()
        assert running() == 0 and STATE.meeting == "paused" and LOG[-1] == ("paused", 0), LOG
        c.set_away("lock", True)                  # what the companion does of the same signal
        m.away(reason, False)
        c.set_away("lock", False)
        m.settle()
        time.sleep(0.6)
        assert running() == 0 and opens() == 2, "it must not start again by itself"
        assert STATE.presence_mode == "silent", "still a meeting"
        fed.clear()
        m.resume(); m.settle()
        time.sleep(0.5)
        assert running() == 2 and STATE.meeting == "recording" and views()[-1] == "recording"
        assert fed and min(fed) > 0.5, "the clock of the lines counts the pause"
        m.away(reason, True)
        m.stop(); m.settle()                      # ended from the pause
        assert views()[-1] == "hidden" and STATE.presence_mode == "active"
        done(m)


def test_an_open_conversation():
    m, _c, _ = make()                             # the companion's: closed, then recorded
    m.toggle(); m.settle()
    STATE.companion_session = STATE.talk_active = True
    while not STATE.talk_click.empty():
        STATE.talk_click.get_nowait()
    m.confirm()
    time.sleep(0.4)
    assert STATE.talk_click.get_nowait() == "cancel" and opens() == 0, "still open"
    STATE.companion_session = STATE.talk_active = False
    m.settle()
    assert running() == 2
    done(m)
    m, _c, _ = make()                             # F4 / F6: theirs to end first
    m.toggle(); m.settle()
    STATE.talk_active = True
    m.confirm(); m.settle()
    STATE.talk_active = False
    assert opens() == 0 and said() and STATE.presence_mode == "active"
    m.confirm(); m.settle()                       # the panel was still there
    assert running() == 2
    done(m)


def test_the_keys():
    from loquivox.handlers.mode import ModeHandler
    from loquivox.services.audio import AudioService
    started: list = []
    real = ModeHandler.start_talk_session, AudioService.start_recording
    ModeHandler.start_talk_session = staticmethod(lambda **k: started.append("talk"))
    AudioService.start_recording = staticmethod(lambda **k: started.append("dictation"))
    m, _c, _ = make()
    try:
        KeyboardHandler._on_press("meeting")
        m.confirm(); m.settle()
        assert running() == 2
        for mode in ("ai", "talk", "dictation"):
            KeyboardHandler._on_press(mode)
        assert started == [] and len(said()) == 3, LOG
        KeyboardHandler._on_press("meeting")
        m.settle()
        assert running() == 0 and not STATE.meeting
        KeyboardHandler._on_press("ai")
        assert started == ["talk"]
    finally:
        ModeHandler.start_talk_session, AudioService.start_recording = map(staticmethod, real)
        done(m)


def test_two_meetings_in_the_same_second():
    mtt.install_fake()
    mc.get_capture = _Recorders
    meetings = [mt.Meeting() for _ in range(4)]
    assert len({x.folder for x in meetings}) == 4
    for x in meetings:
        x.stop()


def test_logind_tells_of_a_sleep_and_of_two_lock_watchers():
    from gi.repository import Gio, GLib
    subs: list = []

    class Bus:
        def call_sync(self, *_a):
            return GLib.Variant("(o)", ("/session/_31",))

        def signal_subscribe(self, _s, iface, member, path, _a, _f, cb, *_):
            subs.append((iface, member, path, cb))

    real, Gio.bus_get_sync = Gio.bus_get_sync, lambda *a: Bus()
    try:
        w, one, two, slept = logind.LogindAway(), [], [], []
        assert w.watch_lock(one.append) and w.watch_lock(two.append) and w.watch_sleep(slept.append)
    finally:
        Gio.bus_get_sync = real
    assert [s[:3] for s in subs] == [
        (logind.SESSION, None, "/session/_31"),
        (logind.BUS + ".Manager", "PrepareForSleep", logind.MANAGER)], subs
    subs[0][3](None, None, None, None, "Lock", None)
    for on in (True, False):
        subs[1][3](None, None, None, None, "PrepareForSleep", GLib.Variant("(b)", (on,)))
    assert one == two == [True] and slept == [True, False], (one, two, slept)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
