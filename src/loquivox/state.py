"""
Mutable application state and settings persistence.
"""
from __future__ import annotations

import json
import os
import queue
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import sounddevice as sd

from loquivox.config import CFG

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk

# AyatanaAppIndicator3 is optional — may not be available on all systems.
try:
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
    HAS_APP_INDICATOR = True
except (ValueError, ImportError):
    AppIndicator = None
    HAS_APP_INDICATOR = False


# ---------------------------------------------------------------------------
# Settings persistence
# ---------------------------------------------------------------------------
_SETTINGS_LOCK = threading.Lock()


class SettingsManager:
    """Handles persistence of user settings."""

    @staticmethod
    def _read() -> Dict[str, Any]:
        """The file's content; {} if absent, raises if present but unreadable."""
        if not CFG.SETTINGS_FILE.exists():
            return {}
        with open(CFG.SETTINGS_FILE, "r") as f:
            return json.load(f)

    @staticmethod
    def load() -> Dict[str, Any]:
        """Load settings from JSON file."""
        try:
            return SettingsManager._read()
        except Exception as e:
            print(f"⚠️ Failed to load settings: {e}")
            return {}

    @staticmethod
    def _merge(changes: Dict[str, Any]) -> None:
        """Read-merge-write under one lock; an unreadable file is never rewritten."""
        path = CFG.SETTINGS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with _SETTINGS_LOCK:
            data = {**SettingsManager._read(), **changes}   # raises: keep the old file
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
            try:
                with os.fdopen(fd, "w") as f:
                    json.dump(data, f, indent=4)
                os.replace(tmp, path)
            except BaseException:
                os.unlink(tmp)
                raise

    @staticmethod
    def update(key: str, value: Any) -> None:
        """Merge one key into the settings file, leaving the others alone."""
        try:
            SettingsManager._merge({key: value})
        except Exception as e:
            print(f"⚠️ Failed to update settings: {e}")

    @staticmethod
    def save(state: "AppState") -> None:
        """Save current relevant state to JSON file."""
        try:
            SettingsManager._merge({
                "color_scheme": state.color_scheme,
                "overlay_style": state.overlay_style,
                "show_hints": state.show_hints,
                "show_refine_badge": state.show_refine_badge,
                "show_hotkey_bar": state.show_hotkey_bar,
                "tts_voice": state.tts_voice,
                "tts_model": state.tts_model,
                "ai_provider": state.ai_provider,
                "ai_chat_model": state.ai_chat_model,
                "ai_agent_provider": state.ai_agent_provider,
                "ai_agent_model": state.ai_agent_model,
                "ai_vision_model": state.ai_vision_model,
                "ai_vision_provider": state.ai_vision_provider,
                "ai_judge_provider": state.ai_judge_provider,
                "ai_judge_model": state.ai_judge_model,
                "tts_enabled": state.tts_enabled,
                "chat_pinned": state.chat_pinned,
                "chat_enabled": state.chat_enabled,
                "toggle_mode": state.toggle_mode,
            })
        except Exception as e:
            print(f"⚠️ Failed to save settings: {e}")


