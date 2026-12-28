"""
What a meeting shows, at the top of the screen and above everything, full-screen
windows included: the sentence that tells the others, then the witness — a red
dot, the time, « End » — for as long as the capture runs, or why it is paused.

``show`` answers whether the view is really on screen: the caller records
nothing without it. A window the compositor closes (a monitor unplugged) is put
back within a second. It never takes the keyboard: the mouse is enough.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional, Tuple

from loquivox.decorators import run_on_main_thread
from loquivox.i18n import N_, _
from loquivox.platform import SESSION_TYPE, get_clipboard
from loquivox.ui.recording_overlay import HAS_LAYER_SHELL

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, GLib, Gtk

if HAS_LAYER_SHELL:
    from gi.repository import GtkLayerShell

TOP = 12                    # px under the bars; a message goes below the panel
NOTE_SEC = 10
ACTION_SEC = 60
SHOW_WAIT = 3.0             # s for a view to be on screen

#: what the user pastes in the call's chat
ANNOUNCE = N_("I am taking notes of this meeting with a tool on my own computer: it writes down "
              "what is said and does not keep the sound. Tell me if you would rather I did not.")
_WHY = {"lock": N_("Meeting paused: the screen was locked."),
        "sleep": N_("Meeting paused: the computer went to sleep."),
        "error": N_("Meeting paused: the sound could not be captured again.")}

CSS = b"""
.meeting { background-color: #1d1f24; color: #f2f3f5; border-radius: 14px;
           border: 1px solid rgba(255,255,255,0.16); padding: 10px 16px; }
