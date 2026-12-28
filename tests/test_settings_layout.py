"""
Self-check for the settings window's layout, run with a real GTK main loop:

    PYTHONPATH=src python tests/test_settings_layout.py

What would break silently without it: the window is built by classmethods that
stash widgets on the class and by handlers that fetch them back later. A row
moved from one card to another leaves the class attribute unset and nothing
complains until the user clicks the thing — often in a code path (a preset, a
greyed-out group) they reach once a month.

It also pins the two numbers a dense preference window keeps losing: every page
must fit inside the window's width, and every label column must line up.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from loquivox.ui.settings_dialog import SettingsDialog  # noqa: E402

#: what _create_dialog asks for; nothing may make the window wider than this
DEFAULT_WIDTH = 640

#: tab -> its sub-pages (None: a single page), in the documented order
SUBTABS = {
    "Dictation": ["Transcription", "Refinement"],
    "Companion": ["General", "Voice & thinking", "Voice defaults", "Presence",
                  "Notifications", "Memory"],
    "Sound": ["Microphone & music", "Echo guard", "Spoken voice"],
    "Tools": ["Search", "Writing & screen", "Desktop", "Chrome", "MCP servers", "Rules", "Meetings"],
    "Models & keys": ["Models by role", "Keys", "Presets"],
    "Appearance": None, "Hotkeys": None, "Support": None,
    "Legacy": ["Engine", "Flow"],
}
TABS = list(SUBTABS)

#: the height a sub-page may ask for, in windows: about a screen and a half
MAX_SCREENS = 1.5


def _leaves(win: Gtk.Window):
    """(tab, sub-page or None, ScrolledWindow) for every page that scrolls."""
    nb = _notebook(win)
    out = []
    for i, tab in enumerate(TABS):
        page = nb.get_nth_page(i)
        if SUBTABS[tab] is None:
            out.append((tab, None, page))
            continue
        for j, sub in enumerate(SUBTABS[tab]):
            out.append((tab, sub, page.get_nth_page(j)))
    return out


def _notebook(win: Gtk.Window) -> Gtk.Notebook:
    return win.get_child().get_children()[0]


def test_every_tab_builds():
    """Every page constructs, in the documented order."""
    SettingsDialog.show()
    win = SettingsDialog._instance
    nb = _notebook(win)
    labels = [nb.get_tab_label_text(nb.get_nth_page(i))
              for i in range(nb.get_n_pages())]
    assert labels == TABS, labels
    for i, tab in enumerate(TABS):
        page = nb.get_nth_page(i)
        if SUBTABS[tab] is None:
            assert isinstance(page, Gtk.ScrolledWindow), tab
            continue
        assert isinstance(page, Gtk.Notebook) and page.get_scrollable(), (
            f"{tab} is not a scrollable nested notebook")
        assert page.get_tab_pos() == Gtk.PositionType.TOP, f"{tab}: tabs not on top"
        subs = [page.get_tab_label_text(page.get_nth_page(j))
                for j in range(page.get_n_pages())]
        assert subs == SUBTABS[tab], (tab, subs)
        assert all(isinstance(page.get_nth_page(j), Gtk.ScrolledWindow)
                   for j in range(page.get_n_pages())), f"{tab}: a sub-page without its own scroll"
    print(f"✓ {len(labels)} tabs build: {', '.join(labels)}")


def test_window_fits_its_default_width():
    """
    No single row may set the window's minimum width.

    This is the regression that made the old window unusable long before it
    looked cluttered: a combo sized to the longest microphone name, or a
    status label holding an unbreakable API error URL, and GTK can never draw
    the window narrower than what its children demand.
    """
    win = SettingsDialog._instance
    minimum, _natural = win.get_preferred_width()
    assert minimum <= DEFAULT_WIDTH, (
        f"minimum width {minimum}px exceeds the {DEFAULT_WIDTH}px default — "
        "something in a page is asking for more room than the window has")
    print(f"✓ minimum width {minimum}px fits the {DEFAULT_WIDTH}px window")


def _settle(win: Gtk.Window) -> None:
    """Let a just-shown page get its allocation: one pass of events is not always enough."""
    import time
    win.show_all()
    for _ in range(5):
        time.sleep(0.02)
        while Gtk.events_pending():
            Gtk.main_iteration()


def _folds(page):
    return [w for w in _widgets(page) if isinstance(w, Gtk.Expander)]


def test_label_columns_align():
    """Every page puts its label column at one x, across separate cards."""
    win = SettingsDialog._instance
    nb = _notebook(win)
    for i, tab in enumerate(TABS):
        nb.set_current_page(i)
        inner = nb.get_nth_page(i)
        for j in range(inner.get_n_pages() if SUBTABS[tab] else 0):
            inner.set_current_page(j)
            for fold in _folds(inner.get_nth_page(j)):   # its fields align too
                fold.set_expanded(True)
            for _try in range(30):   # a just-opened fold is allocated on a later frame
                _settle(win)
                widths = _field_label_widths(inner.get_nth_page(j))
                if min(widths, default=2) > 1:
                    break
            for fold in _folds(inner.get_nth_page(j)):
                fold.set_expanded(False)
            assert len(set(widths)) <= 1, (
                f"{tab} › {SUBTABS[tab][j]} has ragged label columns: "
                f"{sorted(set(widths))}")
        if SUBTABS[tab] is None:
            _settle(win)
            widths = _field_label_widths(inner)
            assert len(set(widths)) <= 1, (
                f"tab {tab} has ragged label columns: {sorted(set(widths))}")
    print("✓ label columns align on every sub-page")


def test_no_subpage_needs_more_than_a_screen_and_a_half():
    """Splitting is the point: no sub-page may ask for a long scroll."""
    win = SettingsDialog._instance
    _w, height = win.get_size()
    too_tall = []
    for tab, sub, sw in _leaves(win):
        natural = sw.get_child().get_preferred_height()[1]   # the page body
        if natural > MAX_SCREENS * height:
            too_tall.append(f"{tab} › {sub or '-'}: {natural}px")
    assert not too_tall, f"over {MAX_SCREENS} screens of {height}px: {too_tall}"
    print(f"✓ every sub-page fits in {MAX_SCREENS} screens")


def test_a_plugin_can_aim_at_a_subpage():
    """Plugin.tab "tab/sub" lands the card on that sub-page; a bare tab, on its first."""
    from loquivox.services import plugins
    seen = []
    win = SettingsDialog._instance
    for tab, sub, sw in _leaves(win):
        if tab == "Companion" and sub == "Memory":
            assert "no longer repeats" in " ".join(
                w.get_label() for w in _widgets(sw) if isinstance(w, Gtk.Label))
            seen.append("memory")
    assert seen == ["memory"]
    assert {p.tab for p in plugins.all_plugins() if p.settings} >= {
        "companion/memory", "tools/search"}
    print("✓ plugin cards reach their sub-page")


def _field_label_widths(widget, found=None):
    """Widths of the labels a size group is holding together on this page."""
    found = [] if found is None else found
    if isinstance(widget, Gtk.Label) and widget.get_name() == "field-label":
        found.append(widget.get_allocated_width())
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            _field_label_widths(child, found)
    return found


def test_the_meeting_model_is_downloaded_only_on_the_button():
    """Choosing small and applying writes config.toml; only the button fetches it."""
    import time
    from loquivox import config as config_module
    from loquivox.transcription import whispercpp_backend as wc
    cls = SettingsDialog
    fetched: list = []
    real, wc.download_file = wc.download_file, lambda url, dest, **k: fetched.append(url)
    restore = _tmp_config()
    try:
        assert cls._meeting_combo.get_active_id() == "base"
        cls._meeting_combo.set_active_id("small")
        cls._on_apply_meeting(None)
        assert config_module.CFG.MEETING_MODEL == "small" and fetched == []
        cls._meeting_notes_model.set_text("/nowhere.gguf")
        cls._on_apply_meeting(None)
        assert config_module.CFG.MEETING_NOTES_MODEL == "", "a file that is not there was saved"
        cls._meeting_notes_model.set_text(__file__)
        cls._on_apply_meeting(None)
        assert config_module.CFG.MEETING_NOTES_MODEL == __file__
        assert cls._meeting_download.get_sensitive()
        cls._meeting_download.clicked()
        end = time.monotonic() + 5
        while not fetched and time.monotonic() < end:
            time.sleep(0.01)
        assert len(fetched) == 1 and fetched[0].endswith("/ggml-small.bin"), fetched
    finally:
        while Gtk.events_pending():
            Gtk.main_iteration()
        wc.download_file = real
        cls._meeting_combo.set_active_id("base")
        cls._meeting_notes_model.set_text("")
        restore()
    print("✓ the meeting model is fetched by the button alone")


def test_one_apply_button_outside_the_scroll():
    """
    One Apply, in the action bar — not one per card, hidden below a scroll.

    The button lives outside the notebook, so no page's ScrolledWindow can
    take it off screen, and it runs every tab's writer rather than the one the
    user happens to be looking at.
    """
    win = SettingsDialog._instance
    root = win.get_child()
    applies = [w for w in _buttons(root) if w.get_label() == "Apply"]
    assert len(applies) == 1, f"{len(applies)} Apply buttons, expected 1"
    assert not _under(applies[0], _notebook(win)), (
        "the Apply button is inside a scrollable page — it will scroll away")
    assert len(SettingsDialog._appliers) >= 6, (
        f"only {len(SettingsDialog._appliers)} writers registered — a group "
        "that lost its button must still register what it writes")
    print(f"✓ one Apply in the action bar, driving "
          f"{len(SettingsDialog._appliers)} writers")


def test_apply_runs_every_tab():
    """
    One click writes every section, and a section that throws doesn't stop it.

    The writers are stubbed: what is under test is the wiring, and the real
    ones would rewrite the config.toml of whoever ran the check.
    """
    win = SettingsDialog._instance
    apply_btn = next(w for w in _buttons(win.get_child()) if w.get_label() == "Apply")
    real, ran = SettingsDialog._appliers, []
    try:
        SettingsDialog._appliers = [(lambda _b, i=i: ran.append(i), status)
                                    for i, (_h, status) in enumerate(real)]
        apply_btn.clicked()
        assert ran == list(range(len(real))), f"only {ran} of {len(real)} ran"

        def boom(_b):
            raise RuntimeError("this section is broken")

        SettingsDialog._appliers = [(boom, real[0][1]),
                                    (lambda _b: ran.append("after"), real[1][1])]
        apply_btn.clicked()
        assert "after" in ran, "a throwing writer stopped the ones after it"
        assert "1" in SettingsDialog._apply_status.get_text(), (
            "the action bar didn't count the section that failed")
    finally:
        SettingsDialog._appliers = real
    print(f"✓ one click runs all {len(real)} writers, failures counted not fatal")


def _buttons(widget, found=None):
    found = [] if found is None else found
    if isinstance(widget, Gtk.Button):
        found.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            _buttons(child, found)
    return found


def _under(widget, ancestor) -> bool:
    while widget is not None:
        if widget is ancestor:
            return True
        widget = widget.get_parent()
    return False


def test_handlers_find_their_widgets():
    """
    Every deferred handler still resolves the widgets it stashed at build time.

    These are the ones that run long after the dialog opened — a preset button,
    a checkbox greying out its group — so a widget left behind by a moved row
    shows up here rather than as an AttributeError under the user's mouse.
    """
    cls = SettingsDialog
    cls._fill_preset(*cls.PRESETS[0][2:])   # a preset fills every combo it names
    cls._on_talk_engine_changed(cls._engine_combo)
    cls._update_talk_sensitivity()
    cls._update_pp_sensitivity()
    cls._update_media_sensitivity()
    cls._update_talk_sensitivity()
    cls._sync_model_entry()
    cls._set_capture_enabled(True)
    print("✓ deferred handlers resolve their widgets")


def test_greying_a_control_greys_its_label():
    """A live label beside a dead control is the tell of a hand-built row."""
    cls = SettingsDialog
    cls._talk_shot_region.set_active_id("window")
    cls._update_talk_sensitivity()
    region = cls._talk_shot_cursor
    label = _label_before(region)
    assert label is not None, "the Capture row lost its label"
    assert not region.get_sensitive() and not label.get_sensitive(), (
        "the label stayed sensitive while its control was greyed out")
    print("✓ a greyed control takes its label with it")


def _label_before(widget: Gtk.Widget):
    """The label packed just before ``widget`` in its row."""
    siblings = widget.get_parent().get_children()
    before = siblings[:siblings.index(widget)]
    return next((w for w in reversed(before) if isinstance(w, Gtk.Label)), None)


def test_wheel_over_a_control_scrolls_the_page():
    """
    The wheel scrolls the page, never the control under the pointer.

    Combos, sliders and spin buttons eat scroll events by default, so crossing
    one mid-scroll used to change a setting silently — the reason the window
    could only be scrolled along its edge.
    """
    win = SettingsDialog._instance
    checked = 0
    for tab, sub, page in _leaves(win):    # the ScrolledWindow itself
        where = f"{tab} › {sub}" if sub else tab
        reached = []
        page.connect("scroll-event", lambda *a: reached.append(True))
        controls = _scroll_hungry(page)
        for w in controls:
            before = _value_of(w)
            assert w.emit("scroll-event", _wheel(win)), (
                f"{type(w).__name__} on {where} still handles the wheel")
            assert _value_of(w) == before, (
                f"{type(w).__name__} on {where} changed value on scroll")
            checked += 1
        assert reached or not controls, (
            f"{where}: the wheel never reached the page")
    print(f"\u2713 {checked} controls pass the wheel through to the page")


def _wheel(win: Gtk.Window) -> Gdk.Event:
    event = Gdk.Event.new(Gdk.EventType.SCROLL)
    event.direction = Gdk.ScrollDirection.DOWN
    event.window = win.get_window()
    event.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
    return event


def _value_of(widget: Gtk.Widget):
    if isinstance(widget, Gtk.ComboBox):
        return widget.get_active()
    return widget.get_value()


def _scroll_hungry(widget, found=None):
    """Every control that would otherwise consume a scroll event."""
    found = [] if found is None else found
    if isinstance(widget, (Gtk.ComboBox, Gtk.Range, Gtk.SpinButton)):
        found.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            _scroll_hungry(child, found)
    return found


def test_companion_settings_apply_without_editing_toml():
    """Apply writes [companion] and CFG follows; the example documents each key."""
    import tempfile
    from loquivox import config as config_module, config_io

    cls = SettingsDialog
    real = config_module.CONFIG_FILE
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "config.toml"
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = tmp
        try:
            cls._comp_enabled.set_active(False)
            cls._comp_wake.set_active_id("alexa")
            cls._comp_click.set_active_id("talk")
            cls._comp_on.set_active(False)
            cls._comp_guess.set_active(True)
            cls._comp_name.set_active(False)
            assert not cls._comp_names.get_sensitive()
            cls._comp_name.set_active(True)
            assert cls._comp_names.get_sensitive()
            cls._comp_names.set_text(" Toto, Alex ,")
            from loquivox.handlers import companion
            import threading, time, types
            seen, real_set, real_comp = [], companion.set_wake_word, companion._companion
            companion.set_wake_word = seen.append
            companion._companion = types.SimpleNamespace(bubble=types.SimpleNamespace(_kick=lambda: None, set_size=lambda px: None))  # "running": Apply reloads through set_wake_word
            switched, guessed = [], []
            companion._companion.set_mode = lambda mode: switched.append(mode != "off")
            companion._companion.set_listening = guessed.append

            def settle():  # the reload runs on a thread
                time.sleep(0.2)
                for t in threading.enumerate():
                    if t is not threading.main_thread():
                        t.join(1)

            try:
                cls._on_apply_companion(None)
                settle()
                cls._on_apply_companion(None)  # same word: no reload
                settle()
                assert seen == ["alexa"], seen
                cls._wake_installed = True  # openwakeword just installed
                cls._on_apply_companion(None)
                settle()
                assert seen == ["alexa", "alexa"], seen
                assert not cls._wake_installed
            finally:
                companion.set_wake_word, companion._companion = real_set, real_comp
            cfg = config_module.CFG
            assert (cfg.COMPANION_ENABLED, cfg.COMPANION_WAKE_WORD,
                    cfg.COMPANION_CLICK_MODE) == (False, "alexa", "talk"), cfg
            assert cfg.COMPANION_ACTIVE_LISTENING
            assert switched == [False] and guessed[-1] is True, (switched, guessed)
            assert cfg.COMPANION_NAMES == ("Toto", "Alex"), cfg.COMPANION_NAMES
            cls._comp_names.set_text("")
            cls._on_apply_companion(None)
            assert config_module.CFG.COMPANION_NAMES == ("Loquivox",)
            cls._comp_name.set_active(False)
        finally:
            config_module.CONFIG_FILE = config_io.CONFIG_FILE = real
            config_module.reload_config()
    example = (Path(__file__).resolve().parents[1] / "config.example.toml").read_text()
    for key in ("enabled", "wake_word", "click_mode", "name_anywhere", "names",
                "active_listening"):
        assert f"\n{key} = " in example, key
    print("✓ companion settings apply live and are documented")


def test_every_bubble_style_is_offered():
    from loquivox.ui import companion_bubble_styles as styles
    offered = [row[1] for row in SettingsDialog._bubble_combo.get_model()]
    assert offered == list(styles.CHOICES) and {"orbe", "regard", "signal"} <= set(offered), offered
    print("✓ every bubble style is offered")


def test_the_bubble_theme_and_size_are_chosen_in_appearance_only():
    cls = SettingsDialog
    appearance = _widgets(_tab("Appearance"))
    assert cls._bubble_combo in appearance and cls._bubble_area in appearance
    companion = _widgets(_tab("Companion"))
    texts = [w.get_label() for w in companion if isinstance(w, Gtk.Label)]
    assert "Bubble style" not in texts, texts
    assert sum("Appearance" in t for t in texts) == 1, "one sentence points to Appearance"
    assert not hasattr(cls, "_comp_style")
    assert cls._bubble_size in appearance and "Bubble size (px)" not in texts, texts
    assert not hasattr(cls, "_comp_size")
    assert any("theme and size" in t for t in texts), texts
    print("✓ the bubble theme and size are chosen in Appearance and nowhere else")


#: the preview's width in these renders: fixed, so no result waits on GTK's layout
PREVIEW_WIDTH = 560


def _render_preview():
    """(pixels, stride, height) of the preview, sized by what it requests, not by
    what GTK has allocated so far."""
    import types
    import cairo
    cls = SettingsDialog
    height = cls._bubble_area.get_size_request()[1]
    widget = types.SimpleNamespace(
        get_allocated_width=lambda: PREVIEW_WIDTH, get_allocated_height=lambda: height,
        create_pango_layout=cls._bubble_area.create_pango_layout)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, PREVIEW_WIDTH, height)
    cls._draw_bubble_preview(widget, cairo.Context(surf))
    surf.flush()
    return bytes(surf.get_data()), surf.get_stride(), height


def test_choosing_a_size_resizes_the_bubble_and_the_preview_at_once():
    import types
    from loquivox.handlers import companion
    from loquivox.ui import companion_bubble as cb
    from loquivox.ui import companion_bubble_styles as styles
    cls = SettingsDialog
    area, spin = cls._bubble_area, cls._bubble_size
    previous, real = int(spin.get_value()), companion._companion

    def drawn() -> int:
        """Rows of the open bubble's cell that differ from the dark backdrop."""
        # the same frame every time: the running preview must not change the count
        cls._bubble_sim, cls._preview_tick = styles.Sim(), 0
        cls._bubble_rigs = (styles.Rig(), styles.Rig(), styles.Rig())
        cls._step_bubble_preview()
        data, stride, height = _render_preview()
        (x0, x1), *_stowed = cls._bubble_cells(PREVIEW_WIDTH)
        back = data[:4]
        side = cb.window_size(spin.get_value())      # the labels sit below
        assert side <= height, (side, height)
        return sum(any(data[y * stride + x * 4:y * stride + x * 4 + 4] != back
                       for x in range(x0, x1)) for y in range(side))

    try:
        seen = []
        companion._companion = types.SimpleNamespace(
            bubble=types.SimpleNamespace(set_size=seen.append))
        spin.set_value(cb.DROP_MIN)
        small = drawn()
        spin.set_value(cb.DROP_MAX)
        big = drawn()
        assert seen == [cb.DROP_MIN, cb.DROP_MAX], seen     # no Apply involved
        assert big > small * 2, (small, big)
        assert area.get_size_request()[1] >= cb.window_size(cb.DROP_MAX)
        companion._companion = None                         # companion off: still remembered
        spin.set_value(64)
        assert cb.load_size() == 64

        # the wheel over the bubble: an open window follows, and writes nothing back
        seen.clear()
        companion._companion = types.SimpleNamespace(
            bubble=types.SimpleNamespace(set_size=seen.append))
        scrolled = []
        drop = types.SimpleNamespace(_docked=False, _drop=64, set_size=scrolled.append)
        cb.CompanionBubble._on_scroll(drop, None, types.SimpleNamespace(
            direction=Gdk.ScrollDirection.UP))
        assert scrolled == [68] and spin.get_value() == 68 and not seen, (scrolled, seen)
    finally:
        companion._companion = None
        spin.set_value(previous)
        companion._companion = real
    print("✓ the size applies at once, the preview follows it, and so does the wheel")


