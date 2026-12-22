"""
Two states shown (Silent, Listening), the click on the bubble, refusals said on screen,
wake models listed by name, and why listening is suspended.

    python tests/test_two_states.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

import loquivox.config as config_module  # noqa: E402
from loquivox.handlers import companion as comp  # noqa: E402
from loquivox.state import STATE, SettingsManager  # noqa: E402
from test_companion import _Bubble, _make  # noqa: E402


class _Said(_Bubble):
    said: list = []

    def say(self, text):
        self.said.append(text)

    def restyle(self):
        pass


def _companion(**kw):
    c, log = _make(**kw)
    c.bubble = _Said(log)
    c.bubble.said = []
    STATE.recording = STATE.talk_active = STATE.companion_session = False
    while not STATE.talk_click.empty():
        STATE.talk_click.get_nowait()
    return c, log


def _toml(text):
    path = Path(_hermetic.HOME) / ".config" / "loquivox" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    config_module.reload_config()


def _until(predicate):
    for _ in range(200):
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


def test_the_defaults_and_a_written_choice():
    _toml("")
    cfg = config_module.CFG
    assert cfg.COMPANION_NAME_ANYWHERE and not cfg.COMPANION_ACTIVE_LISTENING
    assert cfg.COMPANION_CLICK_MODE == "silent"
    _toml('[companion]\nname_anywhere = false\nclick_mode = "talk"\nactive_listening = true\n')
    cfg = config_module.CFG
    assert not cfg.COMPANION_NAME_ANYWHERE and cfg.COMPANION_CLICK_MODE == "talk"
    assert cfg.COMPANION_ACTIVE_LISTENING
    _toml("")


def test_only_two_states_are_offered_and_off_is_a_setting():
    assert [m for m, _l in comp.MODES] == ["silent", "active"]
    c, log = _companion()
    c.set_mode("off")
    assert STATE.presence_mode == "off" and "release" in log
    STATE.presence_mode = "active"
    c.start_modes()
    assert STATE.presence_mode == "off", "switched off does not survive a restart"
    STATE.presence_mode = "active"


def test_active_listening_left_the_bubble_menu_and_the_tray():
    from loquivox.ui.tray import TrayManager
    c, _log = _companion()
    comp._companion = c
    try:
        labels = [e[1] for e in comp.bubble_menu()]
        assert labels[0] == "Talk now" and not any("active listening" in t.lower() for t in labels)
        menu = TrayManager._build_menu()
        tray = [i.get_child().get_text() for i in menu.get_children() if i.get_child()]
        assert "Active listening" not in tray and "Companion silence" in tray, tray
    finally:
        comp._companion = None


def test_the_default_click_is_unchanged():
    """Frozen: listening → silent, silent → listening, in a conversation → end it."""
    _toml("")
    c, log = _companion()
    c.click()
    assert STATE.presence_mode == "silent"
    c.click()
    assert STATE.presence_mode == "active"
    for mode in ("active", "silent"):
        STATE.presence_mode, STATE.companion_session = mode, True
        c.click()
        assert STATE.talk_click.get_nowait() == "finish" and STATE.presence_mode == mode
        STATE.companion_session = False
    assert "converse" not in log
    STATE.presence_mode = "active"


def test_a_click_set_to_talk_opens_even_in_silence():
    _toml('[companion]\nclick_mode = "talk"\n')
    try:
        c, log = _companion()
        STATE.presence_mode = "silent"
        c.click()
        _until(lambda: "bubble:silent" in log)
        assert "converse" in log and STATE.presence_mode == "silent", log
        STATE.companion_session = True
        c.click()
        assert STATE.talk_click.get_nowait() == "finish"
        STATE.companion_session = False
    finally:
        STATE.presence_mode = "active"
        _toml("")


def test_a_refused_opening_is_said():
    c, log = _companion()
    for setup, word in ((lambda: setattr(STATE, "recording", True), "dictation"),
                        (lambda: setattr(STATE, "talk_active", True), "conversation"),
                        (lambda: c._away.add("lock"), "locked")):
        setup()
        c.wake(force=True, cause="key")
        assert c.bubble.said and word in c.bubble.said[-1], (word, c.bubble.said)
        STATE.recording = STATE.talk_active = False
        c._away.clear()
    n = len(c.bubble.said)
    STATE.recording = True
    c.wake()                      # the wake word: nobody asked by hand, nothing shown
    STATE.recording = False
    assert len(c.bubble.said) == n and "converse" not in log


def test_the_note_is_a_window_that_holds_the_text():
    from loquivox.ui import companion_bubble as cb
    box = cb.note_widget("Microphone busy")
    labels, todo = [], [box]
    while todo:
        w = todo.pop()
        if isinstance(w, Gtk.Label):
            labels.append(w.get_text())
        elif isinstance(w, Gtk.Container):
            todo += w.get_children()
    assert labels == ["Microphone busy"]


def test_why_listening_is_suspended_is_in_the_menu():
    c, _log = _companion()
    comp._companion = c
    try:
        c.presence.wake_error = ""
        c._mic_busy = lambda: ""
        assert not c.suspended()
        c._mic_busy = lambda: "zen"
        assert "zen" in c.suspended()
        notes = [e[1] for e in comp.bubble_menu() if e[0] == "note"]
        assert notes and "zen" in notes[0], notes
        STATE.presence_mode = "silent"
        assert not c.suspended(), "silence is a state, not a suspension"
        STATE.presence_mode = "off"
        assert "Settings" in c.suspended()
        STATE.presence_mode = "active"
        c.presence.wake_error = "openwakeword unavailable (x)"
        assert "openwakeword" in c.suspended()
    finally:
        STATE.presence_mode = "active"
        comp._companion = None


def test_our_wake_models_are_listed_with_readable_names():
    data = Path(_hermetic.HOME) / "data"
    wake = data / "loquivox" / "wake"
    wake.mkdir(parents=True, exist_ok=True)
    for name in ("he_vega", "he_vega_voix", "he_zephyr"):
        (wake / f"{name}.onnx").write_bytes(b"")
    old = os.environ.get("XDG_DATA_HOME")
    os.environ["XDG_DATA_HOME"] = str(data)
    try:
        current = str(wake / "he_vega.onnx")
        choices = comp.wake_choices(current)
        assert choices.count(current) == 1 and choices[:len(comp.WAKE_WORDS)] == list(comp.WAKE_WORDS)
        assert [comp.wake_label(c) for c in choices[len(comp.WAKE_WORDS):]] == [
            "Hé Véga", "Hé Véga (my voice)", "Hé Zéphyr"]
        STATE.companion_session = False
        sub = next(e for e in comp.bubble_menu() if e[0] == "sub")
        assert "Hé Véga" in [t for t, _a, _cb in sub[2]]
        assert "Loquivox" in sub[3], "the names it answers to are not shown"
    finally:
        if old is None:
            del os.environ["XDG_DATA_HOME"]
        else:
            os.environ["XDG_DATA_HOME"] = old


def test_the_note_is_placed_beside_the_bubble():
    """``say`` runs end to end; the window itself is never shown here."""
    from loquivox.ui import companion_bubble as cb
    bubble = cb.CompanionBubble.__new__(cb.CompanionBubble)
    bubble._wl, bubble._note, bubble._pos, bubble._w = False, None, (20, 40), 120
    bubble._docked, bubble._edge = False, "right"
    bubble._sp = dict(dock=cb.Spring(0.0))
    bubble._screen_size = lambda: (1920, 1080)
    show, cb.Gtk.Window.show_all = cb.Gtk.Window.show_all, lambda self: None
    try:
        cb.CompanionBubble.say.__wrapped__(bubble, "one")
        first = bubble._note
        cb.CompanionBubble.say.__wrapped__(bubble, "two")
        assert bubble._note is not first
        bubble._note.destroy()
    finally:
        cb.Gtk.Window.show_all = show


def test_the_experimental_option_starts_without_ending_the_silence():
    from loquivox.services import addressee
    real = addressee.start
    addressee.start = lambda model: None
    try:
        c, _log = _companion()
        c.presence.drop_utterance = lambda why: None
        STATE.presence_mode = "silent"
        c.set_listening(True)
        assert STATE.active_listening and STATE.presence_mode == "silent"
        c.set_listening(False)
        assert not STATE.active_listening
    finally:
        addressee.start = real
        STATE.presence_mode = "active"


def test_the_judge_gets_the_model_typed_in_the_same_apply():
    """The option ticked and the model typed, one Apply: whichever writer runs first."""
    from loquivox.services import addressee
    from loquivox.ui.settings_dialog import SettingsDialog
    real = addressee.start, addressee.stop
    started: list = []
    addressee.start = started.append
    addressee.stop = lambda: None
    c, _log = _companion()
    c.presence.drop_utterance = lambda why: None
    comp._companion = c
    try:
        SettingsDialog.show()
        cls = SettingsDialog
        writers = (cls._on_apply_companion, cls._on_apply_advanced)
        for n, order in enumerate((writers, writers[::-1])):
            _toml("")
            c.set_listening(False)
            started.clear()
            cls._comp_guess.set_active(True)
            cls._adv_listen_model.set_text(f"/models/judge{n}.gguf")
            for write in order:
                write(None)
            assert STATE.active_listening
            assert started[-1:] == [f"/models/judge{n}.gguf"], (order, started)
            for write in order:        # nothing changed: the judge is not restarted
                count = len(started)
                write(None)
                assert len(started) == count, started
        cls._adv_listen_model.set_text("/models/other.gguf")   # changed while on
        cls._apply_all(None)
        assert started[-1] == "/models/other.gguf", started
    finally:
        c.set_listening(False)
        addressee.start, addressee.stop = real
        comp._companion = None
        if SettingsDialog._instance:
            SettingsDialog._instance.destroy()
        _toml("")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
