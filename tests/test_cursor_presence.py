"""
The cursor stays from the first desktop tool of a request to its end, offline: no
niri, no driver, no screen (the window and the clock of the cursor are fakes).

    python tests/test_cursor_presence.py

On a real surface: tests/bench_desktop_presence.py, in a private niri.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import contextlib
import io
import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import loquivox.config as config_module  # noqa: E402
import loquivox.managers.chat as chat_module  # noqa: E402
from loquivox.services import desktop, interrupt, plugins  # noqa: E402
from loquivox.services.ai import AIService  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402
from loquivox.ui import companion_cursor as cc  # noqa: E402

EDITOR = "org.gnome.TextEditor"
notes: list = []
chat_module.ChatManager.add_message = staticmethod(
    lambda role, text, *a, **k: notes.append(text) if role == "note" else None)
config_module.CFG = replace(config_module.CFG, DESKTOP=True, DESKTOP_MODE="only", DESKTOP_APPS=(EDITOR,),
                            DESKTOP_CURSOR=True, DESKTOP_CONFIRM="never")

# ------------------------------------------------------------ a fake desktop
window = {"id": 1, "pid": 11, "app_id": EDITOR, "title": "doc", "is_focused": True, "is_floating": False,
          "workspace_id": 1, "focus_timestamp": {"secs": 1, "nanos": 0},
          "layout": {"window_size": [900, 600], "tile_pos_in_workspace_view": [10, 20]}}
button = ["button", "Nouvel onglet", 90, 0, 34, 34]


def niri(*args):
    place = {"x": 0, "y": 0, "width": 1920, "height": 1080}
    return {"windows": [dict(window)], "focused-window": dict(window),
            "layers": [{"namespace": "loquivox-cursor"}] if getattr(desktop.PILOT.cursor, "visible", 0) else [],
            "workspaces": [{"id": 1, "output": "A"}], "outputs": {"A": {"logical": place}},
            "focused-output": {"logical": place}}.get(args[0])


class Driver:
    broken = False
    sent: list = []
    alive = True

    def __init__(self, guard, limit=30.0):
        self.guard = guard

    def call(self, name, **args):
        self.guard()
        if name == "get_window_state":
            return True, 'snapshot_id=s1\n- [1] button "Nouvel onglet" [actions=[click]]'
        if Driver.broken:
            return False, "the driver failed"
        Driver.sent.append(name)
        button[1] = f"Nouvel onglet {len(Driver.sent)}"     # something visibly changes
        return True, "ok"

    def abort(self):
        self.alive = False


desktop.niri, desktop.probe, desktop.Driver = niri, lambda pid: [list(button)], Driver
desktop.enabled = lambda: True
desktop.input_devices = lambda: ["a keyboard"]
desktop.Watcher = lambda devices, halt: NS(close=lambda: None)
desktop.make_ear = lambda: None
desktop.keep_spare = lambda wanted: None
desktop.SETTLE = 0.0
plugins._loaded = True
plugins._REGISTRY.clear()
for _name in desktop.TOOLS:
    plugins.register(desktop._plugin(_name))


# ------------------------------------------------- the real cursor, no screen
class Surface:
    def __init__(self, *_a):
        self.alive = True

    def destroy(self):
        self.alive = False

    def create_pango_context(self):
        return None

    def __getattr__(self, _name):
        return lambda *a, **k: None


class Loop:
    """GLib's timers and idles, run by a thread of our own."""

    def __init__(self):
        self.jobs, self.next, self.lock = {}, 0, threading.RLock()
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, ms, fn, *a):
        with self.lock:
            self.next += 1
            self.jobs[self.next] = [time.monotonic() + ms / 1000, ms, fn, a]
            return self.next

    def remove(self, key):
        with self.lock:
            self.jobs.pop(key, None)

    def _run(self):
        while True:
            with self.lock:
                now = time.monotonic()
                for key, job in list(self.jobs.items()):
                    if key in self.jobs and job[0] <= now:
                        if job[2](*job[3]):
                            job[0] = now + job[1] / 1000
                        else:
                            self.jobs.pop(key, None)
            time.sleep(0.002)