def test_choosing_a_theme_restyles_the_bubble_at_once():
    import types
    from loquivox import config as config_module
    from loquivox.handlers import companion
    cls = SettingsDialog
    restore = _tmp_config()
    seen, real = [], companion._companion
    companion._companion = types.SimpleNamespace(bubble=types.SimpleNamespace(
        restyle=lambda: seen.append(config_module.CFG.COMPANION_BUBBLE_STYLE),
        _kick=lambda: None, set_size=lambda px: None))
    try:
        cls._bubble_combo.set_active_id("orbe")
        assert seen == ["orbe"], seen
        assert 'bubble_style = "orbe"' in config_module.CONFIG_FILE.read_text()
        cls._on_apply_companion(None)       # the Companion writer must leave it alone
        assert config_module.CFG.COMPANION_BUBBLE_STYLE == "orbe"
    finally:
        companion._companion = real
        restore()
    print("✓ choosing a theme writes it and restyles the bubble, without Apply")


def test_the_cursor_look_is_chosen_in_appearance_and_applies_at_once():
    import types
    import cairo
    from loquivox import config as config_module
    from loquivox.ui import companion_cursor as cc
    from loquivox.ui import companion_cursor_styles as looks
    cls = SettingsDialog
    appearance = _widgets(_tab("Appearance"))
    assert {cls._cursor_style, cls._cursor_size, cls._cursor_area} <= set(appearance)
    assert [row[1] for row in cls._cursor_style.get_model()] == list(looks.STYLES)
    restore = _tmp_config()
    try:
        cls._cursor_style.set_active_id("plume")
        cls._cursor_size.set_value(looks.SIZE_MAX)
        assert cc.chosen_look() == ("plume", looks.SIZE_MAX), cc.chosen_look()   # no Apply
        text = config_module.CONFIG_FILE.read_text()
        assert 'cursor_style = "plume"' in text and f"cursor_size = {looks.SIZE_MAX}" in text
        config_module.reload_config()                       # as at the next start
        assert cc.chosen_look() == ("plume", looks.SIZE_MAX)
        height = cls._cursor_area.get_size_request()[1]
        assert height >= looks.SIZE_MAX * 3, height
        widget = types.SimpleNamespace(get_allocated_width=lambda: PREVIEW_WIDTH,
                                       get_allocated_height=lambda: height)
        cls._cursor_demos = ()
        seen = set()
        for _ in range(60):                                  # it moves
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, PREVIEW_WIDTH, height)
            cls._draw_cursor_preview(widget, cairo.Context(surf))
            cls._step_cursor_preview()
            surf.flush()
            seen.add(bytes(surf.get_data()))
        assert len(seen) > 5, len(seen)
    finally:
        restore()
    print("✓ the cursor's style and size apply at once, are kept, and are previewed moving")


