"""
Meeting mode: started and stopped by hand (bubble menu, « meeting » hotkey).

    off → asking → recording ⇄ paused → off

``asking`` shows the sentence to paste in the call's chat; nothing is captured,
and no file made, before the click on « they have been told ». From that click
the companion is silent (``set_away("meeting")``: no wake word, no follow-up, no
announcement; what it holds is summarised afterwards) and F4, F6 and the
dictation are refused: they would send the room's sound to a cloud engine.

The witness (``ui/meeting_panel.py``) is on screen before the capture opens and
until it has ended: no witness, no recording. A locked screen would hide it and
a sleep breaks the call, so both PAUSE; only a click starts it again.

Once ended and transcribed, the notes are drafted beside (``services/meeting_notes``),
and a message says when they are ready; ``ui/meetings_window.py`` reads, sends, deletes.

Every step runs on one worker thread, in the order asked: the keyboard listener,
the GTK thread and the bus only queue. ``STATE.meeting`` is what the rest reads:
"" / "starting" / "recording" / "paused".
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Optional

from gi.repository import GLib

from loquivox.handlers import companion
from loquivox.i18n import N_, _
from loquivox.services import meeting_capture as mc
from loquivox.services import meeting_notes as mn
from loquivox.services import meeting_transcribe as mt
from loquivox.state import STATE

#: how a draft ended, by ``NotesDesk``'s outcome
OUTCOMES = {
    "ready": N_("The meeting's notes are ready: a draft to read over."),
    "postponed": N_("The meeting's notes are postponed: not enough free memory. They will be "
                    "drafted when there is, and the transcript is kept."),
    "memory": N_("The meeting's notes were given up: the computer ran short of memory. "
                 "The transcript is kept."),
    "no_model": N_("No model is set to draft the meeting's notes on this computer (Settings → "
                   "Tools → Meetings). The transcript is kept."),
    "empty": N_("Nothing was said in this meeting: there are no notes to draft."),
    "long": N_("This meeting is too long for the model of this computer. The transcript is kept."),
    "engine": N_("The model did not answer: no notes were drafted. The transcript is kept."),
    "unreadable": N_("The model's answer could not be read: no notes were drafted. "
                     "The transcript is kept."),
}

CLOSE_WAIT = 10.0   # s for the companion's conversation to end before giving up


class MeetingMode:
    def __init__(self, panel, watch: bool = True) -> None:
        self.panel = panel
        self.meeting: Optional[mt.Meeting] = None
        self._asking = False
        self._tracks: dict = {}
        self._finishing: list = []
        self.notes = mn.NotesDesk(on_change=refresh_window, on_end=self._notes_ended)
        self._steps: queue.Queue = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()
        if watch:
            self._do(self._watch)

    # -- asked from any thread --------------------------------------------------
    def toggle(self) -> None:
        self._do(self._toggle)

    def confirm(self) -> None:
        """« They have been told »: the only way to a recording."""
        self._do(self._confirm)

    def stop(self) -> None:
        self._do(self._stop)

    def resume(self) -> None:
        self._do(self._resume)

    def away(self, reason: str, on: bool) -> None:
        """The screen locks or the computer sleeps. The return is nobody's click: ignored."""
        if on:
            self._do(lambda: self._pause(reason))

    def refuse(self) -> None:
        self.panel.message(_("Not during a meeting: dictation and conversations are off until it ends."))

    def settle(self) -> None:
        """Wait until all that was asked is done, transcripts included (tests)."""
        self._steps.join()
        for thread in self._finishing:
            thread.join()

    # -- the worker ---------------------------------------------------------------
    def _do(self, step: Callable[[], None]) -> None:
        self._steps.put(step)

    def _work(self) -> None:
        while True:
            step = self._steps.get()
            try:
                step()
            except Exception as e:
                print(f"⚠️  Meeting: {type(e).__name__}: {e}")
            finally:
                self._steps.task_done()

    def _watch(self) -> None:
        from loquivox.platform import get_away
        away = get_away()
        away.watch_lock(lambda on: self.away("lock", on))
        away.watch_sleep(lambda on: self.away("sleep", on))

    def _toggle(self) -> None:
        if self._asking or STATE.meeting:
            self._stop()
            return
        try:
            mt.meeting_backend()   # said before anyone is told anything
        except RuntimeError as e:
            print(f"⚠️  Meeting: {e}")
            self.panel.message(_("Meeting notes need the local engine and its model: "
                                 "Settings → Tools → Meetings."))
            return
        self._asking = True
        self.panel.show("asking")

    def _confirm(self) -> None:
        if not self._asking:
            return
        if STATE.recording or (STATE.talk_active and not STATE.companion_session):
            self.panel.message(_("End the dictation or the conversation in progress first."))
            return   # the panel stays: one more click once it is over
        self._asking = False
        self._state("starting")
        companion.set_meeting(True)
        try:
            end = time.monotonic() + CLOSE_WAIT   # its microphone is open to the cloud
            while STATE.companion_session or STATE.talk_active or STATE.recording:
                if time.monotonic() > end:
                    raise RuntimeError("a conversation did not close")
                time.sleep(0.05)
            self._tracks = {}
            self.meeting = mt.Meeting(self._on_track)
            self._witness()
            self.meeting.start()
        except Exception as e:
            print(f"⚠️  Meeting: not started ({type(e).__name__}: {e})")
            if self.meeting is not None:
                self.meeting.stop()
            self._end()
            self.panel.message(_("The meeting did not start and nothing was recorded. "
                                 "The log says why (Settings → Support)."))
            return
        print("🎙️  Meeting: recording")

    def _witness(self) -> None:
        self._state("recording")
        if not self.panel.show("recording", since=self.meeting.transcriber.started):
            raise RuntimeError("the recording sign cannot be shown")

    def _pause(self, reason: str) -> None:
        if STATE.meeting != "recording":
            return
        self.meeting.pause()
        self._state("paused")
        self._tracks = {}
        self.panel.show("paused", reason=reason)
        print(f"🎙️  Meeting: paused ({reason})")

    def _resume(self) -> None:
        if STATE.meeting != "paused":
            return
        try:
            self._witness()
            self.meeting.resume()
        except Exception as e:
            print(f"⚠️  Meeting: not resumed ({type(e).__name__}: {e})")
            self.meeting.pause()
            self._state("paused")
            self.panel.show("paused", reason="error")
            return
        print("🎙️  Meeting: recording again")

    def _stop(self) -> None:
        if self._asking:
            self._asking = False
            self.panel.hide()
            return
        if not STATE.meeting:
            return
        meeting = self.meeting
        meeting.pause()   # the capture ends here, the last sentences are written beside
        self._end()
        print("🎙️  Meeting: ended")
        self.panel.message(_("Meeting ended: nothing is recorded any more. "
                             "The last sentences are being written."))
        thread = threading.Thread(target=self._finish, args=(meeting,), daemon=True)
        self._finishing = [t for t in self._finishing if t.is_alive()] + [thread]
        thread.start()

    def _finish(self, meeting) -> None:
        meeting.stop()
        text = _("The meeting is written down.")
        if meeting.transcriber.failed:
            text += "\n" + _("Sentences that could not be transcribed: {n}").format(
                n=meeting.transcriber.failed)
        if mn.local_model() is None:
            self.panel.message(f"{text}\n{_(OUTCOMES['no_model'])}",
                               action=(_("Open"), lambda: open_window(meeting.folder)))
            refresh_window()
            return
        self.panel.message(text + "\n" + _(
            "Its notes are being drafted on this computer: it can take ten minutes or more, "
            "and a message will say when they are ready."))
        self.notes.write(meeting.folder)

    def _notes_ended(self, folder, outcome: str) -> None:
        self.panel.message(_(OUTCOMES[outcome]), action=(_("Open"), lambda: open_window(folder)))

    def _end(self) -> None:
        self.meeting = None
        self._state("")
        self.panel.hide()
        companion.set_meeting(False)

    def _state(self, state: str) -> None:
        STATE.meeting = state
        GLib.idle_add(companion.restyle)   # the red dot of the bubble
        from loquivox.ui.tray import TrayManager  # lazy: GTK
        TrayManager.refresh_icon()

    def _on_track(self, track: str, state: str) -> None:
        """Capture thread: a track that gives nothing is said on the witness."""
        self._tracks[track] = state
        lost = []
        if self._tracks.get("me", mc.OK) != mc.OK:
            lost.append(_("Nothing from your microphone."))
        if self._tracks.get("others", mc.OK) != mc.OK:
            lost.append(_("Nothing heard from the others."))
        self.panel.warn(" ".join(lost))