LOOP = Loop()
cc.GLib = NS(timeout_add=LOOP.add, idle_add=lambda fn, *a: LOOP.add(0, fn, *a), source_remove=LOOP.remove,
             MainContext=NS(default=lambda: NS(is_owner=lambda: False)))
cc._Window = Surface
cc.HAS_LAYER_SHELL = True
cc.GtkLayerShell = NS(is_supported=lambda: True, set_margin=lambda *a: None, Edge=NS(LEFT=0, TOP=1))
cc.Gtk = NS(Settings=NS(get_default=lambda: None))
cc.Gdk = NS(Display=NS(get_default=lambda: None))
SCREEN = NS(get_geometry=lambda: NS(x=0, y=0, width=1920, height=1080))


class Cursor(cc.CompanionCursor):
    """The real one, writing down when it comes on screen and when it leaves."""

    def __init__(self):
        super().__init__()
        self.shown: list = []       # (True / False) each time it changes
        self.said: list = []        # (kind, text)

    def _monitor_at(self, point):
        return SCREEN if point else None

    def _text_layout(self, _context):
        return NS(get_pixel_size=lambda: (80, 16))

    def __setattr__(self, name, value):
        if name == "_win" and "shown" in self.__dict__:
            if (value is not None) != (self.__dict__.get("_win") is not None):
                self.shown.append(value is not None)
        super().__setattr__(name, value)
        if name == "_text" and "said" in self.__dict__:
            self.said.append((self._kind, value))

    @property
    def visible(self):
        return self._win is not None


def new_cursor(kind=Cursor):
    cursor = kind()
    desktop.make_cursor = lambda: cursor
    return cursor


def wait(true, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.005)
    return False


def gone(cursor, seconds=4.0):
    """Off the screen, for good, and nothing left running."""
    ok = wait(lambda: not cursor.visible, seconds)
    time.sleep(0.1)
    return ok and not cursor.visible and cursor._timer == 0 and not LOOP.jobs


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def model(steps, thinking=0.0, seen=None):
    """A model that calls ``steps`` one after the other, then answers."""
    left = list(steps)

    def complete(messages, tool_calls_out=None, **_k):
        if tool_calls_out is None:
            return "OK"                         # the judge of the reply
        if thinking:
            time.sleep(thinking)
        if seen is not None:
            seen.append(True)
        if not left:
            return "C'est fait."
        step = left.pop(0)
        if callable(step):
            step = step()
        tool_calls_out.append({"id": f"c{len(left)}", "name": step[0], "arguments": json.dumps(step[1])})
        return ""
    AIService.complete = staticmethod(complete)


READ = ("desktop_read", {"app": EDITOR, "for_action": True})
CLICK = ("desktop_click", {"app": EDITOR, "row": 1, "user_doubt": "", "spoken_action": "clic"})
KEYS = ("desktop_keys", {"app": EDITOR, "keys": ["ctrl", "a"], "user_doubt": "", "spoken_action": "tout"})
TYPE = ("desktop_type", {"app": EDITOR, "text": "bonjour", "user_doubt": "", "spoken_action": "texte"})


def session():
    notes.clear()
    Driver.sent.clear()
    Driver.broken = False
    button[1] = "Nouvel onglet"
    interrupt.spoke()
    STATE.talk_session = TalkSession(write=False)
    return STATE.talk_session


def ask(talk, say="fais-le"):
    interrupt.spoke()
    return quiet(talk.reply, say)