def test_the_bubble_preview_shows_every_state_and_the_stowed_form():
    """Every theme, drawn by the bubble's own code: all states by name, open and stowed."""
    from loquivox.ui import companion_bubble_styles as styles
    cls = SettingsDialog
    names, real = [], cls._bubble_label
    states, previous = [], cls._bubble_combo.get_active_id()
    restore = _tmp_config()
    try:
        for style in styles.CHOICES:
            cls._bubble_combo.set_active_id(style)
            for _i in range(int(len(styles.DEMO_STATES) * cls.BUBBLE_STATE_SEC / 0.04) + 1):
                cls._tick_preview()
                states.append(cls._bubble_look.state)
            data, stride, h = _render_preview()
            for x0, x1 in cls._bubble_cells(PREVIEW_WIDTH):     # the open drop, then the tab on a side and on top
                colours = {data[y * stride + x * 4:y * stride + x * 4 + 4]
                           for y in range(h) for x in range(x0, x1)}
                assert len(colours) > 3, (style, x0, x1, len(colours))
        assert set(states) == set(styles.DEMO_STATES), set(states)
        names = [real(s) for s in styles.DEMO_STATES]
        assert len(set(names)) == len(names) and all(names), names
    finally:
        restore()
        cls._bubble_combo.set_active_id(previous)
    print("✓ the bubble preview cycles every state, open and stowed, for every theme")


def test_the_preview_timer_stops_with_its_page_and_window():
    cls = SettingsDialog
    nb = _notebook(cls._instance)
    nb.set_current_page(TABS.index("Appearance"))
    _settle(cls._instance)
    assert cls._preview_timer is not None
    nb.set_current_page(0)
    _settle(cls._instance)
    assert cls._preview_timer is None, "the timer runs on a hidden page"
    nb.set_current_page(TABS.index("Appearance"))
    _settle(cls._instance)
    assert cls._preview_timer is not None
    cls._instance.destroy()
    assert cls._preview_timer is None and cls._bubble_area is None
    SettingsDialog.show()
    print("✓ the preview timer runs only while the Appearance page is shown")


def test_conversation_settings_say_where_they_apply():
    """Each F4/F6 setting names its mode; meaning-based turns also serve the companion."""
    cls = SettingsDialog
    from loquivox import config as config_module
    ai_key = config_module.CFG.HOTKEY_DEFS['ai'][0]
    talk_key = config_module.CFG.HOTKEY_DEFS['talk'][0]
    assert talk_key in _label_before(cls._talk_depth).get_text()
    for engine in ("realtime", "live", "cascade"):
        cls._engine_combo.set_active_id(engine)
        assert cls._talk_semantic_check.get_sensitive(), ("the companion reads it", engine)
        assert cls._talk_depth.get_sensitive(), "depth reads for F6 on every engine"
    assert "companion" in cls._talk_semantic_check.get_tooltip_text().lower()
    win = cls._create_dialog()      # right after construction too
    assert cls._talk_semantic_check.get_sensitive()
    win.destroy()
    cls.show()  # widgets on the class point at the dialog again

    # The install thread's completion wakes the box again, whatever the engine.
    import threading
    from gi.repository import GLib
    real = (cls._semantic_needs_onnx, cls._pip_install, Gtk.MessageDialog.run)
    cls._semantic_needs_onnx = classmethod(lambda c: True).__get__(None, cls)
    cls._pip_install = classmethod(lambda c, pkg: (True, "")).__get__(None, cls)
    Gtk.MessageDialog.run = lambda self: Gtk.ResponseType.OK
    try:
        cls._engine_combo.set_active_id("live")
        cls._talk_semantic_check.set_active(False)
        cls._talk_semantic_check.set_active(True)  # runs the install -> done()
        assert not cls._talk_semantic_check.get_sensitive()  # greyed while installing
        for _ in range(200):
            while Gtk.events_pending():
                Gtk.main_iteration()
            if cls._talk_semantic_check.get_label().endswith("(ready)"):
                break
            threading.Event().wait(0.01)
        assert cls._talk_semantic_check.get_label().endswith("(ready)"), "done() never ran"
        assert cls._talk_semantic_check.get_sensitive()
    finally:
        cls._semantic_needs_onnx, cls._pip_install, Gtk.MessageDialog.run = real
        cls._engine_combo.set_active_id("cascade")
    print("✓ F4/F6 settings name their mode; meaning-based turns stay live")


def _tab(name: str) -> Gtk.Widget:
    return _notebook(SettingsDialog._instance).get_nth_page(TABS.index(name))


def _widgets(widget, found=None):
    found = [] if found is None else found
    found.append(widget)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            _widgets(child, found)
    return found


def _on_tab(widget: Gtk.Widget, name: str) -> bool:
    return _under(widget, _tab(name))


def _control(tab: str, label: str) -> Gtk.Widget:
    """The control in the row whose field label reads ``label`` on ``tab``."""
    for w in _widgets(_tab(tab)):
        if (isinstance(w, Gtk.Label) and w.get_name() == "field-label"
                and w.get_text() == label):
            siblings = w.get_parent().get_children()
            return siblings[siblings.index(w) + 1]
    raise AssertionError(f"no field {label!r} on tab {tab}")


def test_settings_live_where_they_are_used():
    """Tray-only switches, the companion's sounds and its memory each have their tab."""
    cls = SettingsDialog
    for attr, tab in (("_toggle_mode_check", "Dictation"),
                      ("_chat_enabled_check", "Appearance"),
                      ("_tts_enabled_check", "Sound"),
                      ("_engine_combo", "Legacy"),
                      ("_talk_semantic_check", "Companion"),
                      ("_media_combo", "Sound"),
                      ("_media_duck_scale", "Sound"),
                      ("_comp_duck_ai", "Sound"),
                      ("_backend_combo", "Dictation"),
                      ("_pp_scale", "Dictation"),
                      ("_voice_combo", "Sound")):
        assert _on_tab(getattr(cls, attr), tab), f"{attr} is not on {tab}"
    assert _on_tab(_control("Models & keys", "Final text"), "Models & keys")
    assert not any(_on_tab(w, "Models & keys") for w in (cls._engine_combo,))
    titles = lambda tab: " ".join(w.get_label() for w in _widgets(_tab(tab))
                                  if isinstance(w, Gtk.Label))
    assert "no longer repeats" in titles("Companion"), "memory card is not on Companion"
    assert "no longer repeats" not in titles("Tools")
    assert "Writing" in titles("Tools") and "Search" in titles("Tools")
    print("✓ every setting sits on the tab of the thing it changes")