_mode: Optional[MeetingMode] = None
_lock = threading.Lock()


def _get() -> MeetingMode:
    global _mode
    with _lock:
        if _mode is None:
            from loquivox.ui.meeting_panel import MeetingPanel  # lazy: GTK
            panel = MeetingPanel(on_confirm=lambda: _get().confirm(),
                                 on_stop=lambda: _get().stop(),
                                 on_resume=lambda: _get().resume())
            _mode = MeetingMode(panel)
        return _mode


def toggle() -> None:
    """The hotkey and the bubble's menu: open the panel, close it, or end the meeting."""
    _get().toggle()


def refuse() -> None:
    _get().refuse()


def notes() -> mn.NotesDesk:
    return _get().notes


def refresh_window() -> None:
    def run() -> bool:
        from loquivox.ui.meetings_window import MeetingsWindow  # lazy: GTK
        MeetingsWindow.refresh()
        return False
    GLib.idle_add(run)


def open_window(folder=None) -> None:
    """The meetings kept, on ``folder``'s one if given."""
    def run() -> bool:
        from loquivox.ui.meetings_window import MeetingsWindow  # lazy: GTK
        MeetingsWindow.show(folder)
        return False
    GLib.idle_add(run)


def menu_label() -> str:
    return _("End the meeting") if STATE.meeting else _("Take notes of a meeting…")
