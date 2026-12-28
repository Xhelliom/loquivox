"""
The meetings kept on this machine: read the notes or the transcript, draft them
again here, send ONE meeting to the agent's cloud model, delete one for good.

Sending and deleting are asked twice, in the window itself: the first click only
says what would happen, the second does it.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable, Optional

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Pango

from loquivox.i18n import N_, _
from loquivox.services import meeting_notes as mn
from loquivox.services import meeting_transcribe as mt

#: a meeting's line in the list, by ``NotesDesk.state``; "" is told by the files
STATES = {
    "queued": N_("Notes: soon"),
    "writing": N_("Notes being drafted here…"),
    "sending": N_("Sent, waiting for the notes…"),
    "postponed": N_("Notes postponed: not enough memory"),
    "memory": N_("No notes: short of memory"),
    "no_model": N_("No notes: no model set"),
    "empty": N_("Nothing was said"),
    "long": N_("No notes: too long for the local model"),
    "engine": N_("No notes: the model did not answer"),
    "unreadable": N_("No notes: unreadable answer"),
}


class MeetingsWindow:
    _instance: Optional[Gtk.Window] = None

    # -- GTK thread ------------------------------------------------------------------
    @classmethod
    def show(cls, folder: Optional[Path] = None) -> None:
        if cls._instance is None:
            cls._folder: Optional[Path] = None
            cls._transcript = False
            cls._shown = None
            cls._build()
        cls._folder = folder or cls._folder
        if folder is not None:
            cls._transcript = False
        cls.refresh()
        cls._instance.present()

    @classmethod
    def refresh(cls) -> None:
        """What is on disk, and where each draft is."""
        if cls._instance is None:
            return
        from loquivox.handlers import meeting
        cls._desk = meeting.notes()
        records = mn.records()
        if cls._folder not in [r.folder for r in records]:
            cls._folder = records[0].folder if records else None
        cls._filling = True
        for row in cls._list.get_children():
            cls._list.remove(row)
        for record in records:
            cls._list.add(cls._row(record))
        cls._list.show_all()
        for row in cls._list.get_children():
            if row.record.folder == cls._folder:
                cls._list.select_row(row)
        cls._filling = False
        cls._show_record()

    @classmethod
    def _build(cls) -> None:
        win = cls._instance = Gtk.Window(title=_("Loquivox — Past meetings"))
        win.set_default_size(880, 560)
        win.set_position(Gtk.WindowPosition.CENTER)
        win.connect("destroy", cls._on_destroy)

        cls._list = Gtk.ListBox()
        empty = cls._text(_("No meeting yet."), dim=True)
        empty.show()
        cls._list.set_placeholder(empty)
        cls._list.connect("row-selected", cls._on_select)
        side = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        side.set_size_request(270, -1)
        side.add(cls._list)

        cls._which = Gtk.Box()
        cls._which.get_style_context().add_class("linked")
        cls._which.set_halign(Gtk.Align.START)
        cls._notes_tab = Gtk.RadioButton.new_with_label(None, _("Notes"))
        cls._transcript_tab = Gtk.RadioButton.new_with_label_from_widget(
            cls._notes_tab, _("Transcript"))
        for button in (cls._notes_tab, cls._transcript_tab):
            button.set_mode(False)       # drawn as a button
            cls._which.add(button)
        cls._transcript_tab.connect("toggled", cls._on_which)

        cls._view = Gtk.TextView(editable=False, cursor_visible=False,
                                 wrap_mode=Gtk.WrapMode.WORD_CHAR, pixels_below_lines=4)
        for m in ("top", "bottom", "left", "right"):
            getattr(cls._view, f"set_{m}_margin")(14)
        cls._tags = {
            "title": cls._view.get_buffer().create_tag("title", weight=Pango.Weight.BOLD, scale=1.3),
            "head": cls._view.get_buffer().create_tag(
                "head", weight=Pango.Weight.BOLD, scale=1.1, pixels_above_lines=10),
            "quote": cls._view.get_buffer().create_tag("quote", style=Pango.Style.ITALIC),
            "item": cls._view.get_buffer().create_tag("item", left_margin=26, indent=-12),
            "bold": cls._view.get_buffer().create_tag("bold", weight=Pango.Weight.BOLD),
        }
        cls._scroll = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        cls._scroll.add(cls._view)

        cls._bar = Gtk.Box(spacing=8)     # the actions, or the question one of them asks

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.pack_start(cls._which, False, False, 0)
        page.pack_start(cls._scroll, True, True, 0)
        page.pack_start(cls._bar, False, False, 0)
        root = Gtk.Box(spacing=12)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(12)
        root.pack_start(side, False, False, 0)
        root.pack_start(page, True, True, 0)
        win.add(root)
        win.show_all()

    @staticmethod
    def _text(text: str, dim: bool = False, chars: int = 0) -> Gtk.Label:
        label = Gtk.Label(label=text, xalign=0)
        if dim:
            label.get_style_context().add_class("dim-label")
        if chars:
            label.set_line_wrap(True)
            label.set_max_width_chars(chars)
        return label

    @classmethod
    def _row(cls, record: mn.Record) -> Gtk.ListBoxRow:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=8)
        when = record.day.strftime("%d/%m/%Y · %H:%M")
        box.add(cls._text(f"{when} · {record.minutes} min"))
        state = cls._desk.state(record.folder)
        if record.folder in mt.OPEN:
            line = _("Being written down…")
        elif state:
            line = _(STATES[state])
        else:
            line = _("Notes ready") if record.notes else _("No notes yet")
        note = cls._text(line, dim=True)
        note.set_ellipsize(Pango.EllipsizeMode.END)
        box.add(note)
        row = Gtk.ListBoxRow()
        row.record = record
        row.add(box)
        return row

    # -- the meeting on the right ----------------------------------------------------------
    @classmethod
    def _show_record(cls) -> None:
        folder = cls._folder
        cls._which.set_sensitive(folder is not None)
        text = ""
        if folder is not None:
            notes = mn._read(folder / "notes.md")
            cls._notes_tab.set_sensitive(bool(notes))
            transcript = cls._transcript or not notes
            cls._filling = True
            (cls._transcript_tab if transcript else cls._notes_tab).set_active(True)
            cls._filling = False
            text = mn._read(folder / "transcript.md") if transcript else notes
        if text != cls._shown:      # else a refresh would lose the reader's place
            cls._shown = text
            cls._fill(text)
        cls._actions()

    @classmethod
    def _fill(cls, text: str) -> None:
        buf = cls._view.get_buffer()
        buf.set_text("")
        for line in text.splitlines():
            tag = ""
            for start, name in (("## ", "head"), ("# ", "title"), ("> ", "quote")):
                if line.startswith(start):
                    line, tag = line[len(start):], name
                    break
            if line.startswith("- "):
                line, tag = "• " + line[2:], "item"
            elif not line:
                continue
            for i, part in enumerate(line.split("**")):
                tags = [cls._tags[t] for t in (tag, "bold" if i % 2 else "") if t]
                buf.insert_with_tags(buf.get_end_iter(), part, *tags)
            buf.insert(buf.get_end_iter(), "\n")
        cls._scroll.get_vadjustment().set_value(0)

    @classmethod
    def _clear_bar(cls) -> None:
        for child in cls._bar.get_children():
            cls._bar.remove(child)

    @classmethod
    def _button(cls, label: str, do: Callable[[], None], end: bool = False, css: str = "") -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.set_valign(Gtk.Align.CENTER)
        if css:
            button.get_style_context().add_class(css)
        button.connect("clicked", lambda _b: do())
        (cls._bar.pack_end if end else cls._bar.pack_start)(button, False, False, 0)
        return button

    @classmethod
    def _actions(cls) -> None:
        cls._clear_bar()
        folder = cls._folder
        if folder is None:
            return
        open_ = folder in mt.OPEN
        busy = open_ or cls._desk.state(folder) in ("queued", "writing", "sending")
        notes = (folder / "notes.md").is_file()
        here = cls._button(_("Draft again here") if notes else _("Draft the notes here"),
                           lambda: cls._desk.write(folder))
        here.set_sensitive(not busy)
        here.set_tooltip_text(_("On this computer: nothing leaves it"))
        send = cls._button(_("Send for better notes…"), lambda: cls._ask_send(folder))
        send.set_sensitive(not open_ and cls._desk.state(folder) != "sending")
        delete = cls._button(_("Delete…"), lambda: cls._ask_delete(folder), end=True)
        delete.set_sensitive(not open_)
        cls._button(_("Open the folder"), lambda: subprocess.Popen(["xdg-open", str(folder)]), end=True)
        cls._bar.show_all()

    @classmethod
    def _ask(cls, question: str, yes: str, do: Callable[[], None]) -> None:
        cls._clear_bar()
        cls._bar.pack_start(cls._text(question, chars=60), True, True, 0)
        cls._button(yes, do, end=True, css="destructive-action")
        cls._button(_("Cancel"), cls._actions, end=True)
        cls._bar.show_all()

    @classmethod
    def _ask_send(cls, folder: Path) -> None:
        provider, model = mn.agent_name()
        cls._ask(_("All the text of this meeting, what the others said included, will leave this "
                   "computer for {provider} ({model}). Only this meeting.").format(
                       provider=provider.capitalize(), model=model),
                 _("Send this meeting"), lambda: cls._desk.send(folder))

    @classmethod
    def _ask_delete(cls, folder: Path) -> None:
        cls._ask(_("The notes and the transcript of this meeting will be erased for good."),
                 _("Delete this meeting"), lambda: cls._desk.delete(folder))

    @classmethod
    def _on_select(cls, _list, row) -> None:
        if row is not None and not cls._filling:
            cls._folder, cls._transcript = row.record.folder, False
            cls._show_record()

    @classmethod
    def _on_which(cls, button) -> None:
        if not cls._filling:
            cls._transcript = button.get_active()
            cls._show_record()

    @classmethod
    def _on_destroy(cls, _win) -> None:
        cls._instance = None