def test_tray_only_settings_are_set_from_the_dialog():
    """toggle_mode (on Apply), chat_enabled and TTS on/off (at once) are set from the dialog."""
    from loquivox.state import STATE
    from loquivox.managers.chat import ChatManager
    cls = SettingsDialog
    saved = (STATE.toggle_mode, STATE.chat_enabled, STATE.tts_enabled)
    real = (ChatManager._destroy, ChatManager.refresh_overlay)
    ChatManager._destroy = ChatManager.refresh_overlay = staticmethod(lambda *a: None)
    try:
        cls._toggle_mode_check.set_active(not saved[0])
        assert STATE.toggle_mode == saved[0], "press-to-record must wait for Apply"
        cls._on_apply_recording(None)
        cls._chat_enabled_check.set_active(not saved[1])
        cls._tts_enabled_check.set_active(not saved[2])
        assert STATE.tts_enabled == saved[2], "read-aloud must wait for Apply"
        cls._on_apply_voice(None)
        assert (STATE.toggle_mode, STATE.chat_enabled, STATE.tts_enabled) == tuple(
            not v for v in saved)
    finally:
        STATE.toggle_mode, STATE.chat_enabled, STATE.tts_enabled = saved
        ChatManager._destroy, ChatManager.refresh_overlay = real
    print("✓ press-to-record, show chat and TTS on/off are in the dialog")


def test_dependent_fields_grey_out():
    """Each field that means nothing without another goes dead with it."""
    cls = SettingsDialog
    from loquivox.config import POSTPROCESS_CUSTOM_LEVEL

    def on(*ws):
        return [w.get_sensitive() for w in ws]

    duck = (cls._media_duck_scale, cls._comp_duck_ai, cls._comp_duck_user)
    for media, want in (("off", False), ("resume", False), ("duck", True)):
        cls._media_combo.set_active_id(media)
        assert on(*duck) == [want] * 3, (media, on(*duck))

    # F4 and the companion capture whatever the F6 box says: framing stays live.
    for shot in (True, False):
        cls._talk_shot_check.set_active(shot)
        for region, want in (("window", False), ("screen", False), ("cursor", True)):
            cls._talk_shot_region.set_active_id(region)
            assert cls._talk_shot_cursor.get_sensitive() is want, (shot, region)
        assert cls._talk_shot_region.get_sensitive() and cls._talk_shot_max.get_sensitive()

    cls._pp_translate_check.set_active(False)
    for level, want in ((0, False), (4, False), (POSTPROCESS_CUSTOM_LEVEL, True)):
        cls._pp_scale.set_value(level)
        assert cls._pp_prompt_label.get_sensitive() is want, level
    cls._pp_translate_check.set_active(True)
    assert not cls._pp_prompt_label.get_sensitive(), "translate overrides Custom"
    cls._pp_translate_check.set_active(False)

    for guard, want in (("off", False), ("headset", False), ("speakers", True)):
        cls._talk_echo_guard.set_active_id(guard)
        assert cls._talk_barge_margin.get_sensitive() is want, guard

    print("✓ ducking, box width, custom prompt and cutting in follow their switch")


def test_live_fields_are_the_engines_and_the_companion_has_its_own():
    """The shared Live defaults are never greyed by F4/F6's engine: the companion reads them."""
    cls = SettingsDialog
    for engine in ("cascade", "realtime", "live"):
        cls._engine_combo.set_active_id(engine)
        for w in (cls._live_voice, cls._live_provider, cls._gemini_model,
                  cls._gemini_voice, cls._live_delegation, cls._live_backend,
                  cls._live_web_search):
            assert w.get_sensitive(), (engine, w)
        assert cls._realtime_voice.get_sensitive() is (engine == "realtime"), engine
    cls._engine_combo.set_active_id("cascade")
    for combo in (cls._live_voice, cls._comp_voice):
        offered = {row[0] for row in combo.get_model()}
        assert {"Brise", "Sillage"} <= offered, offered
    # the companion's: "like the conversation" first, and its own value wins
    assert cls._comp_voice.get_active_id() == ""
    assert cls._comp_voice.get_model()[0][0] == "Same as the default"
    cls._comp_delegation.set_active_id("client")
    assert not cls._comp_backend.get_sensitive() and not cls._comp_web.get_sensitive()
    cls._comp_delegation.set_active_id("responses")
    assert cls._comp_backend.get_sensitive() and cls._comp_web.get_sensitive()
    cls._comp_delegation.set_active_id("")
    # Google's model and voice are live only when the effective provider is Google
    cls._comp_provider.set_active_id("openai")
    assert not cls._comp_gemini_model.get_sensitive()
    cls._comp_provider.set_active_id("google")
    assert cls._comp_gemini_model.get_sensitive() and cls._comp_gemini_voice.get_sensitive()
    cls._comp_provider.set_active_id("")
    print("✓ Live fields: the conversation's follow its engine, the companion's are its own")


def test_every_companion_setting_is_on_the_companion_tab():
    """Companion pages hold the companion's fields; none is left on another tab."""
    cls = SettingsDialog
    win = cls._instance
    where = {}
    for tab, sub, sw in _leaves(win):
        for w in _widgets(sw):
            where[id(w)] = (tab, sub)
    for name, sub in (("_comp_wake", "General"), ("_comp_click", "General"),
                      ("_comp_resume", "General"), ("_comp_voice", "Voice & thinking"),
                      ("_comp_provider", "Voice & thinking"),
                      ("_comp_gemini_model", "Voice & thinking"),
                      ("_comp_gemini_voice", "Voice & thinking"),
                      ("_comp_delegation", "Voice & thinking"),
                      ("_comp_backend", "Voice & thinking"),
                      ("_comp_web", "Voice & thinking"),
                      ("_comp_instructions", "Voice & thinking"),
                      ("_comp_enabled", "Presence"), ("_comp_lock", "Presence"),
                      ("_comp_idle", "Presence"), ("_comp_source_silence", "Presence")):
        assert where.get(id(getattr(cls, name))) == ("Companion", sub), name
    notifs = [w for t, s, sw in _leaves(win) if (t, s) == ("Companion", "Notifications")
              for w in _widgets(sw) if isinstance(w, Gtk.Label)]
    assert any("Wakes the companion" in w.get_label() for w in notifs)
    print("✓ the companion is set on the Companion tab")


def test_companion_live_settings_apply_and_are_documented():
    import tempfile
    from loquivox import config as config_module, config_io

    cls = SettingsDialog
    real = config_module.CONFIG_FILE
    with tempfile.TemporaryDirectory() as d:
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d) / "config.toml"
        try:
            cls._comp_voice.set_active_id("cedar")
            cls._comp_delegation.set_active_id("responses")
            cls._comp_backend.set_text("m-x")
            cls._comp_web.set_active_id("native")
            cls._comp_instructions.get_buffer().set_text("Sois bref.")
            cls._comp_source_silence.set_value(4.5)
            cls._comp_resume.set_value(7)
            cls._on_apply_companion(None)
            cfg = config_module.CFG
            assert (cfg.COMPANION_LIVE_VOICE, cfg.COMPANION_LIVE_DELEGATION,
                    cfg.COMPANION_LIVE_BACKEND_MODEL, cfg.COMPANION_LIVE_WEB_SEARCH,
                    cfg.COMPANION_INSTRUCTIONS, cfg.COMPANION_SOURCE_SILENCE_SEC,
                    cfg.COMPANION_RESUME_MIN) == (
                "cedar", "responses", "m-x", "native", "Sois bref.", 4.5, 7.0), cfg
            cls._comp_voice.set_active_id("")      # back to "like the conversation"
            cls._on_apply_companion(None)
            assert config_module.CFG.COMPANION_LIVE_VOICE == ""
        finally:
            config_module.CONFIG_FILE = config_io.CONFIG_FILE = real
            config_module.reload_config()
    example = (Path(__file__).resolve().parents[1] / "config.example.toml").read_text()
    block = example.split("\n[companion]", 1)[1].split("\n[", 1)[0]
    for key in ("live_voice", "live_delegation", "live_backend_model",
                "live_web_search", "instructions"):
        assert f"\n# {key} = " in block or f"\n{key} = " in block, key
    print("✓ companion Live settings apply and are documented")


def test_read_aloud_is_cascade_only():
    cls = SettingsDialog
    for engine, want in (("cascade", True), ("realtime", False), ("live", False)):
        cls._engine_combo.set_active_id(engine)
        assert cls._talk_speak_check.get_sensitive() is want, engine
    cls._engine_combo.set_active_id("cascade")
    print("✓ read-replies-aloud follows the cascade")


def _dialog_texts():
    return " ".join(w.get_label() or "" for w in _widgets(SettingsDialog._instance.get_child())
                    if isinstance(w, Gtk.Label))


def test_agent_model_is_a_combo():
    assert isinstance(SettingsDialog._agent_model, Gtk.ComboBoxText)
    print("✓ agent model is a combo")


def test_agent_models_are_listed_from_the_agent_provider():
    """Anthropic agent + another chat provider: each combo gets its own provider's models."""
    import threading
    import types
    from gi.repository import GLib
    import loquivox.api as api
    from loquivox.state import STATE

    class Inline:
        """The listing thread, run in place: results land in the order asked."""
        def __init__(self, target, daemon=None):
            self.start = target

    lists = {"groq": ["chat-a", "chat-b"], "anthropic": ["claude-x", "claude-y"]}

    def fake_client(pid):
        data = [types.SimpleNamespace(id=m) for m in lists[pid]]
        return types.SimpleNamespace(models=types.SimpleNamespace(
            list=lambda: types.SimpleNamespace(data=data)))

    def entries(combo):
        model = combo.get_model()
        return [row[0] for row in model]

    # listings still in flight from earlier tests would land over this one's
    for thread in threading.enumerate():
        if thread.name.endswith("(work)"):
            thread.join(30)
    ctx = GLib.MainContext.default()
    while ctx.iteration(False):
        pass
    real, saved = api.get_ai_client, (STATE.ai_provider, STATE.ai_agent_model)
    real_thread = threading.Thread
    api.get_ai_client, threading.Thread = fake_client, Inline
    try:
        SettingsDialog._chat_provider.set_active_id("groq")
        SettingsDialog._agent_provider.set_active_id("anthropic")
        SettingsDialog._agent_model.get_child().set_text("my-typed")
        SettingsDialog._load_models_async()
        while ctx.iteration(False):
            pass
        assert entries(SettingsDialog._agent_model) == ["claude-x", "claude-y"]
        assert entries(SettingsDialog._chat_model) == ["chat-a", "chat-b"]
        assert SettingsDialog._agent_model.get_child().get_text() == "my-typed"
    finally:
        api.get_ai_client, threading.Thread = real, real_thread
        STATE.ai_provider, STATE.ai_agent_model = saved
        SettingsDialog._agent_provider.set_active_id("")
        SettingsDialog._agent_model.get_child().set_text("")
    print("✓ agent models come from the agent's provider")