def test_from_the_first_tool_to_the_end() -> None:
    """Three gestures, a model slower than the old linger: never off the screen."""
    cursor, talk = new_cursor(), session()
    model([READ, CLICK, KEYS, TYPE], thinking=cc.LINGER + 0.4)
    assert ask(talk).text == "C'est fait."
    assert len(Driver.sent) == 3, Driver.sent
    assert cursor.shown == [True], ("it left on the way", cursor.shown)
    kinds = [k for k, _t in cursor.said]
    assert "wait" in kinds and "click" in kinds and "type" in kinds, cursor.said
    texts = [t for _k, t in cursor.said]
    assert "Thinking…" in texts and any("Read" in t for t in texts) and any("Click" in t for t in texts), texts
    assert gone(cursor), "normal end"
    assert not notes


def test_a_halt_takes_it_off() -> None:
    cursor, talk = new_cursor(), session()
    taken = []

    def halt():
        assert cursor.visible
        interrupt.stop("key")
        taken.append(wait(lambda: not cursor.visible, 0.15))
        return KEYS
    model([READ, CLICK, halt])
    ask(talk)
    assert taken == [True] and "hotkey" not in Driver.sent, (taken, Driver.sent)
    assert gone(cursor, 0.1) and cursor.shown == [True, False], cursor.shown


def test_an_error_takes_it_off() -> None:
    # the tool fails
    cursor, talk = new_cursor(), session()
    Driver.broken = True
    model([READ, CLICK])
    ask(talk)
    assert cursor.shown and gone(cursor), "a failed gesture"
    # the model fails
    cursor, talk = new_cursor(), session()

    def broken():
        raise RuntimeError("the provider is down")
    model([READ, CLICK, broken])
    try:
        ask(talk)
    except RuntimeError:
        pass
    assert cursor.shown and gone(cursor), "a loop that raised"


def test_the_end_of_the_session_takes_it_off() -> None:
    cursor, talk = new_cursor(), session()
    interrupt.spoke()
    # called by the voice model itself: no loop tells when it is over
    quiet(desktop.perform, "desktop_keys", {"app": EDITOR, "keys": ["ctrl", "a"]})
    assert cursor.visible
    talk.desks.close()
    assert gone(cursor, 1.5), "the session is over"


def test_without_a_loop_it_leaves_by_itself() -> None:
    cursor, _talk = new_cursor(), session()
    interrupt.user_turn("encore")
    kept, desktop.CURSOR_IDLE = desktop.CURSOR_IDLE, 0.5
    try:
        quiet(desktop.perform, "desktop_keys", {"app": EDITOR, "keys": ["ctrl", "a"]})
        assert cursor.visible and gone(cursor, 3.0)
    finally:
        desktop.CURSOR_IDLE = kept


def test_a_broken_cursor_lets_the_action_go_on_and_says_it_once() -> None:
    class Raises(Cursor):                       # GTK or the theme fails
        def _start(self, *_a):
            raise RuntimeError("no theme")

    class Stuck(Cursor):                        # the GTK loop never gets to it
        def _on_main(self, _fn):
            pass

    class Refuses(Cursor):
        def act(self, *_a, **_k):
            raise RuntimeError("broken")

    class Undrawable(Cursor):                   # shown, but its frames fail
        def _step(self):
            raise RuntimeError("cannot draw")
    for kind in (Raises, Stuck, Refuses, Undrawable, None):
        cursor = new_cursor(kind) if kind else None
        if kind is None:
            desktop.make_cursor = lambda: None  # no GTK at all
        talk = session()
        model([READ, CLICK, KEYS])
        assert ask(talk).text == "C'est fait.", kind
        assert Driver.sent == ["click", "hotkey"], (kind, Driver.sent)
        assert len(notes) == 1 and "pointer" in notes[0], (kind, notes)
        model([READ, CLICK])
        ask(talk, "encore")
        assert len(notes) == 1, (kind, "told twice in a session")
        assert cursor is None or gone(cursor), kind
        talk = session()
        model([READ, CLICK])
        ask(talk)
        assert len(notes) == 1, (kind, "a new session is told again")


