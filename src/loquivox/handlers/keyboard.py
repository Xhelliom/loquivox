"""
Global keyboard listener using evdev.

Reads key events directly from /dev/input/ devices, which works on both
X11 and Wayland without any display server integration. Requires the
user to be in the 'input' group.
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import logging
import selectors
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Set, Tuple

import evdev
from evdev import InputDevice, ecodes

from loquivox.config import (
    CFG, MODIFIER_CODES, SESSION_MODES, POSTPROCESS_MAX_LEVEL, modifier_name, resolve_hotkeys,
)
from loquivox.handlers.mode import ModeHandler
from loquivox.i18n import _
from loquivox.managers.chat import ChatManager
from loquivox.managers.overlay import OverlayManager
from loquivox.services.audio import AudioService
from loquivox.services.clipboard import ClipboardService
from loquivox.services import dictation_grab, interrupt
from loquivox.services.tts import TTSService
from loquivox.state import STATE

logger = logging.getLogger(__name__)

#: "yes" wherever a modal waits for one — Enter, and the keypad's when it exists.
_CONFIRM_CODES: Tuple[int, ...] = (
    ecodes.KEY_ENTER, getattr(ecodes, "KEY_KPENTER", ecodes.KEY_ENTER),
)


#: How long a grab waits for every key to be up before going without it.
GRAB_WAIT_SEC = 2.0


def _key_down(devices: List[InputDevice]) -> bool:
    for dev in devices:
        try:
            if dev.active_keys():
                return True
        except OSError:
            pass  # unplugged: nothing of it can be stuck
    return False


def _grab_released(devices: List[InputDevice]) -> Optional[List[InputDevice]]:
    """
    Take the exclusive grab only if no key is down: grabbing between a press and
    its release hides the release from the compositor, which leaves Ctrl or Alt
    stuck in every other app. Returns the grabbed devices, or None (nothing is
    grabbed) while a key is held.
    """
    if _key_down(devices):
        return None
    grabbed = []
    for dev in devices:
        try:
            dev.grab()
            grabbed.append(dev)
        except Exception:
            pass  # grab is best-effort; the keys still get read
    if _key_down(devices):  # pressed between the check and the grab
        for dev in grabbed:
            try:
                dev.ungrab()
            except Exception:
                pass
        return None
    return grabbed


class GrabbedKeys:
    """
    Keyboard access for a modal flow that spans several waits (talk mode).

    A talk session runs for minutes across many waits — every spoken turn, then the review of the generated text — so it
    keeps the devices OPEN for its whole life: a key pressed while the model is
    thinking stays queued on our fd and is still there when the next wait
    starts, nothing is lost between turns.

    The exclusive grab, though, is taken only around the waits themselves
    (``with keys.exclusive():``) and dropped for the blocking work in between.
    Holding it across a network call would mean a hung request leaves the user
    with a frozen keyboard — never worth it. Keys pressed during those short
    gaps reach the focused app as well as us; keys pressed while we wait do not.

    The grab is never taken while a key is down (see ``_grab_released``): it
    stays pending, ``poll`` takes it at the release, and after ``GRAB_WAIT_SEC``
    the wait goes on without it. Keys are read the whole time.

    Use it as a context manager. It MUST be closed, and MUST run off the GTK
    main thread. Pointers are read but never grabbed (grabbing one freezes the
    cursor), exactly like the one-shot captures.
    """

    _wanted = False                     # what the caller asked for
    _deadline: Optional[float] = None   # set while the grab is pending

    def __init__(self) -> None:
        self._devices = KeyboardHandler._find_keyboards()
        self._selector = selectors.DefaultSelector()
        self._grabbed = False
        # Classified once: a device cannot grow a mouse while we hold its fd,
        # and capabilities() is an ioctl we would otherwise repeat per wait.
        self._grabbable: List[InputDevice] = []
        for dev in self._devices:
            try:
                self._selector.register(dev, selectors.EVENT_READ)
            except Exception:
                continue
            if not KeyboardHandler._is_pointer(dev):
                self._grabbable.append(dev)

    def __enter__(self) -> "GrabbedKeys":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    @property
    def grabbed(self) -> bool:
        """True while the exclusive grab is asked for (it may still be pending,
        or given up because a key stayed down) — what the bubble's keyboard
        switch is compared against, rather than a second copy of the answer."""
        return self._wanted

    @property
    def alive(self) -> bool:
        """False when no keyboard could be opened — there is nothing to wait on."""
        return bool(self._devices)

    @contextmanager
    def exclusive(self, grab: bool = True):
        """
        Hold the exclusive grab for the duration of the block — wrap every wait
        on the user, and nothing else.

        ``grab=False`` waits without taking it (``TALK_FREE_KEYBOARD``): the
        keys still reach us, and they reach the focused app too. The session
        then answers to its own hotkey only — see ``talk_listen_keys``.
        """
        self.follow(grab)
        try:
            yield self
        finally:
            self.follow(False)

    def follow(self, grab: bool) -> None:
        """
        Take or drop the grab in the middle of a wait, when the user flips the
        bubble's keyboard switch. A no-op when it already matches. Never blocks.
        """
        if not grab:
            self._wanted, self._deadline = False, None
            self._ungrab()
        elif not self._wanted:
            import time

            self._wanted, self._deadline = True, time.monotonic() + GRAB_WAIT_SEC
            self._grab()

    def _grab(self) -> None:
        """One attempt at a pending grab."""
        if self._grabbed or self._deadline is None:
            return
        import time

        if _grab_released(self._grabbable) is not None:
            self._grabbed, self._deadline = True, None
        elif time.monotonic() >= self._deadline:
            self._deadline = None
            print("⚠️  A key stayed down — going on without grabbing the keyboard")

    def _ungrab(self) -> None:
        if not self._grabbed:
            return
        for dev in self._grabbable:
            try:
                dev.ungrab()
            except Exception:
                pass
        self._grabbed = False
        # The key-ups that happened while we held the grab never reached the
        # listener, so its view of what is held is stale — drop it.
        KeyboardHandler._held.clear()
        KeyboardHandler._active.clear()

    def poll(self, mapping: Dict[int, Any], timeout: float) -> Optional[Any]:
        """
        Wait up to ``timeout`` seconds for one of ``mapping``'s keys (keycode →
        whatever the caller wants back) and return its value, or None if none
        came. Key-ups and autorepeats are ignored, so a held key fires exactly
        once. Values are opaque: a verdict string for the review panel, a
        ``("set", level)`` tuple for the refinement chooser.
        """
        import time

        deadline = time.monotonic() + timeout
        while True:
            self._grab()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if self._deadline is not None:
                remaining = min(remaining, 0.02)  # look again for the release
            for key_obj, _mask in self._selector.select(timeout=remaining):
                try:
                    events = list(key_obj.fileobj.read())
                except Exception:
                    continue
                for event in events:
                    if event.type != ecodes.EV_KEY or event.value != 1:
                        continue
                    # grabbed, a key reaches us alone: whoever acts must hear of it from here
                    interrupt.stop("key")
                    action = mapping.get(event.code)
                    if action is not None:
                        return action

    def close(self) -> None:
        """Ungrab and close every device (safe to call more than once)."""
        self.follow(False)
        for dev in self._devices:
            try:
                self._selector.unregister(dev)
            except Exception:
                pass
            try:
                dev.close()
            except Exception:
                pass
        self._devices = []
        self._grabbable = []
        try:
            self._selector.close()
        except Exception:
            pass


class KeyboardHandler:
    """Global keyboard listener using evdev (works on X11 + Wayland)."""

    # Resolved bindings keyed by TRIGGER keycode → list of (mode, modifier
    # groups). Rebuilt by reload_hotkeys() so settings edits apply live. The
    # listener tracks held keys (_held) so combos like ALT+SPACE match; _active
    # remembers which mode a trigger fired so its key-up releases the right one.
    _BY_TRIGGER: Dict[int, List[Tuple[str, Tuple[frozenset, ...]]]] = {}
    _held: set = set()
    _active: Dict[int, str] = {}
    _scope: str = "all"     # [hotkeys] active, set by reload_hotkeys
    _listened: Dict[str, InputDevice] = {}   # path → device, the listener's own

    @classmethod
    def set_scope(cls, scope: str, bindings: Optional[Dict[str, Any]] = None) -> None:
        """The one writer of ``[hotkeys] active``: save it (with the Settings
        ``bindings``, if any, in the same pass), apply it live."""
        from loquivox.config import reload_config
        from loquivox.config_io import update_section
        update_section("hotkeys", {**(bindings or {}), "active": scope})
        cls.reload_hotkeys(reload_config())

    @classmethod
    def reload_hotkeys(cls, config: Any = None) -> None:
        """
        Rebuild the trigger→bindings map from ``config`` (or the live ``CFG``).

        Called once at import time and again by the settings UI after the user
        edits hotkeys, so new bindings take effect immediately without a
        restart. Bindings sharing a trigger are sorted most-specific-first (most
        modifiers), so a combo (ALT+SPACE) wins over the bare key (SPACE) when
        its modifiers are held. A brand-new dict is assigned (never mutated in
        place) so the listener thread always reads a consistent map.
        """
        cfg = config if config is not None else CFG
        by_trigger: Dict[int, List[Tuple[str, Tuple[frozenset, ...]]]] = {}
        for mode_id, bindings in resolve_hotkeys(cfg).items():
            for trigger, mods in bindings:
                by_trigger.setdefault(trigger, []).append((mode_id, mods))
        for entries in by_trigger.values():
            entries.sort(key=lambda b: len(b[1]), reverse=True)
        cls._BY_TRIGGER = by_trigger
        cls._scope = getattr(cfg, "HOTKEYS_ACTIVE", "all")

    @staticmethod
    def _is_keyboard(dev: InputDevice) -> bool:
        """Heuristic: a device with EV_KEY exposing typical keyboard keys."""
        try:
            caps = dev.capabilities()
        except Exception:
            return False
        if ecodes.EV_KEY not in caps:
            return False
        key_caps = caps[ecodes.EV_KEY]
        # Require some function/letter keys to filter out mice, lid switches, etc.
        return ecodes.KEY_F1 in key_caps or ecodes.KEY_A in key_caps

    @staticmethod
    def _is_pointer(dev: InputDevice) -> bool:
        """
        True if the device also drives a pointer (mouse / touchpad).

        Some keyboards-with-extra-keys are really mice (e.g. a Logitech G900
        exposes keyboard-mapped G-keys): they pass ``_is_keyboard`` but carry the
        cursor, so ``grab()``-ing them freezes the mouse. We read them (their keys
        still work) but must never grab them.
        """
        try:
            caps = dev.capabilities()
        except Exception:
            return False
        if ecodes.EV_REL in caps or ecodes.EV_ABS in caps:
            return True
        keys = caps.get(ecodes.EV_KEY, [])
        return any(b in keys for b in (ecodes.BTN_LEFT, ecodes.BTN_MOUSE, ecodes.BTN_TOUCH))

    @classmethod
    def _find_keyboards(cls) -> List[InputDevice]:
        """Discover all keyboard input devices (opens a fresh handle each)."""
        keyboards = []
        for path in evdev.list_devices():
            try:
                dev = InputDevice(path)
            except Exception:
                continue
            if cls._is_keyboard(dev):
                keyboards.append(dev)
                logger.debug("Found keyboard: %s (%s)", dev.name, dev.path)
            else:
                try:
                    dev.close()
                except Exception:
                    pass

        if not keyboards:
            logger.warning(
                "No keyboard devices found! "
                "Make sure you are in the 'input' group: "
                "sudo usermod -aG input $USER"
            )
        return keyboards

    @staticmethod
    def keycode_to_name(code: int) -> Optional[str]:
        """Reverse an evdev keycode to a clean key name (e.g. 'HOME'), or None."""
        name = ecodes.KEY.get(code)
        if isinstance(name, (list, tuple)):
            name = name[0]
        return name.replace("KEY_", "") if name else None

    @classmethod
    def capture_next_key(cls, timeout: float = 6.0) -> Optional[str]:
        """
        Block until the next key (or chord) is pressed and return its spec, or
        None on timeout / no device. Returns a combo like ``"ALT+SPACE"`` when
        modifiers are held, a lone modifier name (``"RIGHTALT"``) if a modifier
        is tapped on its own, or a plain key name (``"F3"``) otherwise.

        Used by the settings UI's "capture" button. Devices are grabbed for the
        (short) duration so the keypress doesn't leak to the focused app or
        trigger an existing hotkey. Meant to run in a background thread; always
        ungrabs.
        """
        import time

        devices = cls._find_keyboards()
        if not devices:
            return None

        sel = selectors.DefaultSelector()
        for dev in devices:
            try:
                sel.register(dev, selectors.EVENT_READ)
            except Exception:
                continue
        # The button may have been pressed with Enter or Space, still down.
        give_up = time.monotonic() + GRAB_WAIT_SEC
        while ((grabbed := _grab_released(devices)) is None
               and time.monotonic() < give_up):
            time.sleep(0.02)
        grabbed = grabbed or []  # passive capture still works

        held: List[int] = []  # modifier keycodes currently down, in press order
        deadline = time.monotonic() + timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                for key_obj, _mask in sel.select(timeout=remaining):
                    try:
                        events = list(key_obj.fileobj.read())
                    except Exception:
                        continue
                    for event in events:
                        if event.type != ecodes.EV_KEY:
                            continue
                        code = event.code
                        if event.value == 1:  # key down
                            if code in MODIFIER_CODES:
                                if code not in held:
                                    held.append(code)  # part of a combo
                            else:
                                trigger = cls.keycode_to_name(code)
                                if trigger:
                                    mods = [modifier_name(c) for c in held]
                                    return "+".join([*mods, trigger])
                        elif event.value == 0 and code in held:  # modifier up
                            held.remove(code)
                            if not held:  # a lone modifier tapped → bind it as-is
                                name = cls.keycode_to_name(code)
                                if name:
                                    return name
        finally:
            for dev in grabbed:
                try:
                    dev.ungrab()
                except Exception:
                    pass
            for dev in devices:
                try:
                    sel.unregister(dev)
                except Exception:
                    pass
                try:
                    dev.close()
                except Exception:
                    pass

    @classmethod
    def _match_binding(cls, trigger: int) -> Optional[str]:
        """Mode whose chord (this trigger + currently-held modifiers) matches."""
        for mode, mods in cls._BY_TRIGGER.get(trigger, ()):  # most-specific first
            if not all(group & cls._held for group in mods):
                continue
            if mods:    # a modifier's release can get lost: ask the kernel
                cls._purge_released(keep=trigger)
                if not all(group & cls._held for group in mods):
                    continue
            if not cls._scope_allows(mode, bool(mods)):
                continue
            return mode
        return None

    @classmethod
    def _purge_released(cls, keep: Optional[int] = None) -> bool:
        """
        Drop from ``_held`` the keys the kernel no longer reports down on any
        listened keyboard (``keep``: the key whose press is being handled).
        False, and nothing changed, when that state cannot be read.
        """
        if not cls._listened:
            return False
        down = set() if keep is None else {keep}
        try:
            for dev in cls._listened.values():
                down.update(dev.active_keys())
        except OSError:
            return False
        cls._held &= down
        return True

    @classmethod
    def _scope_allows(cls, mode: str, is_chord: bool) -> bool:
        """The single filter of ``[hotkeys] active``: bare keys / chords cut here."""
        if cls._scope == "all" or is_chord and cls._scope == "chords":
            return True
        if mode in SESSION_MODES:   # Esc / Space: theirs while a session runs
            return bool(STATE.recording or STATE.talk_active
                        or STATE.stream_session is not None)
        return False

    @classmethod
    def _is_recording_mode(cls, mode: str) -> bool:
        """
        True for the modes whose key records while it is held.

        NOT ``mode in CFG.MODES``: that table is the overlay's appearance, and
        'talk' has an entry there for its look while owning the microphone
        through its own session rather than through the hold-key.
        """
        return mode in CFG.RECORDING_MODES

    @classmethod
    def trigger_codes(cls, action: str) -> Set[int]:
        """
        Keycodes currently bound to ``action``, from the live binding map — the
        same source the listener matches on, so a rebind is picked up for free.
        """
        return {code for code, entries in cls._BY_TRIGGER.items()
                if any(bound == action for bound, _mods in entries)}

    @classmethod
    def _handle_key_event(cls, event: evdev.InputEvent) -> None:
        """Track held keys and fire press/release on the matching chord."""
        code = event.code
        if event.value == 1:        # key down
            cls._held.add(code)
            mode = cls._match_binding(code)
            if mode is not None:
                cls._active[code] = mode
                cls._on_press(mode)
        elif event.value == 0:      # key up
            cls._held.discard(code)
            mode = cls._active.pop(code, None)
            if mode is not None:
                cls._on_release(mode)
        # event.value == 2 (autorepeat): ignore

    # Hotkeys that act on the session itself rather than starting a recording.
    @classmethod
    def _on_press(cls, mode: str) -> None:
        """Handle key press for a recognized mode."""
        if mode == "meeting":
            from loquivox.handlers import meeting  # lazy: avoid cycle
            meeting.toggle()
            return
        # A meeting owns the room: these would send its sound to a cloud engine
        # or speak over it.
        if STATE.meeting and (mode in ("talk", "ai") or cls._is_recording_mode(mode)):
            from loquivox.handlers import meeting
            meeting.refuse()
            return

        # Talk mode: a whole spoken conversation, driven by its own worker,
        # which owns the precondition (it owns the flag).
        # F4 is the same session with nothing written at the end: a conversation
        # about what is on screen and the text the user had selected.
        if mode in ("talk", "ai"):
            ModeHandler.start_talk_session(write=(mode == "talk"))
            return

        # The companion's silence key: a presence toggle, harmless mid-session
        # (it ends the companion's own conversation, never a talk session).
        if mode == "companion":
            from loquivox.handlers import companion  # lazy: avoid cycle
            companion.toggle_silence()
            return

        # The companion's wake key: opens a session like the wake word, or ends
        # the open one. Above the guard for the same reason as the silence key.
        if mode == "companion_wake":
            from loquivox.handlers import companion  # lazy: avoid cycle
            companion.wake_key()
            return

        # Everything below this line is the session's business, not a global
        # hotkey's: a talk session drives itself from its own key map
        # (talk_listen_keys) and from the bubble's buttons, and it owns the
        # microphone for its whole life. Only the two above survive it, because
        # they are how it ends. Guarding here rather than naming the modes to
        # drop is what makes "a running session protects me" the default that a
        # mode added later inherits — pin used to sit above this line and it
        # was not harmless: unpinning fades the bubble out and destroys it, so
        # an F9 pressed in an editor left the conversation with no bubble and
        # brought the side panel back in its place.
        #
        # Grabbed or not: with the keyboard left free these keys are being
        # typed into another app, and even grabbed, the gaps between two waits
        # leak them through. An Esc landing here would reset_capture() under
        # the session's feet, a Space would pause a recording it does not know
        # is paused.
        if STATE.talk_active:
            return

        # Pin toggle (non-recording action)
        if mode == "pin":
            if not STATE.recording:
                ChatManager.toggle_pin()
            return

        # TTS toggle (non-recording action)
        if mode == "tts":
            if not STATE.recording:
                TTSService.toggle()
            return

        # Cancel the active recording / in-flight transcription (no insert).
        if mode == "cancel":
            ModeHandler.cancel_active()
            return

        # Pause / resume the current recording (only while one is active).
        if mode == "pause":
            if STATE.recording:
                cls._toggle_pause()
            return

        # Stop the active recording, then pick a refinement level for it.
        if mode == "refine":
            if STATE.recording:
                cls._stop_and_choose()
            return

        # Toggle mode: pressing same key again stops recording
        if STATE.recording and STATE.toggle_mode:
            if mode == STATE.current_mode:
                cls._stop_and_process()
            return

        if STATE.recording:
            return

        # Start recording for this mode
        if cls._is_recording_mode(mode):
            STATE.current_mode = mode
            OverlayManager.show(mode)
            # not on this thread: it must read (and hold) the keys meanwhile
            AudioService.start_recording(background_stream=True)

    @classmethod
    def _toggle_pause(cls) -> None:
        """Flip the paused state of the active recording and reflect it on the overlay."""
        STATE.paused = not STATE.paused
        OverlayManager.set_paused(STATE.paused)
        print("⏸️  Paused" if STATE.paused else "▶️  Resumed")

    @classmethod
    def _on_release(cls, mode: str) -> None:
        """Handle key release for a recognized mode."""
        # Session-action keys only act on press; their release is a no-op
        # (and must not stop a recording that is still in progress, e.g. paused).
        if not cls._is_recording_mode(mode):
            return

        if not STATE.recording:
            return

        # In toggle mode, release does nothing
        if STATE.toggle_mode:
            return

        # Hold mode: release key stops recording
        if mode == STATE.current_mode:
            cls._stop_and_process()

    @classmethod
    def _stop_and_process(cls) -> None:
        """
        Stop recording and hand transcription off-thread.

        Runs on the keyboard listener thread, so it must not block on the
        network or touch GTK directly: the overlay hide is already marshalled
        to the main loop, stop_recording() is not a GTK call, and
        transcription + processing run in a worker thread.
        """
        OverlayManager.set_transcribing()
        # Read before stopping: the overlay's Cancel button acts on another thread.
        mode, generation = STATE.current_mode, STATE.recording_generation
        audio_data = AudioService.stop_recording()

        # Route the live session (if any) or the buffered audio, like the
        # silence-stop path in ModeHandler.stop_recording_safe.
        session = STATE.stream_session
        STATE.stream_session = None

        if session is not None:
            ModeHandler.process_stream_async(mode, session, audio_data, generation=generation)
        elif audio_data is not None:
            ModeHandler.process_audio_async(mode, audio_data, generation=generation)
        else:
            OverlayManager.hide()

    # --- On-the-fly refinement chooser (bound to the 'refine' hotkey) --------

    @classmethod
    def _stop_and_choose(cls) -> None:
        """
        Stop the recording, then let the user pick a refinement level for THIS
        dictation (overriding the configured default) before processing.
        Runs the (blocking, grabbed) chooser in a background thread.
        """
        import threading

        mode, generation = STATE.current_mode, STATE.recording_generation
        audio_data = AudioService.stop_recording()
        session = STATE.stream_session
        STATE.stream_session = None
        if session is None and audio_data is None:
            OverlayManager.hide()
            return
        threading.Thread(
            target=cls._refine_choose_worker,
            args=(mode, session, audio_data, generation),
            daemon=True,
        ).start()

    @classmethod
    def _refine_choose_worker(cls, mode, session, audio_data, generation) -> None:
        """Show the chooser, then route processing with the chosen level."""
        default = int(CFG.POSTPROCESS_LEVEL or 0)
        level = cls.capture_refinement(default)
        if level is None:  # cancelled
            OverlayManager.hide(generation)
            print("✖️  Refinement choice cancelled — nothing inserted")
            return
        OverlayManager.set_transcribing()
        if session is not None:
            ModeHandler.process_stream_async(mode, session, audio_data, level_override=level,
                                            generation=generation)
        elif audio_data is not None:
            ModeHandler.process_audio_async(mode, audio_data, level_override=level,
                                            generation=generation)
        else:
            OverlayManager.hide(generation)

    @classmethod
    def capture_refinement(cls, default_level: int, timeout: float = 12.0) -> Optional[int]:
        """
        Grab the keyboard and let the user choose a refinement level (0..MAX),
        shown live on the overlay. Returns the chosen level, or None if Esc is
        pressed. Selection: digits 0-N, ←/→ to step, the 'refine' key again to
        cycle, Enter to confirm; auto-confirms on timeout.
        """
        level = max(0, min(POSTPROCESS_MAX_LEVEL, int(default_level)))
        mapping: Dict[int, Any] = {ecodes.KEY_ESC: "cancel"}
        mapping.update({code: "confirm" for code in _CONFIRM_CODES})
        for n in range(POSTPROCESS_MAX_LEVEL + 1):
            mapping[getattr(ecodes, f"KEY_{n}")] = ("set", n)
            keypad = getattr(ecodes, f"KEY_KP{n}", None)
            if keypad is not None:
                mapping[keypad] = ("set", n)
        mapping.update({ecodes.KEY_UP: ("step", -1), ecodes.KEY_LEFT: ("step", -1),
                        ecodes.KEY_DOWN: ("step", 1), ecodes.KEY_RIGHT: ("step", 1)})
        for code in cls.trigger_codes("refine"):  # re-pressing the hotkey cycles
            mapping.setdefault(code, "cycle")

        with GrabbedKeys() as keys:
            if not keys.alive:
                return level  # no input device → just use the default
            with keys.exclusive():
                OverlayManager.set_choosing(level)
                while True:
                    # Every poll restarts the timeout, so activity keeps the
                    # chooser alive; None means it ran out → auto-confirm.
                    action = keys.poll(mapping, timeout)
                    if action is None or action == "confirm":
                        return level
                    if action == "cancel":
                        return None
                    if action == "cycle":
                        level = (level + 1) % (POSTPROCESS_MAX_LEVEL + 1)
                    elif action[0] == "set":
                        level = action[1]
                    else:  # ("step", ±1)
                        level = max(0, min(POSTPROCESS_MAX_LEVEL, level + action[1]))
                    OverlayManager.set_choosing(level)

    # --- Talk mode key maps --------------------------------------------------

    @staticmethod
    def free_keyboard() -> bool:
        """
        Whether this talk session leaves the keyboard to the user.

        The one reader of the setting: the key map, the hint strip, the grab
        itself and the bubble's switch all ask here, so they cannot disagree.
        The switch writes through ``ModeHandler._remember_free_keyboard``,
        which reloads ``CFG`` — there is no second, runtime copy to arbitrate
        against.
        """
        import loquivox.config as config_module

        return bool(config_module.CFG.TALK_FREE_KEYBOARD)

    @classmethod
    def talk_actions(cls) -> Tuple[Tuple[str, Tuple[int, ...], str, str], ...]:
        """
        What this session can be told to do, once: ``(verdict, keycodes, key
        name, what it does)`` per action, in the order they are offered.

        The key map, the hint strip and the bubble's buttons are all *views* of
        this — the same trick ``_REVIEW_KEYS`` plays for the review panel, and
        for the same reason. Said three times, the list had already drifted:
        the strip offered "Space: end turn" under the server engines, which
        close turns themselves and ignore that key.

        Two actions are conditional, and the condition belongs here rather than
        in each view: Space is the cascade's alone, and S exists only where the
        screen is already part of the deal — a key that uploads the window must
        not exist for someone who turned the capture off.
        """
        actions = []
        if STATE.talk_engine == "cascade":
            actions.append(("send", (ecodes.KEY_SPACE,), "Space", _("end turn")))
        actions.append(("finish", tuple(_CONFIRM_CODES), "Enter",
                        _("write it") if STATE.current_mode == "talk" else _("end")))
        actions.append(("cancel", (ecodes.KEY_ESC,), "Esc", _("cancel")))
        if cls._talk_looks():
            actions.append(("screen", (ecodes.KEY_S,), "S", _("look again")))
        actions.append(("select", (ecodes.KEY_T,), "T", _("send selection")))
        return tuple(actions)

    @classmethod
    def talk_listen_keys(cls) -> Dict[int, str]:
        """
        Keycode → action while a talk turn is being recorded.

        Empty with the keyboard left free (``TALK_FREE_KEYBOARD``): every one of
        these keys is landing in whatever the user is typing into, so none of
        them may drive the session. The actions do not go away — they move to
        the mouse, see the bubble's talk bar — and the session's own hotkey
        still ends it, through the listener (``start_talk_session``), which is
        the only thing that matches a whole chord. Matching bare keycodes here
        would end the session on the "d" of a CTRL+SHIFT+D typed elsewhere.

        Polling an empty map is not a waste: it is what keeps reading the
        devices, so nothing piles up on our fds while the user types.
        """
        if cls.free_keyboard():
            return {}

        mapping: Dict[int, str] = {code: verdict
                                   for verdict, codes, _key, _what in cls.talk_actions()
                                   for code in codes}
        for code in cls.trigger_codes("talk"):
            mapping.setdefault(code, "send")
        return mapping

    @staticmethod
    def _talk_looks() -> bool:
        """Whether this session captures the screen — always in chat mode (F4),
        where the screen is the subject, and by opt-in for the briefing (F6)."""
        import loquivox.config as config_module
        return STATE.current_mode == "ai" or bool(config_module.CFG.TALK_SCREENSHOT)

    @classmethod
    def talk_hints(cls) -> Tuple[Tuple[List[str], str], ...]:
        """
        What the overlay shows while a talk turn is recording — the same list
        ``talk_listen_keys`` binds, so the strip cannot offer a key that does
        nothing.
        """
        import loquivox.config as config_module

        actions = cls.talk_actions()
        if cls.free_keyboard():
            # The one key the session still answers to; the rest belong to
            # whatever the user is typing into.
            finish = next(what for verdict, _c, _k, what in actions
                          if verdict == "finish")
            return (([config_module.CFG.HOTKEY_DEFS[STATE.current_mode][0]], finish),)
        return tuple(([key], what) for _verdict, _codes, key, what in actions)

    @classmethod
    def talk_review_keys(cls) -> Dict[int, str]:
        """The review verdicts, with V dropping back into the conversation."""
        return {**cls._REVIEW_KEYS, ecodes.KEY_V: "talk"}

    #: keycode → verdict in the review of a generated text. One table, so the
    #: bubble's review and its hint line can never drift apart.
    _REVIEW_KEYS: Dict[int, str] = {
        ecodes.KEY_ESC: "reject",
        ecodes.KEY_R: "redo",
        ecodes.KEY_V: "redict",
        ecodes.KEY_C: "copy",
        **{code: "accept" for code in _CONFIRM_CODES},
    }

    @classmethod
    def _review_action(cls, code: int) -> Optional[str]:
        """Map an evdev keycode to a review action (pure → testable without a device)."""
        return cls._REVIEW_KEYS.get(code)

    # Re-scan interval (seconds) to pick up keyboards that (re)appear, e.g.
    # after resume from suspend or USB hotplug.
    _RESCAN_INTERVAL_SEC: float = 3.0
    _stop: bool = False

    @classmethod
    def stop(cls) -> None:
        """Request the listener loop to exit (the daemon thread will end)."""
        cls._stop = True

    @classmethod
    def _sync_devices(
        cls,
        sel: "selectors.BaseSelector",
        registered: Dict[str, InputDevice],
    ) -> None:
        """
        Register any keyboards not already tracked.

        Compares by device path so existing handles are never reopened
        (avoids fd leaks). Vanished devices are pruned lazily on read
        failure in the main loop, since list_devices() may briefly omit a
        device that is still readable.
        """
        for path in evdev.list_devices():
            if path in registered:
                continue
            try:
                dev = InputDevice(path)
            except Exception:
                continue
            if not cls._is_keyboard(dev):
                try:
                    dev.close()
                except Exception:
                    pass
                continue
            try:
                sel.register(dev, selectors.EVENT_READ)
                registered[path] = dev
                logger.info("Registered keyboard: %s (%s)", dev.name, path)
            except Exception:
                try:
                    dev.close()
                except Exception:
                    pass

    @classmethod
    def _drop_device(
        cls,
        sel: "selectors.BaseSelector",
        registered: Dict[str, InputDevice],
        device: InputDevice,
    ) -> None:
        """Unregister, close and forget a disconnected device."""
        logger.warning("Device disconnected: %s", device.path)
        try:
            sel.unregister(device)
        except Exception:
            pass
        registered.pop(device.path, None)
        try:
            device.close()
        except Exception:
            pass
        # Its releases will never come. Unreadable or no keyboard left: forget
        # everything rather than keep a key held for ever.
        if not cls._purge_released():
            cls._held.clear()

    @classmethod
    def run(cls) -> None:
        """
        Start the evdev keyboard listener (blocking).

        Monitors all keyboard devices using a selector. Survives device
        disconnects (suspend/resume, hotplug): it never exits on its own,
        and re-scans every ``_RESCAN_INTERVAL_SEC`` to (re)register
        keyboards as they come back. Runs in a background daemon thread —
        started from app.py.
        """
        import time

        cls._stop = False
        sel = selectors.DefaultSelector()
        registered: Dict[str, InputDevice] = {}
        cls._listened = registered

        cls._sync_devices(sel, registered)
        if registered:
            print(f"⌨️  Listening on {len(registered)} keyboard device(s)")
        else:
            print(
                "⏳ No keyboard accessible yet — will keep scanning.\n"
                "   If this persists: sudo usermod -aG input $USER (then re-login)."
            )

        last_scan = time.monotonic()
        try:
            while not cls._stop:
                # A toggle-mode dictation holds the keyboard. Looked at often
                # while recording: a pending grab waits for the keys' release.
                if STATE.recording:
                    dictation_grab.follow(
                        lambda: [d for d in registered.values() if not cls._is_pointer(d)],
                        _grab_released)
                for key, _mask in sel.select(
                        timeout=0.02 if STATE.recording else cls._RESCAN_INTERVAL_SEC):
                    device = key.fileobj
                    try:
                        for event in device.read():
                            if event.type == ecodes.EV_KEY:
                                cls._handle_key_event(event)
                    except OSError:
                        # Device disconnected — drop it and keep going. It will
                        # be re-registered by the periodic re-scan when it
                        # reappears (new event number after resume).
                        cls._drop_device(sel, registered, device)

                now = time.monotonic()
                if now - last_scan >= cls._RESCAN_INTERVAL_SEC:
                    cls._sync_devices(sel, registered)
                    last_scan = now
        except Exception as e:
            logger.error("Keyboard listener error: %s", e)
        finally:
            dictation_grab.release()
            cls._listened = {}
            for dev in list(registered.values()):
                try:
                    dev.close()
                except Exception:
                    pass
            sel.close()


# Populate the keycode→mode map from the config loaded at import time.
KeyboardHandler.reload_hotkeys()


if __name__ == "__main__":
    # Self-check for the pure review-key mapping (no device / GTK needed).
    _ra = KeyboardHandler._review_action
    assert _ra(ecodes.KEY_ENTER) == "accept"
    assert _ra(ecodes.KEY_ESC) == "reject"
    assert _ra(ecodes.KEY_R) == "redo"
    assert _ra(ecodes.KEY_V) == "redict"
    assert _ra(ecodes.KEY_C) == "copy"
    assert _ra(ecodes.KEY_A) is None
    print("✓ _review_action mapping OK")