def test_capture_group_says_f4_and_companion_always_capture():
    texts = _dialog_texts()
    assert "always capture" in texts, "Screen context prose must say F4 and the companion always capture"
    print("✓ screen-context prose is true")


def test_roles_prose_names_the_agent_and_the_chat_jobs():
    texts = _dialog_texts()
    for phrase in ("The agent answers", "the chat model writes the final text",
                   "refines your dictation", "the memory judge decides", "Same as chat"):
        assert phrase in texts.replace("\n", " "), phrase
    print("✓ Models-by-role prose is true")


def test_f10_survives_an_apply_of_the_voice_page():
    """F10 pressed while the dialog is open is not undone by the next Apply."""
    import tempfile
    from loquivox import config as config_module, config_io
    from loquivox.services.tts import TTSService
    from loquivox.state import STATE
    from loquivox.managers.chat import ChatManager

    cls = SettingsDialog
    real_file, real_refresh = config_module.CONFIG_FILE, ChatManager.refresh_overlay
    before = STATE.tts_enabled
    ChatManager.refresh_overlay = classmethod(lambda c: None)
    with tempfile.TemporaryDirectory() as d:
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d) / "config.toml"
        try:
            cls._tts_enabled_check.set_active(before)
            TTSService.toggle()  # F10
            assert STATE.tts_enabled != before
            while Gtk.events_pending():  # sync_tts_switch runs as an idle on the GTK loop
                Gtk.main_iteration()
            assert cls._tts_enabled_check.get_active() == STATE.tts_enabled
            cls._talk_speak_check.set_active(not cls._talk_speak_check.get_active())
            cls._on_apply_voice(None)
            assert STATE.tts_enabled != before, "Apply undid F10"
        finally:
            STATE.tts_enabled = before
            ChatManager.refresh_overlay = real_refresh
            config_module.CONFIG_FILE = config_io.CONFIG_FILE = real_file
            config_module.reload_config()
    print("✓ F10 survives an Apply of the voice page")


def test_a_custom_onnx_model_joins_the_wake_word_combo():
    """« Custom model… » puts the chosen path in the combo, so Apply writes it as wake_word."""
    from loquivox.services import presence
    cls = SettingsDialog
    cls._set_custom_wake("/tmp/mon_modele.onnx")
    assert cls._comp_wake.get_active_id() == "/tmp/mon_modele.onnx"
    cls._set_custom_wake("/tmp/mon_modele.onnx")  # twice: one entry, not two
    ids = [row[1] for row in cls._comp_wake.get_model()]
    assert ids.count("/tmp/mon_modele.onnx") == 1, ids
    real = presence.load_wake_model

    def boom(name):
        raise ValueError("bad onnx file")
    presence.load_wake_model = boom  # independent of openwakeword being installed
    try:
        problem = presence.wake_problem("/tmp/does-not-exist.onnx")
    finally:
        presence.load_wake_model = real
    assert "bad onnx file" in problem, problem  # ❌ with the cause, no crash
    assert cls._comp_wake_file.get_label() == "Custom model…"
    cls._comp_wake.set_active_id("hey_jarvis")


def test_apply_reports_an_invalid_onnx_even_without_a_running_companion():
    """No companion running: Apply's ✓/❌ still rests on wake_problem()."""
    import tempfile, threading
    from gi.repository import GLib
    from pathlib import Path
    from loquivox import config as config_module, config_io
    from loquivox.handlers import companion
    from loquivox.services import presence
    cls = SettingsDialog
    real = (presence.load_wake_model, companion._companion, threading.Thread,
            GLib.idle_add, config_module.CONFIG_FILE, config_io.CONFIG_FILE)

    class Sync:  # run the worker thread inline
        def __init__(self, target, **kw):
            self.target = target

        def start(self):
            self.target()

    def boom(name):
        raise ValueError("bad onnx file")
    with tempfile.TemporaryDirectory() as d:
        try:
            config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d) / "config.toml"
            presence.load_wake_model, companion._companion = boom, None
            threading.Thread, GLib.idle_add = Sync, lambda f, *a: f(*a)
            cls._set_custom_wake("/tmp/invalide.onnx")
            cls._on_apply_companion(None)
            text = cls._comp_status.get_label()
            assert "❌" in text and "bad onnx file" in text, text
        finally:
            (presence.load_wake_model, companion._companion, threading.Thread,
             GLib.idle_add, config_module.CONFIG_FILE, config_io.CONFIG_FILE) = real
            config_module.reload_config()
            cls._comp_wake.set_active_id("hey_jarvis")
    print("✓ Apply shows ❌ for an invalid .onnx with no companion running")


def test_no_stale_wording():
    """Rewrite and vision modes are gone, and "hold" alone no longer describes recording."""
    import re
    bad = re.compile(r"rewrite|, vision\b|\bhold\b|\bheld down\b|Apparence|onglet", re.I)
    seen = []
    for w in _widgets(SettingsDialog._instance.get_child()):
        texts = [w.get_tooltip_text() or "", w.get_tooltip_markup() or ""]
        if isinstance(w, (Gtk.Label, Gtk.CheckButton, Gtk.Button)):
            texts.append(w.get_label() or "")
        seen += [t for t in texts if bad.search(t)]
    assert not seen, seen
    french = re.compile(r"[àâçéèêëîïôûùü]|\b(le|la|les|des|une?|pour|quand|jamais|avec|sans|ou|et)\b")
    found = []
    for w in _widgets(SettingsDialog._instance.get_child()):
        if hasattr(w, "app_id") or hasattr(w.get_parent(), "app_id"):
            continue        # an application's own name, in the system's language
        texts = [w.get_tooltip_text() or ""]
        if isinstance(w, (Gtk.Label, Gtk.CheckButton, Gtk.Button)):
            texts.append(w.get_label() or "")
        # the instructions placeholder is a sample in the user's own language, on purpose
        found += [t for t in texts if french.search(t) and not t.startswith("Example:")]
    assert not found, found
    print("✓ no obsolete or foreign-language text left in the dialog")


def test_long_contents_keep_the_window_narrow():
    """A 30-tool MCP server, a long rule and a long error must not widen the window."""
    from loquivox.services import mcp_tools, memory, rules

    long = "x" * 120
    saved = mcp_tools.status, rules.rules, memory.rules
    mcp_tools.status = lambda: [{
        "name": "homeassistant", "enabled": True, "state": "failed", "error": long,
        "tools": {f"ha_a_very_long_tool_name_number_{i}": bool(i % 2) for i in range(30)}}]
    rules.rules = lambda: [{"name": "r", "enabled": True, "when": long, "if": {"k": long},
                            "do": [{"server": "s", "tool": "t"}]}]
    rules._last["r"] = (False, 0.0, long)
    memory.rules = lambda: [{"id": "1", "text": long * 3, "source": long, "dropped": 0}]
    try:
        SettingsDialog._instance.destroy()
        SettingsDialog._instance = None
        SettingsDialog.show()
        minimum, _ = SettingsDialog._instance.get_preferred_width()
    finally:
        mcp_tools.status, rules.rules, memory.rules = saved
        rules._last.pop("r", None)
    assert minimum < 800, f"minimum width {minimum}px with long contents (limit 800)"
    print(f"✓ long MCP/rule/memory contents: minimum width {minimum}px")


def _where():
    """id(widget) -> (tab, sub-page) for every page of the open dialog."""
    where = {}
    for tab, sub, sw in _leaves(SettingsDialog._instance):
        for w in _widgets(sw):
            where[id(w)] = (tab, sub)
    return where


def test_the_sound_tab_holds_mic_music_echo_and_voice():
    cls, where = SettingsDialog, _where()
    for name, sub in (("_mic_combo", "Microphone & music"),
                      ("_media_combo", "Microphone & music"),
                      ("_media_duck_scale", "Microphone & music"),
                      ("_comp_duck_ai", "Microphone & music"),
                      ("_comp_duck_user", "Microphone & music"),
                      ("_talk_echo_guard", "Echo guard"),
                      ("_talk_barge_margin", "Echo guard"),
                      ("_tts_enabled_check", "Spoken voice"),
                      ("_tts_engine_combo", "Spoken voice"),
                      ("_voice_combo", "Spoken voice")):
        assert where.get(id(getattr(cls, name))) == ("Sound", sub), (name, where.get(id(getattr(cls, name))))
    print("✓ Sound: microphone & music, echo guard, spoken voice")


def _tmp_config():
    import tempfile
    from loquivox import config as config_module, config_io
    d = tempfile.TemporaryDirectory()
    real = config_module.CONFIG_FILE
    config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d.name) / "config.toml"

    def restore():
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = real
        config_module.reload_config()
        d.cleanup()
    return restore


def test_mic_music_and_echo_have_their_own_writers():
    from loquivox import config as config_module
    cls = SettingsDialog
    restore = _tmp_config()
    try:
        cls._mic_combo.append("hw:test", "hw:test")
        cls._mic_combo.set_active_id("hw:test")
        cls._media_combo.set_active_id("duck")
        cls._media_duck_scale.set_value(35)
        duck_before = config_module.CFG.COMPANION_DUCK_ON_ASSISTANT
        cls._comp_duck_ai.set_active(not duck_before)
        cls._talk_echo_guard.set_active_id("headset")
        cls._talk_barge_margin.set_value(2.5)
        # the companion's, transcription's and conversation's writers leave them alone
        for apply in (cls._on_apply_companion, cls._on_apply_transcription, cls._on_apply_talk):
            apply(None)
        cfg = config_module.CFG
        assert (cfg.INPUT_DEVICE, cfg.MEDIA, cfg.TALK_ECHO_GUARD) != ("hw:test", "duck", "headset"), cfg
        assert cfg.TALK_BARGE_IN_MARGIN != 2.5 and cfg.COMPANION_DUCK_ON_ASSISTANT == duck_before
        for apply in (cls._on_apply_mic, cls._on_apply_music, cls._on_apply_echo):
            apply(None)
        cfg = config_module.CFG
        assert (cfg.INPUT_DEVICE, cfg.MEDIA, cfg.MEDIA_DUCK_VOLUME) == ("hw:test", "duck", 0.35), cfg
        assert cfg.COMPANION_DUCK_ON_ASSISTANT == (not duck_before)
        assert (cfg.TALK_ECHO_GUARD, cfg.TALK_BARGE_IN_MARGIN) == ("headset", 2.5), cfg
    finally:
        restore()
        cls._media_combo.set_active_id("resume")
        cls._talk_echo_guard.set_active_id("speakers")
    print("✓ microphone, music and echo guard are written by their own Apply writers")