.meeting label { color: #f2f3f5; }
.meeting .dim { color: #b4b8c0; font-size: 90%; }
.meeting .title { font-weight: bold; }
.meeting .quote { background-color: #2b2e35; border-radius: 8px; padding: 10px; }
.meeting .dot { color: #ff4d4f; font-size: 130%; }
.meeting button { background: #3a3e47; border: 1px solid rgba(255,255,255,0.18);
                  border-radius: 8px; box-shadow: none; text-shadow: none; padding: 5px 14px; }
.meeting button:hover { background: #4a4f5a; }
.meeting button.suggested-action { background: #2f7de1; }
.meeting button.suggested-action:hover { background: #4a90ea; }
.meeting .time { font-weight: bold; font-feature-settings: "tnum"; }
"""


def clock(seconds: float) -> str:
    m, s = divmod(max(0, int(seconds)), 60)
    return f"{m // 60}:{m % 60:02}:{s:02}" if m >= 60 else f"{m:02}:{s:02}"


def _label(text: str, css: str = "", chars: int = 0) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0)
    if chars:
        label.set_line_wrap(True)
        label.set_width_chars(min(chars, len(text)))   # else GTK wraps far narrower
        label.set_max_width_chars(chars)
    if css:
        label.get_style_context().add_class(css)
    return label


def _button(text: str, on_click: Callable[[], None], main: bool = False) -> Gtk.Button:
    button = Gtk.Button(label=text)
    button.set_valign(Gtk.Align.CENTER)
    if main:
        button.get_style_context().add_class("suggested-action")
    button.connect("clicked", lambda _b: on_click())
    return button


class MeetingPanel:
    def __init__(self, on_confirm: Callable[[], None], on_stop: Callable[[], None],
                 on_resume: Callable[[], None]) -> None:
        self._on_confirm, self._on_stop, self._on_resume = on_confirm, on_stop, on_resume
        self._win: Optional[Gtk.Window] = None
        self._note: Optional[Gtk.Window] = None
        self._view, self._args = "", {}
        self._time = self._warning = None
        self._timer = 0

    # -- from any thread but GTK's ------------------------------------------------
    def show(self, view: str, **args) -> bool:
        """Put ``view`` (asking, recording, paused) on screen; False if it is not there."""
        there = threading.Event()

        def run() -> bool:
            try:
                self._view, self._args = view, args
                self._open(there)
            except Exception as e:
                print(f"⚠️  Meeting panel: {e}")
            return False
        GLib.idle_add(run)
        return there.wait(SHOW_WAIT)

    @run_on_main_thread
    def hide(self) -> None:
        self._view = ""
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._close()

    @run_on_main_thread
    def warn(self, text: str) -> None:
        """A line on the witness, "" to clear it."""
        if self._view == "recording" and self._warning is not None:
            self._warning.set_text(text)
            self._warning.set_visible(bool(text))

    @run_on_main_thread
    def message(self, text: str, action: Optional[Tuple[str, Callable[[], None]]] = None) -> None:
        """A sentence that leaves by itself, beside whatever is shown; with an
        ``action`` (label, callback) it has a button and stays longer."""
        if self._note is not None:
            self._note.destroy()
        below = self._win.get_allocated_height() + 8 if self._win is not None else 0
        row = Gtk.Box(spacing=12)
        row.add(_label(text, chars=60))
        win = self._note = self._window(row, TOP + below)
        if action:
            def act() -> None:
                gone()
                action[1]()
            row.pack_end(_button("✕", lambda: gone()), False, False, 0)
            row.pack_end(_button(action[0], act, main=True), False, False, 0)
        win.show_all()

        def gone() -> bool:
            if self._note is win:
                self._note = None
                win.destroy()
            return False
        GLib.timeout_add_seconds(ACTION_SEC if action else NOTE_SEC, gone)

    # -- GTK thread -----------------------------------------------------------------
    def _close(self) -> None:
        win, self._win, self._time, self._warning = self._win, None, None, None
        if win is not None:
            win.destroy()

    def _open(self, there: Optional[threading.Event] = None) -> None:
        self._close()
        win = self._window(getattr(self, f"_{self._view}")(**self._args), TOP)
        if there is not None:
            win.connect("map-event", lambda *_a: there.set())
        win.connect("destroy", self._lost)
        self._win = win
        win.show_all()
        if self._warning is not None:
            self._warning.hide()
        if not self._timer:
            self._timer = GLib.timeout_add(1000, self._tick)

    def _lost(self, win: Gtk.Window) -> None:
        if self._win is win:      # not by us: the next tick puts it back
            self._win = None

    def _tick(self) -> bool:
        if self._win is None:
            try:
                self._open()
            except Exception as e:     # never a recording without its sign
                print(f"⚠️  Meeting panel lost: {e}")
                self._on_stop()
        if self._time is not None:
            self._time.set_text(clock(time.time() - self._args["since"]))
        return True

    def _window(self, child: Gtk.Widget, top: int) -> Gtk.Window:
        layer = HAS_LAYER_SHELL and SESSION_TYPE == "wayland"
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL if layer else Gtk.WindowType.POPUP)
        win.set_accept_focus(False)
        win.set_decorated(False)
        win.set_app_paintable(True)
        visual = win.get_screen().get_rgba_visual()
        if visual:
            win.set_visual(visual)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        box = Gtk.Box()
        box.get_style_context().add_class("meeting")
        box.add(child)
        win.add(box)
        if layer:
            GtkLayerShell.init_for_window(win)
            GtkLayerShell.set_layer(win, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_namespace(win, "loquivox-meeting")
            GtkLayerShell.set_keyboard_mode(win, GtkLayerShell.KeyboardMode.NONE)
            GtkLayerShell.set_anchor(win, GtkLayerShell.Edge.TOP, True)
            GtkLayerShell.set_margin(win, GtkLayerShell.Edge.TOP, top)
        else:
            win.set_keep_above(True)
            win.connect("size-allocate", lambda w, a: w.move(
                (w.get_screen().get_width() - a.width) // 2, top))
        return win

    # -- the views ------------------------------------------------------------------
    def _asking(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add(_label(_("Tell the others before taking notes"), "title"))
        box.add(_label(_("Paste this sentence in the meeting's chat, or say it:"), chars=60))
        box.add(_label(_(ANNOUNCE), "quote", chars=60))
        copy = Gtk.Button(label=_("Copy the sentence"))
        copy.set_halign(Gtk.Align.START)

        def copied(_b) -> None:
            threading.Thread(target=get_clipboard().copy, args=(_(ANNOUNCE),), daemon=True).start()
            copy.set_label(_("Copied ✓"))
        copy.connect("clicked", copied)
        box.add(copy)
        box.add(_label(_("Your microphone and everything this computer plays will be written down, "
                         "on this machine only. Headphones are advised. The companion stays silent "
                         "until the end."), "dim", chars=66))
        box.add(_label(_("If the screen locks or the computer goes to sleep, the recording pauses, "
                         "and only your click starts it again."), "dim", chars=66))
        row = Gtk.Box(spacing=8)
        row.pack_end(_button(_("They have been told: record"), self._on_confirm, main=True),
                     False, False, 0)
        row.pack_end(_button(_("Do not record"), self._on_stop), False, False, 0)
        box.add(row)
        return box

    def _recording(self, since: float) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        row = Gtk.Box(spacing=10)
        row.add(_label("●", "dot"))
        row.add(_label(_("Meeting being recorded")))
        self._time = _label(clock(time.time() - since), "time")
        row.add(self._time)
        row.pack_end(_button(_("End"), self._on_stop), False, False, 0)
        box.add(row)
        self._warning = _label("", "dim", chars=50)
        box.add(self._warning)
        return box

    def _paused(self, reason: str) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add(_label(_(_WHY[reason]), "title"))
        box.add(_label(_("Nothing is being recorded.")))
        row = Gtk.Box(spacing=8)
        row.pack_end(_button(_("Resume"), self._on_resume, main=True), False, False, 0)
        row.pack_end(_button(_("End the meeting"), self._on_stop), False, False, 0)
        box.add(row)
        return box