# ---------------------------------------------------------------------------
# Runtime state
# ---------------------------------------------------------------------------
@dataclass
class AppState:
    """
    Mutable application state.

    All runtime state is centralized here for clarity and debugging.
    Reset by creating a new instance: STATE = AppState()
    """
    # --- Recording State ---
    recording: bool = False
    current_mode: Optional[str] = None
    audio_buffer: List[np.ndarray] = field(default_factory=list)
    stream: Optional[sd.InputStream] = None
    viz_queue: queue.Queue = field(default_factory=queue.Queue)
    # Sample rate the current recording is captured at. Normally CFG.SAMPLE_RATE,
    # but a streaming backend captures at its own wire rate (e.g. 16/24 kHz).
    capture_rate: int = CFG.SAMPLE_RATE
    # Active live-transcription session (StreamingSession) while a streaming
    # backend is recording; None for the batch path.
    stream_session: Optional[Any] = None
    # How many buffered chunks the live session has already been fed — the
    # session opens after the microphone, so the audio callback replays the
    # backlog instead of dropping the first words of the turn.
    stream_fed: int = 0
    # Monotonic counter bumped on each new recording; used to discard a
    # transcription whose recording was superseded before it returned.
    recording_generation: int = 0
    stream_opening: Any = None  # a live session still connecting (services/audio.py)
    audio_at: float = 0.0      # monotonic time of the microphone's last block
    # True while a recording is paused: audio is neither buffered nor streamed,
    # but the input stream stays open so capture can resume instantly.
    paused: bool = False
    # Companion: "active" (listening for the wake word) or "silent"; and True
    # while its cloud session is open (no transcript reaches the chat then).
    presence_mode: str = "active"
    #: active listening (``services/addressee.py``): never written to disk
    active_listening: bool = False
    companion_session: bool = False
    #: meeting mode (``handlers/meeting.py``): "", "starting", "recording" or "paused"
    meeting: str = ""
    # Whatever talk mode wants the audio callback to feed while it listens:
    # a VoiceActivityDetector between turns, an EchoGate while a reply plays
    # (both in services/vad.py). None outside talk mode.
    vad: Optional[Any] = None
    # True for the whole duration of a talk session (many turns), so a second
    # press of the talk key can't start a competing conversation.
    talk_active: bool = False
    # The TalkSession that owns the microphone right now, None outside one.
    # A plugin's ``run`` gets its arguments and nothing else — this is how the
    # one plugin whose work IS the conversation (services/write.py) reaches
    # the turns it has to write from.
    talk_session: Optional[Any] = None
    # True once this talk session has said that the room drowns the microphone
    # (services/talk.py echo_note); saying it once a reply would be nagging.
    echo_advised: bool = False
    # Which engine actually holds the conversation ("cascade" / "realtime" /
    # "live"), set once it has opened — CFG.TALK_ENGINE is only what was asked
    # for, and a server engine that fails to open falls back. What the session
    # can be told to do depends on it (KeyboardHandler.talk_actions).
    talk_engine: str = "cascade"
    # Actions clicked in the talk bubble, waiting for the conversation loop to
    # pick them up. The mouse is never grabbed, so this is the one way in when
    # the keyboard is left free — a queue rather than a slot because it is
    # written from the GTK thread and read from the worker.
    talk_click: queue.SimpleQueue = field(default_factory=queue.SimpleQueue)

    # --- UI Windows ---
    overlay_window: Optional[Any] = None   # GtkOverlay instance
    chat_overlay_window: Optional[Any] = None  # ChatOverlay instance
    hotkey_bar_window: Optional[Any] = None    # HotkeyBar instance

    # --- Chat State ---
    chat_messages: List[Dict[str, str]] = field(default_factory=list)
    chat_pinned: bool = False
    chat_enabled: bool = True
    chat_hide_timer: Optional[int] = None
    # True while the chat overlay's text input has focus — suppresses auto-hide
    # so the overlay can't vanish mid-typing.
    chat_input_focused: bool = False
    #: the × on the bubble was clicked — nothing reopens it until the user
    #: asks (pin hotkey, or the next talk session)
    chat_hidden: bool = False
    # True while a typed-chat request is in flight — serializes submissions so
    # two concurrent workers can't deliver answers out of order.
    chat_busy: bool = False

    # --- History ---
    conversation_history: List[Dict[str, str]] = field(default_factory=list)

    # --- TTS ---
    tts_enabled: bool = False  # Disabled by default
    tts_voice: str = CFG.TTS_DEFAULT_VOICE
    tts_model: str = CFG.MODEL_TTS

    # --- Chat / vision provider (see api.get_ai_client) ---
    ai_provider: str = CFG.AI_PROVIDER
    ai_chat_model: str = CFG.MODEL_CHAT
    ai_agent_provider: str = CFG.AGENT_PROVIDER   # "" = the chat's
    ai_agent_model: str = CFG.MODEL_AGENT         # "" = the chat's
    ai_vision_model: str = CFG.MODEL_VISION
    ai_vision_provider: str = CFG.VISION_PROVIDER
    ai_judge_provider: str = ""   # the memory judge; "" = the chat's
    ai_judge_model: str = ""      # "" = the chat's

    # --- Hotkey Mode ---
    toggle_mode: bool = False  # False = hold-to-record, True = press-to-toggle

    # --- UI Theme ---
    color_scheme: str = CFG.DEFAULT_SCHEME
    # Recording overlay look: "pill" (default) or "classic". See CFG.OVERLAY_STYLES.
    overlay_style: str = CFG.DEFAULT_OVERLAY_STYLE
    # Widen the recording overlay with a column listing the hotkeys available
    # right now (pause / refine / cancel). Read when the overlay is created.
    show_hints: bool = True
    # Show which refinement level the current dictation will get, as a chip on
    # the recording overlay (PostProcessor.current_label).
    show_refine_badge: bool = True
    # Screen-edge tab at the top of the display that expands on hover into the
    # full hotkey cheat sheet (ui/hotkey_bar.py).
    show_hotkey_bar: bool = True

    # --- System Tray ---
    indicator: Optional[Any] = None  # AppIndicator.Indicator or None
    gtk_menu: Optional[Gtk.Menu] = None

    # --- UI Persistence ---
    last_chat_position: Optional[Tuple[int, int]] = None

    def __post_init__(self):
        """Load persistent settings after initialization."""
        saved = SettingsManager.load()
        if "color_scheme" in saved:
            self.color_scheme = saved["color_scheme"]
        if "overlay_style" in saved:
            self.overlay_style = saved["overlay_style"]
        if "show_hints" in saved:
            self.show_hints = saved["show_hints"]
        if "show_refine_badge" in saved:
            self.show_refine_badge = saved["show_refine_badge"]
        if "show_hotkey_bar" in saved:
            self.show_hotkey_bar = saved["show_hotkey_bar"]
        if "tts_voice" in saved:
            self.tts_voice = saved["tts_voice"]
        if "tts_model" in saved:
            self.tts_model = saved["tts_model"]
        for key in ("ai_provider", "ai_chat_model", "ai_vision_model",
                    "ai_vision_provider", "ai_agent_provider", "ai_agent_model",
                    "ai_judge_provider", "ai_judge_model"):
            if key in saved and (saved[key] or key.startswith(("ai_agent", "ai_judge"))):
                setattr(self, key, saved[key])
        if "tts_enabled" in saved:
            self.tts_enabled = saved["tts_enabled"]
        if "chat_pinned" in saved:
            self.chat_pinned = saved["chat_pinned"]
        if "chat_enabled" in saved:
            self.chat_enabled = saved["chat_enabled"]
        if "toggle_mode" in saved:
            self.toggle_mode = saved["toggle_mode"]


# Global state instance
STATE = AppState()