def test_the_companion_hears_of_it_too() -> None:
    """Its sessions show no conversation: the note goes beside its bubble."""
    from loquivox.ui import companion_bubble as cb
    said: list = []
    kept, cb._on_screen = cb._on_screen, NS(say=said.append)
    desktop.make_cursor = lambda: None
    talk = session()
    STATE.companion_session = True
    try:
        model([READ, CLICK])
        ask(talk)
    finally:
        STATE.companion_session, cb._on_screen = False, kept
    assert len(said) == 1 and "pointer" in said[0], said


def test_unknown_position_is_words_only() -> None:
    cursor, talk = new_cursor(), session()
    layout = window["layout"]
    window["layout"] = {"window_size": [900, 600], "tile_pos_in_workspace_view": None}
    real, desktop.window_origin = desktop.window_origin, lambda win, erase, after=None: (None, "not told")
    kept, desktop.LABEL_SEC = desktop.LABEL_SEC, 0.05
    try:
        model([READ, KEYS])
        ask(talk)
    finally:
        window["layout"], desktop.window_origin, desktop.LABEL_SEC = layout, real, kept
    assert {k for k, _t in cursor.said} == {"label"}, cursor.said
    assert gone(cursor)


def test_one_capture_for_a_window_that_does_not_move() -> None:
    """The cursor is erased before every capture: one per gesture would make it blink."""
    cursor, talk = new_cursor(), session()
    layout, captures = window["layout"], []
    window["layout"] = {"window_size": [900, 600], "tile_pos_in_workspace_view": None}

    def origin(_win, erase, after=None):
        erase()
        captures.append(cursor.visible)
        if after:
            after()
        return (10.0, 20.0), ""
    real, desktop.window_origin = desktop.window_origin, origin
    try:
        model([READ, CLICK, KEYS, TYPE], thinking=0.1)
        ask(talk)
        assert captures == [False] and cursor.shown == [True], (captures, cursor.shown)
        # any window focused since, or a layout that changed: looked for again
        def refocused():
            window["focus_timestamp"] = {"secs": int(time.monotonic()) + 1, "nanos": 0}
            return KEYS

        def resized():
            window["focus_timestamp"] = {"secs": 1, "nanos": 0}
            window["layout"] = {**window["layout"], "window_size": [800, 600]}
            return KEYS
        captures.clear()
        model([KEYS, refocused, resized, KEYS])
        ask(talk)
        assert captures == [False] * 3, captures
    finally:
        window["layout"], desktop.window_origin = layout, real
        window["focus_timestamp"] = {"secs": 1, "nanos": 0}
    assert gone(cursor)


# ------------------------------------------------------------- out of the bubble
class Bubble:
    """What the cursor asks of the companion's bubble."""
    _drop = 56

    def __init__(self, x=1850.0, y=100.0, mapped=True):
        self.x, self.y, self.mapped, self.looked = x, y, mapped, []

    def get_mapped(self):
        return self.mapped

    def centre(self, near=None):
        return self.x, self.y

    def look_toward(self, point):
        self.looked.append(point)


@contextlib.contextmanager
def bubble(**where):
    from loquivox.ui import companion_bubble as cb
    kept, cb._on_screen = cb._on_screen, Bubble(**where)
    try:
        yield cb._on_screen
    finally:
        cb._on_screen = kept


@contextlib.contextmanager
def nowhere():
    """The window's place cannot be told."""
    layout = window["layout"]
    window["layout"] = {"window_size": [900, 600], "tile_pos_in_workspace_view": None}
    real, desktop.window_origin = desktop.window_origin, lambda win, erase, after=None: (None, "not told")
    try:
        yield
    finally:
        window["layout"], desktop.window_origin = layout, real


def beside(cursor, b) -> bool:
    """At rest next to the bubble, clear of it, the text on the side away from it."""
    m = cursor._motion
    away = ((m.x - b.x) ** 2 + (m.y - b.y) ** 2) ** 0.5
    text = cursor._pill[0] + cursor._pill[2] <= cursor._tip[0] if m.x < b.x else cursor._pill[0] >= cursor._tip[0]
    return m.done and b._drop / 2 + 20 < away < 200 and text and 0 <= m.x < 1920 and 0 <= m.y < 1080