def test_nothing_outside_appearance_writes_before_apply():
    """Flip every control that used to write at once: no file is touched until Apply."""
    from loquivox import config_io
    from loquivox.state import STATE, SettingsManager
    cls = SettingsDialog
    wrote = []
    real = (SettingsManager.save, SettingsManager.update, config_io.update_section)
    SettingsManager.save = staticmethod(lambda *a, **k: wrote.append("save"))
    SettingsManager.update = staticmethod(lambda *a, **k: wrote.append("update"))
    config_io.update_section = lambda *a, **k: wrote.append("section")
    before = (STATE.ai_provider, STATE.tts_enabled, STATE.tts_model, STATE.tts_voice)
    try:
        other = next(p for p in cls._chat_provider.get_model() if p[1] != STATE.ai_provider)[1]
        cls._chat_provider.set_active_id(other)
        cls._tts_enabled_check.set_active(not STATE.tts_enabled)
        engines = [r[1] for r in cls._tts_engine_combo.get_model()]
        cls._tts_engine_combo.set_active_id(next(e for e in engines if e != STATE.tts_model))
        cls._voice_combo.set_active(len(cls._voice_combo.get_model()) - 1)
        for name, *_rest in cls.PRESETS:
            button = next(b for b in _buttons(_tab("Models & keys")) if b.get_label() == name)
            button.clicked()
        assert not wrote, wrote
        assert before == (STATE.ai_provider, STATE.tts_enabled, STATE.tts_model, STATE.tts_voice)
    finally:
        SettingsManager.save, SettingsManager.update = real[:2]
        config_io.update_section = real[2]
        cls._chat_provider.set_active_id(before[0])
        cls._tts_enabled_check.set_active(before[1])
        cls._tts_engine_combo.set_active_id(before[2])
    print("✓ providers, voice and presets wait for Apply")


def test_a_preset_fills_the_widgets_and_apply_saves_them():
    from loquivox.state import STATE
    cls = SettingsDialog
    restore = _tmp_config()
    saved = (STATE.tts_model, STATE.tts_voice)
    try:
        button = next(b for b in _buttons(_tab("Models & keys")) if b.get_label() == "Private")
        button.clicked()
        assert cls._engine_combo.get_active_id() == "cascade"
        assert cls._backend_combo.get_active() == [b[0] for b in cls._BACKENDS].index("whispercpp")
        assert cls._tts_engine_combo.get_active_id() == "piper"
        assert cls._voice_combo.get_active_id() == "fr_FR-siwis-medium"
        assert STATE.tts_model != "piper" or saved[0] == "piper"
        cls._on_apply_voice(None)
        assert (STATE.tts_model, STATE.tts_voice) == ("piper", "fr_FR-siwis-medium")
    finally:
        restore()
        STATE.tts_model, STATE.tts_voice = saved
        cls._tts_engine_combo.set_active_id(saved[0])
    print("✓ a preset only fills the form; Apply saves it")


def test_models_are_set_in_the_role_table_and_nowhere_else():
    cls, where = SettingsDialog, _where()
    roles = ("Answers", "Final text", "Vision", "Web lookup", "Memory judge")
    for role in roles:
        row = _control("Models & keys", role)
        assert isinstance(row, Gtk.Box), role
        combos = [w for w in row.get_children() if isinstance(w, Gtk.ComboBox)]
        assert len(combos) == 2, (role, "a provider and a model")
    for name in ("_agent_provider", "_agent_model", "_chat_provider", "_chat_model",
                 "_vision_provider", "_vision_model", "_research_provider", "_research_model",
                 "_judge_provider", "_judge_model"):
        assert where[id(getattr(cls, name))] == ("Models & keys", "Models by role"), name
    for name in ("_agent_provider", "_judge_provider"):
        assert getattr(cls, name).get_model()[0][0] == "Same as chat", name
    tools = {w.get_text() for t, s, sw in _leaves(cls._instance) if t == "Tools"
             for w in _widgets(sw) if isinstance(w, Gtk.Label) and w.get_name() == "field-label"}
    assert not tools & {"Provider", "Model"}, tools
    print("✓ every model role is a row of the table, and the Tools tab has no model field")


def test_the_role_table_applies():
    import time
    from loquivox import config as config_module
    from loquivox.services.ai import AIService
    from loquivox.state import STATE
    cls = SettingsDialog
    restore = _tmp_config()
    saved = (STATE.ai_provider, STATE.ai_chat_model, STATE.ai_vision_model,
             STATE.ai_agent_provider, STATE.ai_agent_model,
             STATE.ai_judge_provider, STATE.ai_judge_model, STATE.ai_vision_provider)
    try:
        cls._vision_provider.set_active_id("openai")
        cls._chat_provider.set_active_id("groq")
        cls._chat_model.get_child().set_text("chat-m")
        cls._vision_model.get_child().set_text("vision-m")
        cls._agent_provider.set_active_id("openai")
        cls._agent_model.get_child().set_text("agent-m")
        cls._research_provider.set_active_id("openai")
        cls._research_model.get_child().set_text("search-m")
        cls._judge_provider.set_active_id("")
        cls._judge_model.get_child().set_text("judge-m")
        assert STATE.ai_chat_model != "chat-m", "must wait for Apply"
        cls._on_apply_models(None)
        assert (STATE.ai_provider, STATE.ai_chat_model, STATE.ai_vision_model) == (
            "groq", "chat-m", "vision-m")
        assert STATE.ai_vision_provider == "openai"
        assert AIService.agent_target() == ("openai", "agent-m")
        assert AIService.judge_target() == ("groq", "judge-m")
        cfg = config_module.CFG
        assert (cfg.RESEARCH_PROVIDER, cfg.MODEL_RESEARCH) == ("openai", "search-m")
    finally:
        restore()
        (STATE.ai_provider, STATE.ai_chat_model, STATE.ai_vision_model,
         STATE.ai_agent_provider, STATE.ai_agent_model,
         STATE.ai_judge_provider, STATE.ai_judge_model, STATE.ai_vision_provider) = saved
    print("✓ the role table writes the five roles on Apply")


def test_read_aloud_keeps_both_cases():
    """Chat answers (F10, Sound) and F4/F6 replies (Legacy) are two switches."""
    from loquivox import config as config_module
    cls = SettingsDialog
    assert _on_tab(cls._tts_enabled_check, "Sound")
    assert _on_tab(cls._talk_speak_check, "Legacy")
    labels = {cls._tts_enabled_check.get_label(), cls._talk_speak_check.get_label()}
    assert len(labels) == 2 and all("aloud" in l for l in labels), labels
    restore = _tmp_config()
    try:
        cls._talk_speak_check.set_active(False)
        cls._on_apply_talk(None)
        assert config_module.CFG.TALK_SPEAK_REPLIES is False
        cls._on_apply_voice(None)
        assert config_module.CFG.TALK_SPEAK_REPLIES is False, "the voice writer must not own it"
    finally:
        restore()
        cls._talk_speak_check.set_active(True)
    print("✓ both read-aloud switches are written by their own writer")


#: what only F4/F6 read: the Legacy tab
LEGACY = ("_engine_combo", "_realtime_model", "_realtime_voice", "_adv_realtime_transcribe",
          "_talk_depth", "_talk_free_kbd_check", "_talk_speak_check", "_talk_shot_check",
          "_talk_phrase_check", "_talk_model_check", "_talk_autopaste_check",
          "_adv_vad_min_speech")

#: the [talk] settings the companion uses or inherits: never on Legacy
COMPANION_NEEDS = {
    ("Companion", "Voice defaults"): (
        "_live_provider", "_gemini_model", "_gemini_voice", "_live_voice",
        "_live_delegation", "_live_backend", "_live_web_search", "_talk_instructions",
        "_adv_live_model"),
    ("Companion", "Presence"): ("_talk_semantic_check", "_adv_vad_threshold",
                                "_adv_vad_silence"),
    ("Tools", "Writing & screen"): ("_talk_shot_region", "_talk_shot_cursor",
                                    "_talk_shot_max", "_talk_shot_clip"),
    ("Sound", "Echo guard"): ("_talk_echo_guard", "_talk_barge_margin"),
}


def test_legacy_is_last_and_holds_only_f4_and_f6():
    cls, where = SettingsDialog, _where()
    assert TABS[-1] == "Legacy"
    for name in LEGACY:
        assert where.get(id(getattr(cls, name)), ("?",))[0] == "Legacy", (name, where.get(id(getattr(cls, name))))
    for spot, names in COMPANION_NEEDS.items():
        for name in names:
            assert where.get(id(getattr(cls, name))) == spot, (name, where.get(id(getattr(cls, name))))
    stray = [a for a, w in vars(cls).items()
             if isinstance(w, Gtk.Widget) and where.get(id(w), ("",))[0] == "Legacy"
             and a not in LEGACY and not a.endswith(("_status", "_test"))]
    assert not stray, f"on Legacy but not listed: {stray}"
    print("✓ Legacy is last; what the companion needs is outside it")


def test_applying_an_existing_config_changes_nothing():
    """Open the window on a config.toml of one's own, Apply: same [talk]/[companion]."""
    import dataclasses
    from loquivox import config as config_module
    restore = _tmp_config()
    try:
        config_module.CONFIG_FILE.write_text("""
[talk]
engine = "realtime"
realtime_model = "rt-x"
realtime_voice = "cedar"
live_provider = "google"
gemini_model = "g-x"
gemini_voice = "Puck"
live_voice = "cedar"
live_delegation = "client"
live_backend_model = "b-x"
live_web_search = "native"
live_model = "l-x"
realtime_transcribe = "whisper-1"
instructions = "Tutoie-moi."
depth = "deep"
semantic_turns = false
free_keyboard = true
finish_on_phrase = false
finish_by_model = false
auto_paste = true
speak_replies = false
screenshot = true
screenshot_region = "cursor"
screenshot_cursor_px = 900
screenshot_max_px = 1024
screenshot_restore_clipboard = true
vad_threshold = 0.04
silence_ms = 900
min_speech_ms = 300

[companion]
live_provider = ""
""")
        config_module.reload_config()
        read = lambda: {f.name: getattr(config_module.CFG, f.name)
                        for f in dataclasses.fields(config_module.CFG)
                        if f.name.startswith(("TALK_", "COMPANION_"))}
        before = read()
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
        SettingsDialog._apply_all(None)
        after = read()
        changed = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        assert not changed, changed
    finally:
        restore()
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
    print("✓ an existing config.toml reads the same after Apply")