def test_a_question_without_action_shows_nothing() -> None:
    with bubble():
        cursor, talk = new_cursor(), session()
        model([("desktop_windows", {}), ("desktop_read", {"app": EDITOR})], thinking=0.1)
        assert ask(talk, "que dit cette fenêtre ?").text == "C'est fait."
        assert cursor.shown == [] and not cursor.said, (cursor.shown, cursor.said)
        # and a talk without any tool
        model([])
        ask(talk, "quelle heure est-il ?")
        assert cursor.shown == [], cursor.shown


def test_out_of_the_bubble_and_back() -> None:
    """It waits beside the bubble as soon as an action is prepared, goes to its target,
    stays between two gestures, and ends in the bubble."""
    with bubble() as b:
        cursor, talk = new_cursor(), session()
        seen = []

        def waiting():
            seen.append(wait(lambda: cursor._motion and beside(cursor, b)) and cursor._kind)
            return READ

        def there():
            seen.append((cursor._kind, cursor._motion.goal, beside(cursor, b)))
            return KEYS
        model([("desktop_windows", {"for_action": True}), waiting, CLICK, there], thinking=0.3)
        ask(talk)
        assert seen[0] == "wait" and seen[1][0] in ("click", "wait") and seen[1][1:] == ((117.0, 37.0), False), seen
        assert "Looking…" in [t for _k, t in cursor.said], cursor.said
        assert cursor.shown == [True], cursor.shown
        ends = []
        assert wait(lambda: cursor._returning and ends.append(cursor._motion.goal) is None), "it does not go home"
        assert ends[0] == (b.x, b.y) and gone(cursor) and b.looked[-1] is None, (ends, b.looked[-1])


def test_the_first_acting_tool_brings_it_out() -> None:
    with bubble() as b:
        cursor, talk = new_cursor(), session()
        model([KEYS])
        ask(talk)
        assert cursor.shown == [True] and b.looked[0] and abs(b.looked[0][0] - b.x) < 1, b.looked[:1]
        assert gone(cursor)


def test_unknown_place_waits_by_the_bubble() -> None:
    for where in ({}, {"x": 60.0, "y": 1040.0}, {"x": 960.0, "y": 2.0}, {"x": 1917.0, "y": 500.0},
                  {"x": 2.0, "y": 500.0}, {"x": 960.0, "y": 1077.0}):     # the last four: stowed
        with bubble(**where) as b, nowhere():
            cursor, talk = new_cursor(), session()
            seen = []

            def look():
                seen.append((wait(lambda: beside(cursor, b) and cursor._text == "Thinking…", 1.5), cursor._kind, cursor._text))
                return KEYS
            model([READ, KEYS, look])
            began = time.monotonic()
            out = io.StringIO()
            interrupt.spoke()
            with contextlib.redirect_stdout(out):
                talk.reply("fais-le")
            assert seen == [(True, "wait", "Thinking…")], (where, seen)
            assert "by the bubble" in out.getvalue() and "text only" not in out.getvalue(), out.getvalue()
            assert "label" not in {k for k, _t in cursor.said}, cursor.said
            assert cursor.shown == [True], (where, cursor.shown)
            assert time.monotonic() - began < 8
            assert gone(cursor), where


def test_waiting_by_the_bubble_delays_nothing_more() -> None:
    """The text is read while it flies: never longer than the line of text alone was."""
    with nowhere():
        spent = []
        for around in (contextlib.nullcontext(), bubble()):
            with around:
                cursor, talk = new_cursor(), session()
                show, took = desktop.PILOT._show, []

                def timed(*a, **k):
                    began = time.monotonic()
                    try:
                        return show(*a, **k)
                    finally:
                        took.append(time.monotonic() - began)
                desktop.PILOT._show = timed
                try:
                    model([READ, KEYS, TYPE])
                    ask(talk)
                finally:
                    del desktop.PILOT._show
                spent.append(max(took))
                assert gone(cursor)
    assert spent[1] < spent[0] + 0.1, spent


def test_no_bubble_to_leave_from() -> None:
    """Hidden, on another screen, or the box unticked: the text alone, as before."""
    other = NS(get_geometry=lambda: NS(x=1920, y=0, width=1920, height=1080))

    class TwoScreens(Cursor):
        def _monitor_at(self, point):
            return (SCREEN if point[0] < 1920 else other) if point else None
    unticked = replace(config_module.CFG, COMPANION_CURSOR_FROM_BUBBLE=False)
    for where, kind, cfg in (({"mapped": False}, Cursor, config_module.CFG),
                             ({"x": 3700.0}, TwoScreens, config_module.CFG), ({}, Cursor, unticked)):
        kept, config_module.CFG = config_module.CFG, cfg
        try:
            with bubble(**where), nowhere():
                cursor, talk = new_cursor(kind), session()
                model([READ, KEYS])
                ask(talk)
                assert {k for k, _t in cursor.said} <= {"label", "click"} and cursor._kind == "label", (where, cursor.said)
                assert cursor._motion.goal == (960.0, 990.0), cursor._motion.goal
                assert gone(cursor)
        finally:
            config_module.CFG = kept


def test_a_halt_by_the_bubble_takes_it_off_at_once() -> None:
    with bubble(), nowhere():
        cursor, talk = new_cursor(), session()
        taken = []

        def halt():
            assert wait(lambda: cursor.visible)
            interrupt.stop("key")
            taken.append(wait(lambda: not cursor.visible, 0.15))
            return KEYS
        model([READ, halt])
        ask(talk)
        assert taken == [True] and not Driver.sent and gone(cursor, 0.1), (taken, Driver.sent)
        assert cursor.shown == [True, False], cursor.shown


def test_a_capture_puts_it_back_where_it_was() -> None:
    """Off for the capture alone, not for the search nor for the model that looks at it."""
    with bubble() as b:
        cursor, talk = new_cursor(), session()
        layout, seen = window["layout"], []
        window["layout"] = {"window_size": [900, 600], "tile_pos_in_workspace_view": None}

        def origin(_win, erase, after=None):
            was = cursor._motion and (cursor._motion.x, cursor._motion.y)
            erase()
            off = not cursor.visible
            after()
            seen.append((off, wait(lambda: cursor.visible, 0.5), was, (cursor._motion.x, cursor._motion.y)))
            return (10.0, 20.0), ""

        def refocused():                # the place is searched for again
            wait(lambda: cursor._motion.done)
            window["focus_timestamp"] = {"secs": int(time.monotonic()) + 1, "nanos": 0}
            return KEYS
        real, desktop.window_origin = desktop.window_origin, origin
        try:
            model([READ, CLICK, refocused], thinking=0.2)
            ask(talk)
        finally:
            window["layout"], desktop.window_origin = layout, real
            window["focus_timestamp"] = {"secs": 1, "nanos": 0}
        assert len(seen) == 2 and all(off and back for off, back, _w, _n in seen), seen
        assert seen[0][2] is None, "nothing was on screen before the first capture"
        assert seen[1][2] == seen[1][3], ("not back where it was", seen[1])
        assert cursor.shown == [True, False, True], cursor.shown
        assert gone(cursor)


def test_animations_off() -> None:
    """No flight: it is simply there, beside the bubble, then gone."""
    kept, cc.Gtk = cc.Gtk, NS(Settings=NS(get_default=lambda: NS(get_property=lambda _n: False)))
    try:
        with bubble() as b, nowhere():
            cursor, talk = new_cursor(), session()
            seen = []

            def look():
                seen.append(wait(lambda: cursor._motion is not None and beside(cursor, b), 1))
                return KEYS
            model([READ, look], thinking=0.1)
            ask(talk)
            assert seen == [True] and not cursor._returning and gone(cursor), seen
    finally:
        cc.Gtk = kept


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