def test_the_f4_f6_keys_come_last():
    from loquivox.ui.hotkey_bar import HotkeyBar
    from loquivox.i18n import _
    from loquivox.config import HOTKEY_DESCRIPTIONS
    rows = [desc for _keys, desc in HotkeyBar.rows()]
    assert rows[-2:] == [_(HOTKEY_DESCRIPTIONS["ai"]), _(HOTKEY_DESCRIPTIONS["talk"])], rows
    hot = [w.get_text() for w in _widgets(_tab("Hotkeys"))
           if isinstance(w, Gtk.Label) and w.get_name() == "field-label"]
    assert hot[-2:] == ["Conversation — chat", "Conversation — write"], hot
    assert {"ai", "talk"} <= set(SettingsDialog._hotkey_entries)
    print("✓ F4 and F6 close the hotkey list and the hotkey bar")


#: (tab, sub-page) -> the widgets of its « Advanced » fold: what used to exist
#: in config.toml only
ADVANCED = {
    ("Legacy", "Engine"): ("_adv_realtime_transcribe",),
    ("Legacy", "Flow"): ("_adv_vad_min_speech",),
    ("Companion", "Voice defaults"): ("_adv_live_model",),
    ("Companion", "Presence"): ("_adv_vad_threshold", "_adv_vad_silence",
                                "_adv_comp_idle", "_adv_comp_stop", "_adv_listen_model"),
    ("Sound", "Microphone & music"): ("_adv_duck_hold",),
    ("Tools", "Writing & screen"): ("_adv_look_tool",),
    ("Tools", "MCP servers"): ("_adv_agent_turns", "_adv_agent_sec"),
}


def _sub(tab: str, sub: str) -> Gtk.Widget:
    return _tab(tab).get_nth_page(SUBTABS[tab].index(sub))


def test_the_advanced_fold_exposes_what_only_config_had():
    """Each listed setting sits under a collapsed « Advanced » on its own page."""
    cls = SettingsDialog
    for (tab, sub), attrs in ADVANCED.items():
        page = _sub(tab, sub)
        folds = [w for w in _widgets(page) if isinstance(w, Gtk.Expander)
                 and w.get_label() == "Advanced"]
        assert len(folds) == 1, (tab, sub, folds)
        assert not folds[0].get_expanded(), f"{tab}/{sub}: fold starts open"
        for attr in attrs:
            assert _under(getattr(cls, attr), folds[0]), f"{attr} is not under Advanced"
    print("✓ the advanced settings sit under a closed « Advanced » on their page")


def test_the_advanced_fold_applies():
    from loquivox import config as config_module
    cls = SettingsDialog
    restore = _tmp_config()
    try:
        cls._adv_live_model.set_text("gpt-live-x")
        cls._adv_realtime_transcribe.set_text("whisper-1")
        cls._adv_vad_threshold.set_value(0.05)
        cls._adv_vad_silence.set_value(700)
        cls._adv_vad_min_speech.set_value(250)
        cls._adv_agent_turns.set_value(5)
        cls._adv_agent_sec.set_value(45)
        cls._adv_look_tool.set_active(False)
        cls._adv_comp_idle.set_value(20)
        cls._adv_comp_stop.set_text("Tais-toi, STOP ,")
        cls._adv_duck_hold.set_value(2)
        cls._on_apply_advanced(None)
        cfg = config_module.CFG
        assert (cfg.TALK_LIVE_MODEL, cfg.TALK_REALTIME_TRANSCRIBE) == ("gpt-live-x", "whisper-1")
        assert (cfg.TALK_VAD_THRESHOLD, cfg.TALK_VAD_SILENCE_MS,
                cfg.TALK_VAD_MIN_SPEECH_MS) == (0.05, 700, 250)
        assert (cfg.AGENT_MAX_TURNS, cfg.AGENT_MAX_SEC) == (5, 45.0)
        assert cfg.TALK_LOOK_TOOL is False
        assert cfg.COMPANION_IDLE_TIMEOUT == 20.0
        assert cfg.COMPANION_STOP_PHRASES == ("tais-toi", "stop"), cfg.COMPANION_STOP_PHRASES
        assert cfg.COMPANION_DUCK_HOLD_SEC == 2.0
        assert any(h == cls._on_apply_advanced for h, _s in cls._appliers), \
            "the one Apply does not reach the advanced writer"
    finally:
        restore()
    print("✓ the advanced fold writes config.toml through the one Apply")


def test_no_label_appears_twice_in_the_window():
    """A field label or a card title is read once; a hotkey takes its tab's name."""
    from collections import Counter
    seen = Counter()
    for w in _widgets(_notebook(SettingsDialog._instance)):
        if not isinstance(w, Gtk.Label):
            continue
        if w.get_name() == "field-label" and w.get_text():
            seen[w.get_text()] += 1
        elif (w.get_label() or "").startswith('<span size="large"'):
            seen[w.get_text()] += 1
    dupes = sorted(t for t, n in seen.items() if n > 1)
    assert not dupes, dupes
    assert "" not in seen, "a card title failed to parse (unescaped &?)"
    hot = [w.get_text() for w in _widgets(_tab("Hotkeys"))
           if isinstance(w, Gtk.Label) and w.get_name() == "field-label"]
    for old in ("AI Chat", "Talk", "Pin Chat", "TTS Toggle"):
        assert old not in hot, hot
    assert sum(h.startswith("Conversation") for h in hot) == 2, hot
    print("✓ no duplicate label; hotkeys are named after the tabs")


def test_mcp_state_follows_the_servers_without_reopening():
    from loquivox.services import mcp_tools
    real = mcp_tools.status
    rows = [{"name": "demo", "enabled": True, "state": "starting", "error": "",
             "tools": {}}]
    mcp_tools.status = lambda: rows
    try:
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
        check = _control("Tools", "demo")
        assert "starting" in check.get_label(), check.get_label()
        rows[0].update(state="up", tools={"ping": False, "act": True})
        SettingsDialog._mcp_refresh()
        assert "up" in check.get_label() and "starting" not in check.get_label()
        side = [w for w in _widgets(_sub("Tools", "MCP servers"))
                if isinstance(w, Gtk.Label) and "ping" in w.get_text()]
        assert side, "the tool list did not appear"
    finally:
        mcp_tools.status = real
    print("✓ the MCP card follows the servers' state live")


def test_the_confirm_choice_applies_without_a_restart():
    """Each of the three choices, written by Apply, is the policy of the very next call."""
    from loquivox import config as config_module
    from loquivox.config_io import update_section
    from loquivox.services import mcp_tools
    update_section("mcp.servers.demo", {"command": "/nonexistent", "enabled": True,
                                        "confirm": "whatever"})
    config_module.reload_config()
    try:
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
        combo = _control("Tools", "Before acting on demo")
        assert combo.get_active_id() == "always", "an unknown value must show as « always »"
        for choice in ("never", "auto", "always"):
            combo.set_active_id(choice)
            assert mcp_tools.confirm_policy("demo") != choice, "written before Apply"
            SettingsDialog._apply_all(None)
            assert mcp_tools.confirm_policy("demo") == choice, choice
    finally:
        update_section("mcp.servers.demo", {"enabled": False})
        config_module.reload_config()
        mcp_tools.stop()
    print("✓ auto / always / never apply at once, without a restart")


def test_rules_can_open_config_toml():
    from loquivox.services import rules
    calls = []
    real = rules.subprocess.Popen
    # the module is the process's own: only xdg-open is held back (subprocess.run uses it too)
    rules.subprocess.Popen = lambda cmd, *a, **k: (
        calls.append(cmd) if cmd[0] == "xdg-open" else real(cmd, *a, **k))
    try:
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
        btns = [b for b in _buttons(_sub("Tools", "Rules"))
                if b.get_label() == "Open config.toml"]
        assert len(btns) == 1, btns
        btns[0].clicked()
    finally:
        rules.subprocess.Popen = real
    assert calls and calls[0][0] == "xdg-open" and calls[0][1].endswith("config.toml"), calls
    print("✓ Rules has a button that opens config.toml")


def test_facts_dated_alike_keep_distinct_labels():
    """remember_session writes up to 3 facts the same day; each row needs its own label."""
    from loquivox.services import memory
    real = memory.FACTS_FILE
    memory.FACTS_FILE = real.with_name("facts-labels.toml")
    try:
        memory.add_fact("un"); memory.add_fact("deux")
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
        test_no_label_appears_twice_in_the_window()
    finally:
        memory.FACTS_FILE.unlink(missing_ok=True)
        memory.FACTS_FILE = real
        SettingsDialog._instance.destroy()
        SettingsDialog.show()
    print("✓ two facts of the same day do not repeat a label")


def test_the_desktop_card_allows_by_ticking_and_never_the_refused():
    """Tools › Desktop: two modes, two lists; a refused application cannot be ticked."""
    import tempfile
    from loquivox import config as config_module, config_io
    from loquivox.services import desktop

    names = {"org.gnome.Nautilus": "Files", "org.gnome.TextEditor": "Text Editor",
             "libreoffice-writer": "Writer", "obsidian": "Obsidian", "Alacritty": "Alacritty",
             "firefox": "Firefox", "org.keepassxc.KeePassXC": "KeePassXC", "loquivox": "Loquivox",
             "org.example.Mine": "Mine", "cursor": "Cursor"}
    real = (desktop.installed_apps, desktop.open_apps, desktop.app_name, desktop.sha256,
            config_module.CONFIG_FILE)
    desktop.installed_apps = lambda: [a for a in names if a != "org.example.Mine"]
    desktop.open_apps = lambda: ["org.example.Mine", "firefox"]
    desktop.app_name = lambda a: names.get(a, a)
    with tempfile.TemporaryDirectory() as d:
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d) / "config.toml"
        try:
            # a terminal written by hand in the file is neither ticked nor kept
            config_io.update_section("desktop", {"mode": "only", "apps": ["obsidian", "Alacritty"]})
            config_module.reload_config()
            SettingsDialog._instance.destroy()
            SettingsDialog.show()
            page = _sub("Tools", "Desktop")
            boxes = {w.app_id: w for w in _widgets(page) if hasattr(w, "app_id")}
            assert set(boxes) == set(names), set(boxes) ^ set(names)
            refused = {"Alacritty", "org.keepassxc.KeePassXC", "loquivox"}
            for app_id, box in boxes.items():
                assert box.get_sensitive() is (app_id not in refused), app_id
                assert box.get_active() is (app_id == "obsidian"), app_id
            assert "(terminal)" in boxes["Alacritty"].get_label()
            texts = " ".join(w.get_label() or "" for w in _widgets(page) if isinstance(w, Gtk.Label))
            for said in ("Suggested", "Open now", "Refused", "showing a password field", "only apply to that plugin",
                         "ACCESSIBILITY_ENABLED=1",
                         "--force-renderer-accessibility", "with pictures switched on", "clipboard history", "--install"):
                assert said in texts, said
            boxes["org.gnome.Nautilus"].set_active(True)
            search = next(w for w in _widgets(page) if isinstance(w, Gtk.SearchEntry))
            search.set_text("writer")
            search.emit("search-changed")
            assert [a for a, b in boxes.items() if b.get_visible()] == ["libreoffice-writer"]
            refresh = next(b for b in _buttons(page) if b.get_label() == "Refresh")
            refresh.clicked()          # rebuilt: the ticks stay
            boxes = {w.app_id: w for w in _widgets(page) if hasattr(w, "app_id")}
            assert boxes["org.gnome.Nautilus"].get_active() and boxes["obsidian"].get_active()
            _control("Tools", "Act on the desktop").set_active(True)
            _control("Tools", "Ask before acting").set_active_id("always")
            _control("Tools", "Pointer").set_active(False)
            assert not _control("Tools", "Pictures").get_active()     # off until asked
            _control("Tools", "Pictures").set_active(True)
            SettingsDialog._apply_all(None)
            cfg = config_module.CFG
            assert (cfg.DESKTOP, cfg.DESKTOP_APPS, cfg.DESKTOP_CONFIRM, cfg.DESKTOP_CURSOR) == (
                True, ("obsidian", "org.gnome.Nautilus"), "always", False), cfg
            assert cfg.DESKTOP_IMAGES and cfg.DESKTOP_MODE == "only", cfg

            # « all, except… »: the editors are there already; exclude, allow, add back
            page = _sub("Tools", "Desktop")
            mode = _control("Tools", "Which applications")
            mode.set_active_id("except")
            adder = next(w for w in _widgets(page) if isinstance(w, Gtk.ComboBoxText) and w.get_has_entry())

            def press(text):
                next(b for b in _buttons(page) if b.get_label() == text).clicked()

            def rows():
                return {w.get_tooltip_text().split("  —  ")[1]: w for w in _widgets(page)
                        if isinstance(w, Gtk.Label) and "  —  " in (w.get_tooltip_text() or "")
                        and not isinstance(w.get_parent(), Gtk.CheckButton)}
            assert set(rows()) == {"cursor"}, set(rows())
            adder.get_child().set_text("Obsidian")          # by its name
            press("Exclude")
            adder.get_child().set_text("org.example.Other")  # or by an id typed
            press("Exclude")
            assert set(rows()) == {"cursor", "obsidian", "org.example.Other"}, set(rows())
            for app_id in ("cursor", "org.example.Other"):
                next(b for b in _buttons(rows()[app_id].get_parent()) if b.get_label() == "Allow").clicked()
            assert set(rows()) == {"obsidian"}, set(rows())
            SettingsDialog._apply_all(None)
            cfg = config_module.CFG
            assert (cfg.DESKTOP_MODE, cfg.DESKTOP_EXCLUDED, cfg.DESKTOP_EDITORS_ALLOWED) == (
                "except", ("obsidian",), ("cursor",)), cfg
            assert cfg.DESKTOP_APPS == ("obsidian", "org.gnome.Nautilus"), "the ticked list is kept"
            mode.set_active_id("only")
            SettingsDialog._apply_all(None)
            cfg = config_module.CFG
            assert (cfg.DESKTOP_MODE, cfg.DESKTOP_APPS, cfg.DESKTOP_EXCLUDED, cfg.DESKTOP_EDITORS_ALLOWED) == (
                "only", ("obsidian", "org.gnome.Nautilus"), ("obsidian",), ("cursor",)), cfg
        finally:
            (desktop.installed_apps, desktop.open_apps, desktop.app_name, desktop.sha256,
             config_module.CONFIG_FILE) = real
            config_io.CONFIG_FILE = real[-1]
            config_module.reload_config()
            SettingsDialog._instance.destroy()
            SettingsDialog.show()
    print("✓ applications are ticked in the card; the refused ones cannot be")


def test_the_chrome_card_sets_access_sites_and_confirmation():
    """Tools › Chrome: everything is set in the app; an unreadable site blocks the save."""
    import tempfile
    from loquivox import config as config_module, config_io
    from loquivox.services import chrome, mcp_tools

    real = (config_module.CONFIG_FILE, mcp_tools.sync)
    mcp_tools.sync = lambda *a: None                # no server from a settings test
    with tempfile.TemporaryDirectory() as d:
        config_module.CONFIG_FILE = config_io.CONFIG_FILE = Path(d) / "config.toml"
        try:
            config_module.reload_config()
            SettingsDialog._instance.destroy()
            SettingsDialog.show()
            page = _sub("Tools", "Chrome")
            access = _control("Tools", "It may")
            mode = _control("Tools", "Visible sites")
            blocked = _control("Tools", "Blocked sites")
            allowed = _control("Tools", "Allowed sites")
            assert access.get_active_id() == "read" and mode.get_active_id() == "blocked"
            assert not _control("Tools", "Ask before acting in Chrome").get_sensitive()
            assert blocked.get_sensitive() and not allowed.get_sensitive()
            texts = " ".join(w.get_label() or "" for w in _widgets(page) if isinstance(w, Gtk.Label))
            assert "chrome://inspect/#remote-debugging" in texts
            _control("Tools", "Chrome access").set_active(True)
            access.set_active_id("act")
            _control("Tools", "Ask before acting in Chrome").set_active_id("always")
            blocked.get_child().get_buffer().set_text("Bank.example.com\nmail.example.org, x.fr")
            mode.set_active_id("allowed")
            allowed.get_child().get_buffer().set_text("*")
            SettingsDialog._apply_all(None)
            assert not config_module.CFG.CHROME, "saved with an entry that is not a site"
            allowed.get_child().get_buffer().set_text("docs.example.com")
            SettingsDialog._apply_all(None)
            cfg = config_module.CFG
            assert (cfg.CHROME, cfg.CHROME_ACCESS, cfg.CHROME_CONFIRM, cfg.CHROME_SITES) == (
                True, "act", "always", "allowed"), cfg
            assert cfg.CHROME_BLOCKED == ("Bank.example.com", "mail.example.org", "x.fr")
            assert cfg.CHROME_ALLOWED == ("docs.example.com",)
            assert not chrome.site_allowed("https://bank.example.com/")
            assert chrome.site_allowed("https://docs.example.com/a")
        finally:
            config_module.CONFIG_FILE, mcp_tools.sync = real
            config_io.CONFIG_FILE = real[0]
            config_module.reload_config()


if __name__ == "__main__":
    test_every_tab_builds()
    test_window_fits_its_default_width()
    test_label_columns_align()
    test_no_subpage_needs_more_than_a_screen_and_a_half()
    test_a_plugin_can_aim_at_a_subpage()
    test_one_apply_button_outside_the_scroll()
    test_apply_runs_every_tab()
    test_handlers_find_their_widgets()
    test_greying_a_control_greys_its_label()
    test_wheel_over_a_control_scrolls_the_page()
    test_companion_settings_apply_without_editing_toml()
    test_conversation_settings_say_where_they_apply()
    test_settings_live_where_they_are_used()
    test_every_bubble_style_is_offered()
    test_the_bubble_theme_and_size_are_chosen_in_appearance_only()
    test_choosing_a_size_resizes_the_bubble_and_the_preview_at_once()
    test_choosing_a_theme_restyles_the_bubble_at_once()
    test_the_cursor_look_is_chosen_in_appearance_and_applies_at_once()
    test_the_bubble_preview_shows_every_state_and_the_stowed_form()
    test_the_preview_timer_stops_with_its_page_and_window()
    test_tray_only_settings_are_set_from_the_dialog()
    test_dependent_fields_grey_out()
    test_live_fields_are_the_engines_and_the_companion_has_its_own()
    test_every_companion_setting_is_on_the_companion_tab()
    test_companion_live_settings_apply_and_are_documented()
    test_read_aloud_is_cascade_only()
    test_agent_model_is_a_combo()
    test_agent_models_are_listed_from_the_agent_provider()
    test_capture_group_says_f4_and_companion_always_capture()
    test_roles_prose_names_the_agent_and_the_chat_jobs()
    test_the_sound_tab_holds_mic_music_echo_and_voice()
    test_mic_music_and_echo_have_their_own_writers()
    test_nothing_outside_appearance_writes_before_apply()
    test_a_preset_fills_the_widgets_and_apply_saves_them()
    test_models_are_set_in_the_role_table_and_nowhere_else()
    test_the_role_table_applies()
    test_read_aloud_keeps_both_cases()
    test_legacy_is_last_and_holds_only_f4_and_f6()
    test_applying_an_existing_config_changes_nothing()
    test_the_f4_f6_keys_come_last()
    test_f10_survives_an_apply_of_the_voice_page()
    test_a_custom_onnx_model_joins_the_wake_word_combo()
    test_apply_reports_an_invalid_onnx_even_without_a_running_companion()
    test_no_stale_wording()
    test_long_contents_keep_the_window_narrow()
    test_the_advanced_fold_exposes_what_only_config_had()
    test_the_advanced_fold_applies()
    test_no_label_appears_twice_in_the_window()
    test_mcp_state_follows_the_servers_without_reopening()
    test_the_confirm_choice_applies_without_a_restart()
    test_rules_can_open_config_toml()
    test_facts_dated_alike_keep_distinct_labels()
    test_the_desktop_card_allows_by_ticking_and_never_the_refused()
    test_the_chrome_card_sets_access_sites_and_confirmation()
    test_the_meeting_model_is_downloaded_only_on_the_button()
    SettingsDialog._instance.destroy()
    print("\nAll settings-layout checks passed.")
