"""
Application configuration.

Defaults are defined in the ``Config`` dataclass below. They can be
overridden at runtime by an optional user file:

    ~/.config/loquivox/config.toml

The TOML is loaded once at import time and layered on top of the defaults
(see ``_build_config``). A missing or malformed file falls back to defaults,
so the app always starts.
"""
from __future__ import annotations

import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Tuple

from evdev import ecodes

from loquivox.i18n import N_

CONFIG_FILE: Path = Path.home() / ".config" / "loquivox" / "config.toml"

# Refinement levels for post-processing — single source of truth for the
# settings slider and the tray submenu. 0 = off; higher = more rewriting. The
# per-level system prompts live in services.postprocess (_LEVEL_PROMPTS).
POSTPROCESS_LEVELS: tuple = (
    (0, N_("Off")),
    (1, N_("Correct")),
    (2, N_("Light")),
    (3, N_("Medium")),
    (4, N_("Strong")),
    (5, N_("Custom")),   # uses POSTPROCESS_CUSTOM_PROMPT
)
POSTPROCESS_MAX_LEVEL: int = 5

#: What the vision model is told to answer when a talk-mode screenshot holds
#: nothing worth passing on — interpolated into the prompt below, so the
#: sentinel the code matches on and the sentence the model reads are one string.
TALK_SCREEN_EMPTY: str = "(nothing relevant on screen)"
POSTPROCESS_CUSTOM_LEVEL: int = 5

# One-line description per hotkey action — single source of truth for the
# startup banner and the hover hotkey bar. Keys match HOTKEY_DEFS.
HOTKEY_DESCRIPTIONS: Dict[str, str] = {
    "dictation":  N_("Dictate at the cursor"),
    "ai":         N_("Talk about what's on screen"),
    "talk":       N_("Talk it through, then get the text"),
    "pin":        N_("Pin the chat overlay on top"),
    "tts":        N_("Read AI answers aloud"),
    "cancel":     N_("Cancel recording / transcription"),
    "pause":      N_("Pause / resume the recording"),
    "refine":     N_("Stop & pick this dictation's refinement"),
    "companion":  N_("Companion: toggle silence mode"),
    "companion_wake": N_("Companion: open / end a session"),
    "meeting":    N_("Meeting notes: start / end"),
}


@dataclass(frozen=True)
class Config:
    """
    Immutable application configuration.

    Defaults live here; user overrides come from config.toml (see module
    docstring). To change a setting permanently without editing source,
    edit config.toml.
    """
    # --- Global Design System (Curated Color Schemes) ---
    COLOR_SCHEMES: Dict[str, Dict[str, str]] = field(default_factory=lambda: {
        "Arctic Twilight": {
            "bg":        "#003049",
            "surface":   "#335c67",
            "accent":    "#669bbc",
            "text":      "#f1faee",
            "desc":      N_("Infinite polar blues echoing the cosmos and the soft light of evening snow.")
        },
        "Volcanic Dawn": {
            "bg":        "#003049",
            "surface":   "#669bbc",
            "accent":    "#780000",
            "text":      "#fdf0d5",
            "desc":      N_("Intense, blazing crimson radiates energy; a bold and dramatic command of attention.")
        },
        "Spring Blossom": {
            "bg":        "#a2d2ff",
            "surface":   "#cdb4db",
            "accent":    "#ffafcc",
            "text":      "#322659",
            "desc":      N_("Delicate pastel petals and whimsical sky blues, bringing a soft, elegant charm.")
        },
        "Deep Sea Myth": {
            "bg":        "#0B0C10",
            "surface":   "#1F2833",
            "accent":    "#66FCF1",
            "text":      "#C5C6C7",
            "desc":      N_("Mysterious abyssal depths where cyan phosphorescence meets resilient silent strength.")
        },
        "Boreal Silence": {
            "bg":        "#041C06",
            "surface":   "#064E3B",
            "accent":    "#10B981",
            "text":      "#ECFDF5",
            "desc":      N_("Lush, dark greens of ancient forests whispering beneath the mint-bright aurora.")
        },
        "Oceanic Zen": {
            "bg":        "#002b36",
            "surface":   "#073642",
            "accent":    "#2aa198",
            "text":      "#eee8d5",
            "desc":      N_("Mathematically balanced depths of solarized teal, a classic of modern interface harmony.")
        },
        "Amber Harvest": {
            "bg":        "#282828",
            "surface":   "#3c3836",
            "accent":    "#d65d0e",
            "text":      "#fbf1c7",
            "desc":      N_("Warm engineered earth tones of copper and cream, evoking a retro-industrial rustic elegance.")
        },
        "Neon Nightshade": {
            "bg":        "#282a36",
            "surface":   "#44475a",
            "accent":    "#bd93f9",
            "text":      "#f8f8f2",
            "desc":      N_("Vibrant high-contrast purple and deep ink-blue, capturing the electric glow of a bioluminescent forest.")
        },
        "Mediterranean Shore": {
            "bg":        "#264653",
            "surface":   "#2a9d8f",
            "accent":    "#f4a261",
            "text":      "#fdf1d3",
            "desc":      N_("Sun-drenched golden sands meet the smoky blue of midnight tides and crystalline waters.")
        },
    })
    DEFAULT_SCHEME: str = "Oceanic Zen"
    SETTINGS_FILE: Path = Path.home() / ".config" / "loquivox" / "settings.json"

    # --- Audio Settings ---
    SAMPLE_RATE: int = 44100
    # Input device (microphone) NAME as reported by PortAudio. Empty string ("")
    # = use the system default input. Stored by name (not index) so it survives
    # device reordering; an unknown/disconnected name falls back to the default.
    INPUT_DEVICE: str = ""
    # Music while the microphone is open: "off", "resume" (press play again on
    # the players a Bluetooth headset paused by switching to HFP) or "duck"
    # (lower their volume meanwhile, and resume too). See services/media.py.
    MEDIA: str = "resume"
    MEDIA_DUCK_VOLUME: float = 0.2
    MEDIA_GRACE_S: float = 1.5  # talk mode reopens the mic per turn

    # --- History Limits ---
    MAX_TOKENS: int = 32000
    CHAT_MESSAGE_LIMIT: int = 20
    CHAT_AUTO_HIDE_SEC: int = 3

    # --- AI Models ---
    # Provider for chat + vision: "groq" or "openai" (same API dialect, see
    # api.get_ai_client). Overridable per-user in Settings → Models.
    AI_PROVIDER: str = "groq"
    AI_PROVIDERS: Tuple[str, ...] = ("groq", "openai", "anthropic")
    MODEL_CHAT: str = "openai/gpt-oss-120b"
    # The tool agent's own slot (services/talk.py _with_tools). Empty = follow the chat
    # provider / model. A model id never crosses providers: see AIService.agent_target.
    AGENT_PROVIDER: str = ""
    MODEL_AGENT: str = ""
    MODEL_VISION: str = "qwen/qwen3.8-27b"
    # Vision has its own provider: its model id (qwen…) means nothing to the chat's
    # Anthropic. Not "" = the chat's, on purpose: groq is where the default model lives.
    VISION_PROVIDER: str = "groq"
    #: who answers the talk engines' ``research`` tool — a model that can search
    #: the web: OpenAI's Responses API + web_search, or a Groq compound model.
    RESEARCH_PROVIDER: str = "groq"
    RESEARCH_PROVIDERS: Tuple[str, ...] = ("openai", "groq")
    MODEL_RESEARCH: str = "openai/gpt-oss-120b"
    RESEARCH_DEFAULT_MODELS: Dict[str, str] = field(default_factory=lambda: {
        "openai": "gpt-5-mini", "groq": "openai/gpt-oss-120b"})
    MODEL_WHISPER: str = "whisper-large-v3"
    MODEL_TTS: str = "canopylabs/orpheus-v1-english"

    # --- Transcription backend selection ---
    # Which engine transcribes speech. See loquivox.transcription.
    #   "groq"           — Groq Cloud Whisper, batch (default, needs GROQ_API_KEY)
    #   "whispercpp"     — local whisper.cpp, offline, no key (needs [local] extra)
    #   "openai_realtime"/"deepgram" — streaming live (added in the streaming phase)
    #   "auto"           — Groq if a key is present, else whispercpp
    BACKEND: str = "groq"
    # Offline backend used automatically when the primary is unavailable
    # (no network / no key / API error). "" disables fallback.
    FALLBACK_BACKEND: str = "whispercpp"
    # Local whisper.cpp model name (auto-downloads): tiny, base, small, medium,
    # large-v3, large-v3-turbo, and .en variants.
    WHISPERCPP_MODEL: str = "base"
    # Streaming-backend models (used in the streaming phase).
    OPENAI_MODEL: str = "gpt-4o-transcribe"
    # How eagerly OpenAI Realtime's own semantic VAD closes a turn — "auto"
    # (= medium), "low", "medium" or "high". Only used in talk mode, where that
    # backend detects turns server-side instead of the local model.
    OPENAI_TURN_EAGERNESS: str = "auto"
    DEEPGRAM_MODEL: str = "nova-3"

    # Meeting notes are transcribed by whisper.cpp only, with a model of their
    # own ([meeting] model). Never downloaded on its own: Settings has a button.
    MEETING_MODEL: str = "base"
    MEETING_MODELS: Tuple[str, ...] = ("base", "small")
    # The GGUF model that drafts the notes on this machine, through llama-server
    # (Qwen3-14B at least: smaller ones missed a quarter). "" = transcript only.
    MEETING_NOTES_MODEL: str = ""

    # --- Post-processing (dictation text → LLM, opt-in) ---
    # Refinement intensity: 0 = off, 1 = correct … 4 = strong (POSTPROCESS_LEVELS).
    POSTPROCESS_LEVEL: int = 0
    # Translate instead of refine — a separate axis; uses POSTPROCESS_TARGET_LANG.
    POSTPROCESS_TRANSLATE: bool = False
    # Lay the result out as structured plain text (paragraphs + bullet lists) —
    # a separate axis that COMBINES with the refinement level / translate.
    POSTPROCESS_FORMAT: bool = False
    # Target language for translate (ISO-639-1 code or a language name).
    POSTPROCESS_TARGET_LANG: str = "en"
    # System prompt used by the "Custom" level (POSTPROCESS_CUSTOM_LEVEL).
    POSTPROCESS_CUSTOM_PROMPT: str = ""

    # --- Transcription ---
    # ISO-639-1 code (e.g. "en", "fr"). Empty string = Whisper autodetects.
    WHISPER_LANGUAGE: str = ""
    # Words the engine tends to drop or mangle — proper nouns, jargon, foreign
    # terms — as a comma-separated list. Each backend gets it in its own native
    # form: Whisper's `prompt` (groq) / `--prompt` (whispercpp), Deepgram's
    # `keyterm` (nova-3 only). Write it in the dictation language.
    VOCABULARY: str = ""
    # Skip transcription (and the API call) for clips shorter than this, in
    # seconds — filters accidental key-clicks. 0 disables the check.
    MIN_AUDIO_SEC: float = 0.5
    # Audio is resampled to this rate before upload (Whisper runs at 16 kHz, so
    # smaller uploads = lower latency, no quality loss). 0 disables resampling.
    UPLOAD_SAMPLE_RATE: int = 16000

    # Phrases Whisper commonly hallucinates on silence — dropped before
    # insertion. Overridable via [transcription] hallucinations = [...].
    HALLUCINATIONS: frozenset = frozenset({
        # English
        "thank you", "you're welcome", "thanks", "subtitle", "you", "bye",
        # German (Whisper artifacts)
        "untertitel",
        # French
        "merci", "merci beaucoup", "sous-titres", "sous-titrage",
        "abonnez-vous", "merci d'avoir regardé", "au revoir",
    })

    # --- Clipboard timing (seconds) ---
    CLIPBOARD_PASTE_DELAY: float = 0.05
    CLIPBOARD_RESTORE_DELAY: float = 0.03
    # Cache window for focused-window / terminal detection (seconds).
    TERMINAL_CACHE_TTL: float = 0.2

    # --- TTS engines: model → (provider, voices) ---
    # Groq's Orpheus is English-only (and gated behind a terms acceptance on
    # console.groq.com); OpenAI's is multilingual — the one to pick to be
    # answered in French. Each engine uses its own provider's key.
    TTS_ENGINES: Dict[str, Tuple[str, Tuple[str, ...]]] = field(default_factory=lambda: {
        "canopylabs/orpheus-v1-english": (
            "groq", ("diana", "hannah", "autumn", "austin", "daniel", "troy")),
        "gpt-4o-mini-tts": (
            "openai", ("alloy", "ash", "ballad", "cedar", "coral", "echo", "fable",
                       "marin", "nova", "onyx", "sage", "shimmer", "verse")),
        # Local, offline, no key: the "voices" are Piper voice ids, fetched
        # once into ~/.cache/loquivox/piper. A filesystem path works too.
        "piper": ("piper", ("fr_FR-siwis-medium", "fr_FR-upmc-medium",
                            "fr_FR-gilles-low", "en_US-lessac-medium",
                            "en_GB-alba-medium")),
    })
    TTS_DEFAULT_VOICE: str = "diana"
    TTS_MAX_CHARS: int = 4000

    # --- Recording Overlay Geometry ---
    OVERLAY_WIDTH: int = 220
    OVERLAY_HEIGHT: int = 60
    # Overlay visual style (user-selectable in Settings → Appearance & comfort):
    #   "pill"    — capsule with a pulsing dot + horizontal waveform (default)
    #   "classic" — icon + centered text + mirrored EQ bars (the original look)
    OVERLAY_STYLES: Tuple[str, ...] = ("pill", "classic")
    DEFAULT_OVERLAY_STYLE: str = "pill"

    # --- Temp File Paths ---
    TEMP_SCREEN_PATH: str = f"/tmp/temp_screen_{os.getuid()}.png"
    TEMP_TTS_PATH: str = f"/tmp/loquivox_tts_{os.getuid()}.wav"

    # --- System Prompt ---
    SYSTEM_PROMPT: str = (
        "Act as a compassionate assistant. Base your reasoning on the principles of "
        "Nonviolent Communication and A Course in Miracles. Apply these frameworks as "
        "your underlying logic without explicitly naming them or forcing them. Let your "
        "output be grounded, clear, and highly concise. Return ONLY the direct response."
    )

    # --- Talk mode (spoken conversation → one generated text) ---
    # Turn detection: how a spoken turn ends. With VAD on, a pause ends it
    # (like the Realtime API's server_vad); Space/the talk key always ends it
    # immediately. Levels are RMS on the captured audio — see services/vad.py,
    # which calibrates against the room noise on top of this floor.
    TALK_VAD: bool = True
    TALK_VAD_THRESHOLD: float = 0.02
    TALK_VAD_SILENCE_MS: int = 900
    TALK_VAD_MIN_SPEECH_MS: int = 300
    # Semantic turn detection (services/turn_detector.py): a pause no longer
    # ends the turn by itself — Smart Turn v3 reads the prosody of the last 8
    # seconds and decides whether the sentence has landed. The energy VAD
    # becomes the trigger, which is why its silence window drops to
    # TALK_SEMANTIC_TRIGGER_MS while the model is in play: a finished sentence
    # is cut in ~250 ms instead of 900, and a hesitation isn't cut at all.
    # Needs onnxruntime (pip install -e '.[turn]'); falls back to the plain
    # silence VAD when it is missing.
    TALK_SEMANTIC_TURNS: bool = True
    # P(turn complete) at or above this ends the turn. Raise it to let yourself
    # trail off further before the assistant answers.
    TALK_TURN_THRESHOLD: float = 0.5
    # Pause that triggers a semantic check (milliseconds).
    TALK_SEMANTIC_TRIGGER_MS: int = 250
    # Silence after which the turn ends whatever the model says (milliseconds).
    TALK_TURN_MAX_SILENCE_MS: int = 4000
    # The model: empty = the newest CPU build of pipecat-ai/smart-turn-v3,
    # downloaded once (~8 MB) to ~/.cache/loquivox and reused from there. A
    # local path uses that file and never downloads; an http(s) URL pins the
    # build to fetch.
    TALK_TURN_MODEL: str = ""
    # Barge-in: speaking over a reply cuts it off, the way one does with a
    # person. The detector is armed on the first sample that actually reaches
    # the speakers, so its calibration window measures the ECHO of the reply —
    # the activation level lands above whatever the speakers leak back into
    # the microphone, and on a headset (no leak) it stays at the plain
    # threshold. Without echo cancellation and with the volume up, the reply
    # can still cut itself off: use a headset, or PipeWire's
    # libpipewire-module-echo-cancel in monitor mode.
    TALK_BARGE_IN: bool = True
    # Speech needed before a reply is cut off (milliseconds). Long enough that
    # a cough or a key click is not an interruption.
    TALK_BARGE_IN_MS: int = 400
    # How much of what the microphone heard is kept as the start of the next
    # turn (seconds) — the words spoken over the reply must not be lost.
    TALK_BARGE_IN_KEEP: float = 1.5
    # How many times louder than the reply's own echo a block must be to count
    # as someone speaking over it (services/vad.py EchoGate, used by both
    # engines). The physical knob of this feature — how much the speakers leak
    # back into the microphone is a property of the room and of the volume, and
    # no default can know it. Too low and the reply cuts itself off; too high
    # and nothing can interrupt it. Each reply prints the two numbers to set it
    # from: the echo peak and the loudest block heard.
    TALK_BARGE_IN_MARGIN: float = 2.0
    # The echo guard, i.e. what stands between the microphone and the model
    # while a reply plays:
    #   "off"      — nothing. The microphone goes through as it is, never held
    #                back nor replaced by zeros. Cutting in still works: the
    #                Realtime server hears it itself, the cascade and Live
    #                watch the plain TALK_VAD_THRESHOLD and empty the speakers.
    #   "headset"  — the gate, without its calibration (the old TALK_HEADSET).
    #   "speakers" — the gate, calibrated on the reply's own echo (the default).
    # Old config.toml keys still read: `headset = true` is "headset", and
    # `barge_in = false` (half duplex) still holds the microphone for a whole
    # reply, unless echo_guard is "off".
    TALK_ECHO_GUARD: str = "speakers"
    TALK_ECHO_GUARDS: Tuple[str, ...] = ("off", "headset", "speakers")
    # How the conversation is held:
    #   "cascade"  — STT → LLM → TTS, every slot swappable (local or cloud)
    #   "realtime" — one OpenAI Realtime session, speech in and speech out:
    #                the server owns turn-taking and interruptions and the
    #                reply keeps the prosody of speech, but the conversation
    #                is held by the Realtime model, not by [models] chat.
    #   "live"     — one OpenAI Live session (gpt-live-1.1): the voice model
    #                holds the conversation but *delegates* the thinking, so
    #                the choice of LLM comes back. See TALK_LIVE_DELEGATION.
    # The writing pass is a text completion either way.
    TALK_ENGINE: str = "cascade"
    TALK_ENGINES: Tuple[str, ...] = ("cascade", "realtime", "live")
    TALK_REALTIME_MODEL: str = "gpt-realtime-2.1"
    TALK_REALTIME_VOICE: str = "marin"
    # The voices gpt-realtime speaks with. Same names as the TTS ones and the
    # same timbre, but a different model produces them — which is why the
    # settings dialog previews them through the TTS engine.
    TALK_REALTIME_VOICES: Tuple[str, ...] = (
        "marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage",
        "shimmer", "verse")
    # Transcription model for the user's side — what lands in the brief.
    TALK_REALTIME_TRANSCRIBE: str = "gpt-4o-mini-transcribe"
    #: Which company's Live server holds a ``live`` conversation. Not a fourth
    #: engine: the same loop, a different class (``services/gemini_live.py``).
    TALK_LIVE_PROVIDER: str = "openai"
    TALK_LIVE_PROVIDERS: Tuple[str, ...] = ("openai", "google")
    #: Google's side (needs ``.[gemini]`` and GEMINI_API_KEY). The extended
    #: thinking model refuses to open without a ``thinking_level``, hence
    #: TALK_GEMINI_THINKING.
    TALK_GEMINI_MODEL: str = "gemini-3.8-live"
    TALK_GEMINI_THINKING: str = "low"
    #: Google only: S / "regarde ça" send this many JPEG frames of the active
    #: window, one per second, instead of a description. Never a standing stream
    #: (on 3.8 every frame enters the context). 0 = fall back to the description.
    TALK_GEMINI_LOOK_SEC: int = 3
    #: tokens per frame: "low" 70, "medium", "high" 280 (dense text). Fixed at open.
    TALK_GEMINI_RESOLUTION: str = "low"
    TALK_GEMINI_VOICE: str = "Kore"
    #: Who thinks under Google, which has no delegation: ``consult`` = one async
    #: function that runs our own agent loop (``TalkSession.consult``, MCP
    #: deferred tools included); ``native`` = every plugin declared as a Gemini
    #: function (list fixed at open). Default provisional, owner's call.
    TALK_GEMINI_DELEGATION: str = "consult"
    #: The 30 prebuilt voices (the TTS ones). The language is chosen by the model.
    TALK_GEMINI_VOICES: Tuple[str, ...] = (
        "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
        "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
        "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
        "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
        "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat")
    TALK_LIVE_MODEL: str = "gpt-live-1.1"
    TALK_LIVE_VOICE: str = "marin"
    #: The voices Live speaks with — the Realtime ten, twelve of its own, and
    #: the nine of 16/10/2026: nuri, juni, flitz (German), brise, sillage
    #: (French), nira (Hindi), harema, shida (Japanese), noeul (Korean). Apart
    #: from those and bossa/tempo they are English; the model itself is
    #: multilingual (it speaks the language its instructions are written in),
    #: but the accent of a voice is not a setting.
    TALK_LIVE_VOICES: Tuple[str, ...] = (
        "marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage",
        "shimmer", "verse", "beacon", "bossa", "cinder", "delta", "gleam",
        "meridian", "quartz", "ripple", "stone", "tempo", "vesper", "willow",
        "brise", "sillage", "nuri", "juni", "flitz", "nira", "harema",
        "shida", "noeul")
    #: Who does the thinking the Live voice model delegates. The choice is made when the
    #: session opens and cannot change while it runs.
    #:   "client"    — our own backend: STATE.ai_chat_model through
    #:                 api.get_ai_client(), with every enabled plugin's tool on
    #:                 the table. The reason this engine exists: the LLM is ours
    #:                 again. What is lost is that the voice model no longer
    #:                 names the tool itself — it asks for help, our model
    #:                 decides what that means.
    #:   "responses" — OpenAI's managed backend (TALK_LIVE_BACKEND_MODEL). It
    #:                 issues real tool calls, but the model is OpenAI's, which
    #:                 is what the Realtime engine already gives us.
    #:   "auto"      — "responses" when [models] provider is openai, else
    #:                 "client". Forcing either is what makes an honest
    #:                 comparison possible: the same model, the two modes.
    TALK_LIVE_DELEGATION: str = "auto"
    TALK_LIVE_DELEGATIONS: Tuple[str, ...] = ("auto", "client", "responses")
    #: The managed backend, for "responses" delegation only.
    TALK_LIVE_BACKEND_MODEL: str = "gpt-5.6-luna"
    #: Who searches the web for the "responses" backend — it is the one place
    #: the choice exists, since OpenAI's own search is their tool, run on their
    #: side, and client delegation has no table to put it on.
    #:   "plugin" — ours (whatever plugin provides it, under our own settings)
    #:   "native" — OpenAI's `{"type": "web_search"}`, and the plugin that
    #:              declares `provides="web_search"` steps aside for it
    #: Exclusive on purpose: offering the backend both does not add a
    #: capability, it adds a coin toss between two searches that answer to
    #: different settings, and makes the two impossible to compare. Only that
    #: one capability is affected — every other plugin stays on the table
    #: either way, today's and tomorrow's.
    TALK_LIVE_WEB_SEARCH: str = "plugin"
    TALK_LIVE_WEB_SEARCHES: Tuple[str, ...] = ("plugin", "native")
    #: How long a gap in one speaker's transcript deltas closes their turn
    #: (seconds). The Live API sends deltas with no turn-completed event at all
    #: — "transcript deltas have no item ID or authoritative turn-completed
    #: event" — so this threshold is the turn boundary, and OpenAI is explicit
    #: that it is the application's to tune. The assistant's turn also waits
    #: for its audio to be over (``LiveTalk.tick``).
    TALK_LIVE_TURN_GAP: float = 1.2
    # A turn stops after this long no matter what (seconds).
    TALK_TURN_TIMEOUT: float = 60.0
    # Silence with nothing said at all for this long ends the conversation and
    # goes to the text generation (seconds).
    TALK_IDLE_TIMEOUT: float = 15.0
    # Hard stop on the conversation length (user turns).
    TALK_MAX_TURNS: int = 30
    #: Companion: start listening (locally) when the app launches.
    COMPANION_ENABLED: bool = True
    #: openwakeword built-in model that wakes the companion.
    COMPANION_WAKE_WORD: str = "hey_jarvis"
    #: Presence mode a single click on the bubble switches to ("active" is the
    #: other one; a second click goes back).
    COMPANION_CLICK_MODE: str = "silent"
    #: silence while the screen is locked (back to the previous mode on unlock)
    COMPANION_SILENCE_ON_LOCK: bool = True
    #: minutes without input before the same silence; 0 = off. The fallback for a
    #: shell whose lock screen tells nobody. Read at startup (the watcher is spawned once).
    COMPANION_SILENCE_IDLE_MIN: int = 10
    #: Said to the companion, these (short, whole-utterance) close the cloud
    #: session with no reply. Accents and punctuation are ignored.
    COMPANION_STOP_PHRASES: Tuple[str, ...] = (
        "tais-toi", "tais toi", "je ne te parlais pas", "je te parlais pas",
        "je ne te parle pas", "c'est pas a toi que je parle",
        "ce n'est pas a toi que je parle", "pas a toi que je parle",
        "shut up", "i wasn't talking to you", "not talking to you",
    )
    #: Seconds of silence, both ways, that end a companion conversation.
    COMPANION_IDLE_TIMEOUT: float = 12.0
    #: Seconds without a word heard before a source's message may wake the
    #: companion by itself (standby, active mode only).
    COMPANION_SOURCE_SILENCE_SEC: float = 2.0
    #: A session opened less than this many minutes after the previous one
    #: resumes its last turns. 0 = never.
    COMPANION_RESUME_MIN: float = 10.0
    #: Active listening's local judge, a GGUF file run by llama-server; "" = wording rules.
    COMPANION_LISTEN_MODEL: str = ""
    #: The names it answers to inside a sentence (``name_anywhere``); never empty.
    COMPANION_NAMES: Tuple[str, ...] = ("Loquivox",)
    #: Every utterance the VAD keeps is transcribed locally and wakes the companion if one
    #: of its names is in it, wherever. On by default: it means permanent local transcription.
    COMPANION_NAME_ANYWHERE: bool = True
    #: Experimental: guess, with a local judge, that a sentence without its name is for it.
    COMPANION_ACTIVE_LISTENING: bool = False
    #: seconds after a session closes during which the next utterance is judged locally
    #: (whisper.cpp) and, if it is for the companion, reopens one. 0 = off.
    COMPANION_FOLLOW_UP_SEC: float = 10.0
    COMPANION_FOLLOW_UP_JUDGE: bool = False   # consent: the locally transcribed phrase goes to the judge model
    #: When a session opens on more than this many held messages (after a
    #: silence), it says how many there are and the three most important.
    COMPANION_DIGEST_MAX: int = 5
    #: With ``media = "duck"``: lower the music while the companion speaks /
    #: while the user speaks, and bring it back COMPANION_DUCK_HOLD_SEC after.
    COMPANION_DUCK_ON_ASSISTANT: bool = True
    COMPANION_DUCK_ON_USER: bool = False
    COMPANION_DUCK_HOLD_SEC: float = 1.0
    #: The companion's own Live settings. Empty = like the conversation
    #: (``TALK_LIVE_*`` / ``TALK_INSTRUCTIONS``); a value here wins for the
    #: companion only. Read by ``handlers/companion.py`` when a session opens.
    COMPANION_LIVE_VOICE: str = ""
    COMPANION_LIVE_PROVIDER: str = ""      # "" = like [talk] live_provider
    COMPANION_GEMINI_MODEL: str = ""
    COMPANION_GEMINI_VOICE: str = ""
    COMPANION_LIVE_DELEGATION: str = ""
    COMPANION_LIVE_BACKEND_MODEL: str = ""
    COMPANION_LIVE_WEB_SEARCH: str = ""
    COMPANION_INSTRUCTIONS: str = ""
    #: Look of the bubble: "goutte" (the drop), "plasma", "radar", "reacteur", "signal", "orbe" or "regard".
    COMPANION_BUBBLE_STYLE: str = "goutte"
    #: The desktop plugin's cursor leaves from the bubble, waits beside it and returns to
    #: it, and the bubble (which does not move) looks its way, each style in its own manner.
    COMPANION_CURSOR_FROM_BUBBLE: bool = True
    #: Look of that cursor: "goutte" (the drop), "comete", "orbite", "cerfvolant",
    #: "plume" or "fleche" (the classic arrow), any other name = the drop; and its length in px (20-72).
    COMPANION_CURSOR_STYLE: str = "goutte"
    COMPANION_CURSOR_SIZE: int = 36
    #: Leave the keyboard to the user during a conversation: no exclusive grab,
    #: so typing and shortcuts keep working in other apps. Every key then also
    #: lands in whatever is being typed into, so the session answers to its own
    #: hotkeys only — pressed again, they end it. The F6 review keeps its grab.
    TALK_FREE_KEYBOARD: bool = False
    # How much the assistant digs before writing:
    #   "minimal" — only asks when something is genuinely unclear
    #   "normal"  — asks about what would change the text (default)
    #   "deep"    — pushes the reasoning: assumptions, objections, examples
    TALK_DEPTH: str = "normal"
    # Who may end the briefing. The Enter key always can and is not a toggle —
    # these two are, independently, so you can keep as much control as you want:
    #   finish_on_phrase — saying you're done ends it ("vas-y", "j'ai fini")
    #   finish_by_model  — the assistant ends it once it judges it has enough
    # Both off = the key is the only way out.
    TALK_FINISH_ON_PHRASE: bool = True
    TALK_FINISH_BY_MODEL: bool = False
    # Spoken phrases that end the briefing on their own (matched on a SHORT
    # utterance only, accent- and punctuation-insensitive), before the model is
    # even called. Ignored when finish_on_phrase is off.
    TALK_FINISH_PHRASES: Tuple[str, ...] = (
        # French
        "j'ai fini", "j'ai termine", "c'est bon", "c'est tout", "vas-y",
        "ecris-le", "ecris le texte", "redige", "on y va", "termine",
        # English
        "i'm done", "im done", "that's it", "that's all", "go ahead",
        "write it", "write the text", "done",
    )
    # How long the generated text waits for a verdict before being left on the
    # clipboard (seconds) — it is never typed without an explicit accept.
    TALK_REVIEW_TIMEOUT: float = 120.0
    # --- Talk mode: the screen as context ---
    # The focused window, captured when the session starts, described once by
    # the vision model and handed to the conversation — most of what you are
    # about to talk about is usually already in front of you. S during a
    # conversation looks again, for when it has changed. The capture runs in
    # parallel with your first turn, so it costs no startup delay.
    # OFF by default: it sends that window to the cloud, which is not a trade
    # to make on someone's behalf. Settings → Legacy turns it on (F6).
    TALK_SCREENSHOT: bool = False
    # What to capture. Cropping is the ONE thing that makes the text legible:
    # the provider gives an image a fixed token budget whatever its size, so a
    # whole 4K desktop squeezed into it comes back as confident nonsense while
    # one window of it reads correctly (measured, same budget, same model).
    #   "window" = the focused window alone — niri and gnome-screenshot can
    #              frame it; anywhere else this falls back to the screen.
    #   "cursor" = a box around the pointer, locatable only under X11 and
    #              Hyprland — anywhere else it falls back to the screen too.
    #   "screen" = the whole thing, legible only on a small display.
    TALK_SCREENSHOT_REGION: str = "window"
    # Width of that box, in pixels (its height follows the screen's aspect).
    TALK_SCREENSHOT_CURSOR_PX: int = 1200
    # Put back what was on the clipboard after a "window" capture. Only niri
    # needs this — its screenshot action always copies the image and has no
    # flag to skip it — and only for text, which is all the clipboard backends
    # speak. Off by default: the session ends by leaving the generated text on
    # the clipboard anyway, so the loss is whatever was there a minute ago.
    TALK_SCREENSHOT_RESTORE_CLIPBOARD: bool = False
    # The capture is downscaled to this many pixels on its long edge before
    # upload. Raising it does NOT sharpen what the model sees: the provider
    # normalises the image to a fixed token budget (measured on Groq: 898
    # prompt tokens for the same capture at 640, 1280 and 2048), so anything
    # above this only costs upload time. Crop with ``screenshot_region =
    # "cursor"`` when the text matters — that is what changes the pixels-per-
    # character the model gets. 0 disables the downscale.
    TALK_SCREENSHOT_MAX_PX: int = 1280
    # What the vision model is asked to report about that capture.
    TALK_SCREEN_PROMPT: str = (
        "The user is about to dictate a text to you by voice, and this is their "
        "screen right now: the context they will be talking about, and will "
        "probably not spell out. Describe it factually in at most 120 words — "
        "which application, what document or page, and the content that matters. "
        "Quote error messages, subject lines, names and figures verbatim rather "
        "than summarising them. Ignore Loquivox's own small recording overlay and "
        "chat panel if they are visible. If nothing on screen could plausibly be "
        f"useful, answer exactly: {TALK_SCREEN_EMPTY}"
    )

    # Speak the assistant's conversational replies even when TTS is toggled off
    # — talk mode is a voice conversation, the read-back is the point.
    #: Deliver the finished text without asking. Off by default, and the one
    #: setting that gives up talk mode's "nothing is typed without an explicit
    #: Enter": with it on, the text is pasted wherever the cursor was the
    #: moment the conversation ended.
    TALK_AUTO_PASTE: bool = False
    TALK_SPEAK_REPLIES: bool = True
    #: the tool agent loop (``TalkSession._with_tools``): at most this many
    #: model rounds, and this many seconds, for one request
    AGENT_MAX_TURNS: int = 8
    AGENT_MAX_SEC: float = 90.0
    #: let the conversation call ``research`` (services/research.py)
    TALK_RESEARCH: bool = True
    #: let a chat (F4) call ``write_text`` (services/write.py): the text is
    #: produced from the conversation and pasted at the cursor without the
    #: conversation ending. Off, F4 writes nothing and F6 is the way to a text.
    TALK_WRITE_TOOL: bool = True
    #: signature closing a mail written by ``write_text`` (services/write.py).
    #: Empty: the mail ends on the closing formula and invents no name.
    TALK_MAIL_SIGNATURE: str = ""
    #: let a chat (F4, companion) call ``look_at_screen`` (services/look.py):
    #: "regarde ça" re-captures the active window. Only on request.
    TALK_LOOK_TOOL: bool = True
    #: let Herdwise's notifications reach a conversation in progress
    #: (services/board.py). Off by default: it polls a local service most
    #: installations do not run.
    TALK_BOARD: bool = False
    #: how old a board notification may be and still be said when a session
    #: opens; older ones are marked seen without a word.
    TALK_BOARD_CATCHUP_SEC: float = 300.0
    #: say only the entries the bridge pushed to the phone (`pushed: true`);
    #: off = everything the bell keeps. A log without the field says all.
    TALK_BOARD_PUSHED_ONLY: bool = True

    #: let a chat (F4, companion) read, click and type in other applications
    #: (services/desktop.py). niri only, needs the pinned Cua Driver.
    DESKTOP: bool = False
    #: the app_ids it may read and act in; empty = none. Terminals, browsers,
    #: password managers and authentication prompts are refused whatever is here.
    DESKTOP_APPS: Tuple[str, ...] = ()
    #: "except" = every application but DESKTOP_EXCLUDED; "only" = DESKTOP_APPS only.
    #: Two lists on purpose: neither is ever read as the other.
    DESKTOP_MODE: str = "except"
    DESKTOP_EXCLUDED: Tuple[str, ...] = ()
    #: editors with a built-in terminal are excluded unless named here ("except" mode)
    DESKTOP_EDITORS_ALLOWED: Tuple[str, ...] = ()
    #: when a question is asked before it acts (services/consent.py): "auto" =
    #: the model judges, "always" = before every action, "never"
    DESKTOP_CONFIRM: str = "auto"
    #: files made, renamed, moved, copied, opened and trashed directly, without
    #: driving the file manager (services/files.py); only while DESKTOP is on
    DESKTOP_FILES: bool = True
    #: show the companion's pointer (and the action's text) where it is about to act
    DESKTOP_CURSOR: bool = True
    #: a picture of the window when its text is not enough (``services/desktop_eyes``)
    DESKTOP_IMAGES: bool = False

    #: let a chat (F4, companion) read the pages open in the user's Chrome
    #: (services/chrome.py, through chrome-devtools-mcp)
    CHROME: bool = False
    #: "read" = tabs and page text only; "act" = also open, click, type
    CHROME_ACCESS: str = "read"
    #: which sites exist for it: "blocked" = all but CHROME_BLOCKED,
    #: "allowed" = CHROME_ALLOWED only. The others cannot be read or listed.
    CHROME_SITES: str = "blocked"
    CHROME_BLOCKED: Tuple[str, ...] = ()
    CHROME_ALLOWED: Tuple[str, ...] = ()
    #: when a question is asked before it acts (services/consent.py)
    CHROME_CONFIRM: str = "auto"
    #: another Chrome profile than the everyday one (a test profile); "" = default
    CHROME_USER_DATA_DIR: str = ""

    #: MCP servers whose tools join the conversation (services/mcp_tools.py),
    #: ``[mcp.servers.<name>]`` in config.toml: name → its table
    #: (command/args/env or url, enabled). Empty: Loquivox is no MCP client.
    MCP_SERVERS: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: ``[[rules]]`` of config.toml (services/rules.py): an event → MCP actions.
    #: Kept as the raw tables; ``rules.normalize`` reads them.
    RULES: List[Dict[str, Any]] = field(default_factory=list)

    # Conversation phase: the model is a partner working out WHAT to write.
    TALK_SYSTEM_PROMPT: str = (
        "You are on a live voice call with the user, working out a text they need "
        "to produce (an email, a message, a note, a snippet — anything). In this "
        "phase you do NOT write that text: you understand it.\n\n"
        "What reaches you is a speech transcript, so it is spoken language, not "
        "writing: it wanders, it backtracks, and the recognizer mishears words — a "
        "name, a technical term, a number. Never quietly guess at a word that looks "
        "wrong or a sentence that does not parse: quote the bit back and ask what "
        "was meant. When the user corrects something, the correction replaces what "
        "was said before it.\n\n"
        "Reply in at most two short spoken sentences — no markdown, no lists, no "
        "headings — because your answer is read aloud. Ask about one thing at a "
        "time, and only about what would actually change the text: audience, "
        "intent, tone, key facts, length. Never produce the final text until you "
        "are explicitly asked for it. Always answer in the language the user "
        "speaks."
    )
    # F4: an open conversation, nothing written at the end. Same call, same
    # bubble, same voice — a different reason to talk.
    TALK_CHAT_PROMPT: str = (
        "You are on a live voice call with the user. They called you about what "
        "is in front of them — the screen described in your context and, when "
        "there is one, the text they had selected — to discuss it, understand "
        "it, check it or get an opinion. The conversation is the point, and it "
        "does not end with a text: it ends when they end it. Use your tools "
        "when one of them does what is being asked of you, and keep "
        "talking.\n\n"
        "What reaches you is a speech transcript, so it is spoken language, not "
        "writing: it wanders, it backtracks, and the recognizer mishears words. "
        "When a word looks wrong, say what you understood rather than guessing "
        "silently.\n\n"
        "Reply in a few short spoken sentences — no markdown, no lists, no "
        "headings — because your answer is read aloud. Answer what was asked "
        "first; ask something only when you genuinely cannot answer without it. "
        "Always answer in the language the user speaks."
    )
    # Generation phase: same conversation, new instructions — write the thing.
    #: Standing instructions for the conversation: persona, language, tone. Added
    #: to the built-in prompt rather than replacing it, so the briefing protocol
    #: (ask, don't write; the end-of-briefing marker) survives whatever is put
    #: here. Both engines read it — the cascade through ``system_prompt()``, the
    #: Realtime session through the instructions it opens with.
    TALK_INSTRUCTIONS: str = ""
    #: The backend prompt for the Live engine's client delegation — the one the
    #: *thinking* model reads, not the voice model. Shaped the way OpenAI's
    #: guide shapes it: what a voice transcript is, the task, what to return.
    #: The voice model paraphrases what comes back, so this asks for facts in
    #: one or two sentences rather than for something already phrased to speak.
    TALK_LIVE_BACKEND_PROMPT: str = (
        "You are the backend of a live voice assistant. The voice model in "
        "front of you handles the conversation; it has asked you for help, and "
        "what you return is spoken to the user in the voice model's own "
        "words.\n\n"
        "What reaches you is the conversation so far as a speech transcript, so "
        "it is spoken language: it wanders, it backtracks, and the recognizer "
        "mishears words. The request is never stated separately — work out what "
        "the user needs from the most recent turns and from the context above. "
        "Where the user corrected themselves, only the correction counts.\n\n"
        "Use your tools when the answer needs facts you do not have. Return the "
        "relevant facts in at most two short sentences, with no markdown and no "
        "preamble. Use confirmed values, never invent one, and say plainly when "
        "you cannot establish something.\n\n"
        "Some of your tools do not answer a question, they DO something the "
        "user has asked for. Call those. Do not describe what you could do, do "
        "not list the tool, do not ask which one to use, and never say you are "
        "unable to do something one of your tools does — calling it IS how you "
        "do it. Ask a question only when the conversation leaves you unable to "
        "act at all; the answer to \"what exactly do you want?\" is almost "
        "always already in it."
    )
    TALK_GENERATE_PROMPT: str = (
        "You write the final text the user has just discussed with you by voice. "
        "The conversation is the brief: honour every instruction, fact and "
        "preference expressed in it, and nothing else. It is a transcript of "
        "speech, so read past the hesitations and repetitions, and where the user "
        "corrected themselves keep only the corrected version. Output ONLY the "
        "finished "
        "text — no preamble, no commentary, no surrounding quotes, no code fences "
        "unless the text itself is code. Write it in the language the user spoke, "
        "ready to paste as-is."
    )
    # The closing user turn that asks for it (appended to the conversation).
    TALK_GENERATE_REQUEST: str = (
        "The conversation is over. Write the final text now, following everything "
        "we discussed. Output only that text."
    )

    # --- Mode Definitions (icon, overlay text, colors) ---
    MODES: Dict[str, Dict[str, str]] = field(default_factory=lambda: {
        "dictation":  {"icon": "🎙️", "text": "Listening...",    "bg": "bg", "fg": "accent"},
        "ai":         {"icon": "🤖", "text": "Chat Mode...",    "bg": "bg", "fg": "accent"},
        "talk":       {"icon": "🗣️", "text": "Talk Mode...",    "bg": "bg", "fg": "accent"},
        # The companion shows no overlay (its bubble is the whole UI); the entry
        # keeps the table complete for anything that iterates it.
        "companion":  {"icon": "🫧", "text": "Companion...",    "bg": "bg", "fg": "accent"},
        "companion_wake": {"icon": "🫧", "text": "Companion...", "bg": "bg", "fg": "accent"},
        "meeting":    {"icon": "📝", "text": "Meeting...",      "bg": "bg", "fg": "accent"},
    })

    #: The modes whose hotkey records audio while it is held. MODES above is the
    #: overlay's appearance table and is NOT this list: 'talk' has a look there
    #: but owns the microphone through its own session, not through the key.
    RECORDING_MODES: Tuple[str, ...] = ("dictation",)
    # Which global hotkeys listen: "all", "chords" (modifier chords only) or "none".
    HOTKEYS_ACTIVE: str = "all"

    # --- Hotkey Definitions ---
    # format: "id": (Label, [chord specs])
    # A chord spec is "+"-joined: the LAST token is the trigger key; any leading
    # tokens are modifiers (ALT/CTRL/SHIFT/SUPER, or a specific key name). So a
    # spec is either a single key ("RIGHTALT", "F3") or a combo ("ALT+SPACE",
    # "CTRL+SHIFT+D"). evdev key names — work on both X11 and Wayland.
    # Override per-mode in config.toml under [hotkeys], e.g.
    #   dictation = ["ALT+SPACE", "F3"]
    HOTKEY_DEFS: Dict[str, Tuple[str, List[str]]] = field(default_factory=lambda: {
        "dictation":  ("R-Alt / F3", ["RIGHTALT", "F3", "F13"]),
        "ai":         ("F4",  ["F4", "F14"]),
        # Spoken conversation that ends in one generated, ready-to-paste text.
        "talk":       ("F6",  ["F6"]),
        "pin":        ("F9",  ["F9", "NEXTSONG"]),
        "tts":        ("F10", ["F10", "MUTE"]),
        # Cancel the active recording / in-flight transcription (no text inserted).
        "cancel":     ("Esc", ["ESC"]),
        # Pause / resume the current recording (capture is held, not stopped).
        "pause":      ("Space", ["SPACE"]),
        # Stop the recording and choose this dictation's refinement level.
        # Unbound by default — assign a key in Settings → Hotkeys.
        "refine":     ("(unset)", []),
        # Companion: toggle silence mode (the wake word stops being listened for).
        "companion":  ("F7",  ["F7"]),
        # Companion: open a session without the wake word (also in silence
        # mode), or end the open one.
        "companion_wake": ("F8",  ["F8"]),
        # Meeting notes: open the panel that comes before a recording, or end it.
        # Unbound by default — the bubble's menu does the same.
        "meeting":    ("(unset)", []),
    })


# ---------------------------------------------------------------------------
# User config loading (config.toml -> overrides on top of defaults)
# ---------------------------------------------------------------------------
def _load_user_toml() -> Dict[str, Any]:
    """Read config.toml, returning {} if absent or malformed."""
    if not CONFIG_FILE.exists():
        return {}
    try:
        with open(CONFIG_FILE, "rb") as f:
            return tomllib.load(f)
    except Exception as e:
        print(f"⚠️ Failed to parse {CONFIG_FILE}: {e} — using defaults")
        return {}


def _resolve_keycode(name: str) -> int:
    """
    Resolve an evdev key name to its keycode.

    Accepts "F3", "KEY_F3", "RIGHTALT", "right alt" (case/underscore tolerant).
    Raises ValueError on an unknown name.
    """
    candidate = name.strip().upper().replace(" ", "_")
    if not candidate.startswith("KEY_"):
        candidate = f"KEY_{candidate}"
    code = getattr(ecodes, candidate, None)
    if not isinstance(code, int):
        raise ValueError(f"unknown key name '{name}'")
    return code


# Modifier name → keycodes that satisfy it (any one held is enough).
_MODIFIER_ALIASES: Dict[str, Tuple[int, ...]] = {
    "ALT":     (ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT),
    "CTRL":    (ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL),
    "CONTROL": (ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL),
    "SHIFT":   (ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT),
    "SUPER":   (ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA),
    "META":    (ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA),
    "WIN":     (ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA),
}

# Reverse map: a modifier keycode → its friendly name (used by chord capture).
_MODIFIER_NAME_BY_CODE: Dict[int, str] = {
    code: name
    for name in ("ALT", "CTRL", "SHIFT", "SUPER")
    for code in _MODIFIER_ALIASES[name]
}
#: keycodes recognised as modifiers (used by the capture UI to build combos).
MODIFIER_CODES = frozenset(_MODIFIER_NAME_BY_CODE)


def modifier_name(code: int):
    """Friendly modifier name for a keycode (KEY_LEFTALT → 'ALT'), or None."""
    return _MODIFIER_NAME_BY_CODE.get(code)


def _resolve_modifier(token: str) -> frozenset:
    """Resolve a modifier token to the set of keycodes that satisfy it."""
    key = token.strip().upper().replace(" ", "_")
    if key.startswith("KEY_"):
        key = key[4:]
    if key in _MODIFIER_ALIASES:
        return frozenset(_MODIFIER_ALIASES[key])
    return frozenset({_resolve_keycode(token)})  # a specific key acting as modifier


def parse_chord(spec: str) -> Tuple[int, Tuple[frozenset, ...]]:
    """
    Parse a chord spec into ``(trigger_keycode, (modifier_groups...))``.

    The last ``+``-separated token is the trigger; leading tokens are modifiers.
    ``"F3"`` → ``(KEY_F3, ())``; ``"ALT+SPACE"`` →
    ``(KEY_SPACE, ({KEY_LEFTALT, KEY_RIGHTALT},))``. Raises ``ValueError`` on an
    unknown key/modifier name.
    """
    parts = [p for p in spec.replace(" ", "").split("+") if p]
    if not parts:
        raise ValueError(f"empty hotkey spec '{spec}'")
    *mods, trigger = parts
    return _resolve_keycode(trigger), tuple(_resolve_modifier(m) for m in mods)


HOTKEY_SCOPES = ("all", "chords", "none")
# Keys that only mean something inside an open session: never "global", so the
# scope does not cut them (KeyboardHandler lets them through only while one runs).
SESSION_MODES = ("cancel", "pause", "refine")


def spec_active(mode: str, spec: str, scope: str) -> bool:
    """Does the ``active`` scope leave this chord spec listening?"""
    if scope == "all" or mode in SESSION_MODES:
        return True
    return scope == "chords" and "+" in spec


def resolve_hotkeys(cfg: "Config") -> Dict[str, list]:
    """
    Parse every mode's chord specs into ``(trigger, modifier_groups)`` bindings
    for the keyboard listener. Unparseable specs are skipped with a warning.
    """
    resolved: Dict[str, list] = {}
    for mode, (_label, specs) in cfg.HOTKEY_DEFS.items():
        bindings = []
        for spec in specs:
            try:
                bindings.append(parse_chord(spec))
            except ValueError as e:
                print(f"⚠️ hotkey [{mode}]: {e} — skipped")
        resolved[mode] = bindings
    return resolved


def _build_hotkeys(
    base: Dict[str, Tuple[str, List[str]]],
    overrides: Dict[str, Any],
) -> Dict[str, Tuple[str, List[str]]]:
    """Apply [hotkeys] overrides (lists of chord specs) onto the base defs."""
    result = dict(base)
    for mode, specs in overrides.items():
        if mode not in result:
            print(f"⚠️ config.toml [hotkeys]: unknown mode '{mode}' — ignored")
            continue
        if isinstance(specs, str):
            specs = [specs]
        specs = [str(s).strip() for s in specs if str(s).strip()]
        if not specs:
            continue
        try:  # validate now so we never store a broken binding
            for s in specs:
                parse_chord(s)
        except ValueError as e:
            print(f"⚠️ config.toml [hotkeys.{mode}]: {e} — keeping default")
            continue
        result[mode] = (" / ".join(specs), specs)
    return result


def mcp_servers_from(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """``[mcp.servers.<name>]`` tables of a parsed config.toml; anything else is ignored."""
    servers = data.get("mcp", {}).get("servers", {})
    return {str(n): dict(t) for n, t in servers.items()} if isinstance(servers, dict) else {}


def _companion_names(value) -> Tuple[str, ...]:
    """``[companion] names``: a list of strings with at least one letter (the matcher
    keeps a-z once accents are dropped). Anything else is dropped: empty = the default."""
    if not isinstance(value, list):
        return ()
    names = (n.strip() for n in value if isinstance(n, str))
    return tuple(dict.fromkeys(
        n for n in names if re.search("[a-z]", unicodedata.normalize("NFD", n.lower()))))


def _build_config() -> Config:
    """Construct the global Config, layering config.toml over the defaults."""
    data = _load_user_toml()
    if not data:
        return Config()

    base = Config()
    overrides: Dict[str, Any] = {}

    trans = data.get("transcription", {})
    if "backend" in trans:
        overrides["BACKEND"] = str(trans["backend"])
    if "fallback" in trans:
        overrides["FALLBACK_BACKEND"] = str(trans["fallback"])
    if "whispercpp_model" in trans:
        overrides["WHISPERCPP_MODEL"] = str(trans["whispercpp_model"])
    if "openai_model" in trans:
        overrides["OPENAI_MODEL"] = str(trans["openai_model"])
    if "openai_eagerness" in trans:
        overrides["OPENAI_TURN_EAGERNESS"] = str(trans["openai_eagerness"]).strip().lower()
    if "deepgram_model" in trans:
        overrides["DEEPGRAM_MODEL"] = str(trans["deepgram_model"])
    if "model" in trans:
        overrides["MODEL_WHISPER"] = str(trans["model"])
    if "language" in trans:
        overrides["WHISPER_LANGUAGE"] = str(trans["language"])
    if "vocabulary" in trans:
        overrides["VOCABULARY"] = str(trans["vocabulary"]).strip()
    if "input_device" in trans:
        overrides["INPUT_DEVICE"] = str(trans["input_device"])
    if str(trans.get("media", "")) in ("off", "resume", "duck"):
        overrides["MEDIA"] = str(trans["media"])
    if "media_duck_volume" in trans:
        overrides["MEDIA_DUCK_VOLUME"] = float(trans["media_duck_volume"])
    if "media_grace_s" in trans:
        overrides["MEDIA_GRACE_S"] = float(trans["media_grace_s"])
    if "sample_rate" in trans:
        overrides["SAMPLE_RATE"] = int(trans["sample_rate"])
    if "min_audio_sec" in trans:
        overrides["MIN_AUDIO_SEC"] = float(trans["min_audio_sec"])
    if "upload_sample_rate" in trans:
        overrides["UPLOAD_SAMPLE_RATE"] = int(trans["upload_sample_rate"])
    if "hallucinations" in trans:
        overrides["HALLUCINATIONS"] = frozenset(
            str(h).strip().lower() for h in trans["hallucinations"]
        )

    meeting = data.get("meeting", {})
    if str(meeting.get("model", "")).strip():
        overrides["MEETING_MODEL"] = str(meeting["model"]).strip()
    if "notes_model" in meeting:
        overrides["MEETING_NOTES_MODEL"] = str(meeting["notes_model"]).strip()

    post = data.get("postprocess", {})
    # Back-compat: map the old `mode` (none/correct/reformulate/translate) onto
    # the new level + translate axes when the new keys aren't present.
    _mode_to_level = {"none": 0, "correct": 1, "reformulate": 2}
    if "level" in post:
        overrides["POSTPROCESS_LEVEL"] = max(0, min(POSTPROCESS_MAX_LEVEL, int(post["level"])))
    elif "mode" in post:
        m = str(post["mode"]).strip().lower()
        if m == "translate":
            overrides["POSTPROCESS_TRANSLATE"] = True
        elif m == "reformulate" and str(post.get("reformulate_prompt", "")).strip():
            # old reformulate + a custom prompt → the new Custom level
            overrides["POSTPROCESS_LEVEL"] = POSTPROCESS_CUSTOM_LEVEL
        else:
            overrides["POSTPROCESS_LEVEL"] = _mode_to_level.get(m, 0)
    if "translate" in post:
        overrides["POSTPROCESS_TRANSLATE"] = bool(post["translate"])
    if "format" in post:
        overrides["POSTPROCESS_FORMAT"] = bool(post["format"])
    if "target_language" in post:
        overrides["POSTPROCESS_TARGET_LANG"] = str(post["target_language"])
    # `reformulate_prompt` is the old name for the custom override.
    custom = post.get("custom_prompt", post.get("reformulate_prompt"))
    if custom is not None:
        overrides["POSTPROCESS_CUSTOM_PROMPT"] = str(custom).strip()

    companion = data.get("companion", {})
    if "enabled" in companion:
        overrides["COMPANION_ENABLED"] = bool(companion["enabled"])
    if str(companion.get("click_mode", "")).strip().lower() in ("active", "silent", "talk"):
        overrides["COMPANION_CLICK_MODE"] = str(companion["click_mode"]).strip().lower()
    if str(companion.get("wake_word", "")).strip():
        overrides["COMPANION_WAKE_WORD"] = str(companion["wake_word"]).strip()
    if companion.get("bubble_style") in ("goutte", "plasma", "radar", "reacteur", "signal", "orbe", "regard"):
        overrides["COMPANION_BUBBLE_STYLE"] = companion["bubble_style"]
    if companion.get("cursor_style") in ("goutte", "comete", "orbite", "cerfvolant", "plume", "fleche"):
        overrides["COMPANION_CURSOR_STYLE"] = companion["cursor_style"]
    size = companion.get("cursor_size")
    if isinstance(size, int) and not isinstance(size, bool):
        overrides["COMPANION_CURSOR_SIZE"] = max(20, min(72, size))
    if "cursor_from_bubble" in companion:
        overrides["COMPANION_CURSOR_FROM_BUBBLE"] = bool(companion["cursor_from_bubble"])
    if str(companion.get("live_voice", "")).strip():
        overrides["COMPANION_LIVE_VOICE"] = str(companion["live_voice"]).strip().lower()
    if str(companion.get("live_provider", "")).strip().lower() in base.TALK_LIVE_PROVIDERS:
        overrides["COMPANION_LIVE_PROVIDER"] = str(companion["live_provider"]).strip().lower()
    if str(companion.get("gemini_model", "")).strip():
        overrides["COMPANION_GEMINI_MODEL"] = str(companion["gemini_model"]).strip()
    for v in base.TALK_GEMINI_VOICES:   # case-insensitive, stored as Google spells it
        if v.lower() == str(companion.get("gemini_voice", "")).strip().lower():
            overrides["COMPANION_GEMINI_VOICE"] = v
    if str(companion.get("live_delegation", "")).strip().lower() in base.TALK_LIVE_DELEGATIONS:
        overrides["COMPANION_LIVE_DELEGATION"] = str(companion["live_delegation"]).strip().lower()
    if str(companion.get("live_backend_model", "")).strip():
        overrides["COMPANION_LIVE_BACKEND_MODEL"] = str(companion["live_backend_model"]).strip()
    if str(companion.get("live_web_search", "")).strip().lower() in base.TALK_LIVE_WEB_SEARCHES:
        overrides["COMPANION_LIVE_WEB_SEARCH"] = str(companion["live_web_search"]).strip().lower()
    if "instructions" in companion:
        overrides["COMPANION_INSTRUCTIONS"] = str(companion["instructions"]).strip()
    if "silence_on_lock" in companion:
        overrides["COMPANION_SILENCE_ON_LOCK"] = bool(companion["silence_on_lock"])
    if "silence_idle_min" in companion:
        overrides["COMPANION_SILENCE_IDLE_MIN"] = max(0, int(companion["silence_idle_min"]))
    if "idle_timeout" in companion:
        overrides["COMPANION_IDLE_TIMEOUT"] = float(companion["idle_timeout"])
    if "source_silence" in companion:
        overrides["COMPANION_SOURCE_SILENCE_SEC"] = float(companion["source_silence"])
    if "resume_min" in companion:
        overrides["COMPANION_RESUME_MIN"] = max(0.0, float(companion["resume_min"]))
    if "names" in companion:
        names = _companion_names(companion["names"])
        if names:
            overrides["COMPANION_NAMES"] = names
    if "name_anywhere" in companion:
        overrides["COMPANION_NAME_ANYWHERE"] = bool(companion["name_anywhere"])
    if "active_listening" in companion:
        overrides["COMPANION_ACTIVE_LISTENING"] = bool(companion["active_listening"])
    if "follow_up_sec" in companion:
        overrides["COMPANION_FOLLOW_UP_SEC"] = max(0.0, float(companion["follow_up_sec"]))
    if "listen_model" in companion:
        overrides["COMPANION_LISTEN_MODEL"] = str(companion["listen_model"]).strip()
    if "follow_up_judge" in companion:
        overrides["COMPANION_FOLLOW_UP_JUDGE"] = bool(companion["follow_up_judge"])
    if "digest_max" in companion:
        overrides["COMPANION_DIGEST_MAX"] = max(3, int(companion["digest_max"]))
    if "duck_on_assistant" in companion:
        overrides["COMPANION_DUCK_ON_ASSISTANT"] = bool(companion["duck_on_assistant"])
    if "duck_on_user" in companion:
        overrides["COMPANION_DUCK_ON_USER"] = bool(companion["duck_on_user"])
    if "duck_hold" in companion:
        overrides["COMPANION_DUCK_HOLD_SEC"] = float(companion["duck_hold"])
    if "stop_phrases" in companion:
        overrides["COMPANION_STOP_PHRASES"] = tuple(
            str(p).strip().lower() for p in companion["stop_phrases"] if str(p).strip()
        )

    if mcp_servers_from(data):
        overrides["MCP_SERVERS"] = mcp_servers_from(data)
    if isinstance(data.get("rules"), list):
        overrides["RULES"] = [dict(r) for r in data["rules"] if isinstance(r, dict)]

    talk = data.get("talk", {})
    if "vad" in talk:
        overrides["TALK_VAD"] = bool(talk["vad"])
    if "vad_threshold" in talk:
        overrides["TALK_VAD_THRESHOLD"] = float(talk["vad_threshold"])
    if "silence_ms" in talk:
        overrides["TALK_VAD_SILENCE_MS"] = int(talk["silence_ms"])
    if "min_speech_ms" in talk:
        overrides["TALK_VAD_MIN_SPEECH_MS"] = int(talk["min_speech_ms"])
    if "turn_timeout" in talk:
        overrides["TALK_TURN_TIMEOUT"] = float(talk["turn_timeout"])
    if "free_keyboard" in talk:
        overrides["TALK_FREE_KEYBOARD"] = bool(talk["free_keyboard"])
    if "idle_timeout" in talk:
        overrides["TALK_IDLE_TIMEOUT"] = float(talk["idle_timeout"])
    if "max_turns" in talk:
        overrides["TALK_MAX_TURNS"] = int(talk["max_turns"])
    if "review_timeout" in talk:
        overrides["TALK_REVIEW_TIMEOUT"] = float(talk["review_timeout"])
    if "depth" in talk:
        overrides["TALK_DEPTH"] = str(talk["depth"]).strip().lower()
    # Back-compat: `auto_finish` was one enum before the two toggles split it.
    if "auto_finish" in talk:
        legacy = str(talk["auto_finish"]).strip().lower()
        overrides["TALK_FINISH_ON_PHRASE"] = legacy in ("asked", "model")
        overrides["TALK_FINISH_BY_MODEL"] = legacy == "model"
    if "finish_on_phrase" in talk:
        overrides["TALK_FINISH_ON_PHRASE"] = bool(talk["finish_on_phrase"])
    if "finish_by_model" in talk:
        overrides["TALK_FINISH_BY_MODEL"] = bool(talk["finish_by_model"])
    if "finish_phrases" in talk:
        overrides["TALK_FINISH_PHRASES"] = tuple(
            str(phrase).strip().lower() for phrase in talk["finish_phrases"]
            if str(phrase).strip()
        )
    if "screenshot" in talk:
        overrides["TALK_SCREENSHOT"] = bool(talk["screenshot"])
    if "screenshot_region" in talk:
        overrides["TALK_SCREENSHOT_REGION"] = str(talk["screenshot_region"]).strip().lower()
    if "screenshot_cursor_px" in talk:
        overrides["TALK_SCREENSHOT_CURSOR_PX"] = int(talk["screenshot_cursor_px"])
    if "screenshot_restore_clipboard" in talk:
        overrides["TALK_SCREENSHOT_RESTORE_CLIPBOARD"] = bool(
            talk["screenshot_restore_clipboard"])
    if "screenshot_max_px" in talk:
        overrides["TALK_SCREENSHOT_MAX_PX"] = int(talk["screenshot_max_px"])
    if str(talk.get("screen_prompt", "")).strip():
        overrides["TALK_SCREEN_PROMPT"] = str(talk["screen_prompt"]).strip()
    if "semantic_turns" in talk:
        overrides["TALK_SEMANTIC_TURNS"] = bool(talk["semantic_turns"])
    if "turn_threshold" in talk:
        overrides["TALK_TURN_THRESHOLD"] = float(talk["turn_threshold"])
    if "semantic_trigger_ms" in talk:
        overrides["TALK_SEMANTIC_TRIGGER_MS"] = int(talk["semantic_trigger_ms"])
    if "max_silence_ms" in talk:
        overrides["TALK_TURN_MAX_SILENCE_MS"] = int(talk["max_silence_ms"])
    # `turn_model_path`/`turn_model_url` were two keys before one took both jobs.
    for legacy in ("turn_model_url", "turn_model_path", "turn_model"):
        if str(talk.get(legacy, "")).strip():
            overrides["TALK_TURN_MODEL"] = str(talk[legacy]).strip()
    if "speak_replies" in talk:
        overrides["TALK_SPEAK_REPLIES"] = bool(talk["speak_replies"])
    if "auto_paste" in talk:
        overrides["TALK_AUTO_PASTE"] = bool(talk["auto_paste"])
    if str(talk.get("engine", "")).strip():
        overrides["TALK_ENGINE"] = str(talk["engine"]).strip().lower()
    if str(talk.get("realtime_model", "")).strip():
        overrides["TALK_REALTIME_MODEL"] = str(talk["realtime_model"]).strip()
    if str(talk.get("realtime_voice", "")).strip():
        # Lowercased: the API rejects "Echo", and a config file is typed by hand.
        overrides["TALK_REALTIME_VOICE"] = str(talk["realtime_voice"]).strip().lower()
    if str(talk.get("realtime_transcribe", "")).strip():
        overrides["TALK_REALTIME_TRANSCRIBE"] = str(talk["realtime_transcribe"]).strip()
    if str(talk.get("live_provider", "")).strip().lower() in base.TALK_LIVE_PROVIDERS:
        overrides["TALK_LIVE_PROVIDER"] = str(talk["live_provider"]).strip().lower()
    if str(talk.get("gemini_model", "")).strip():
        overrides["TALK_GEMINI_MODEL"] = str(talk["gemini_model"]).strip()
    if str(talk.get("gemini_delegation", "")).strip().lower() in ("consult", "native"):
        overrides["TALK_GEMINI_DELEGATION"] = str(talk["gemini_delegation"]).strip().lower()
    if str(talk.get("gemini_thinking", "")).strip().lower() in ("low", "medium", "high"):
        overrides["TALK_GEMINI_THINKING"] = str(talk["gemini_thinking"]).strip().lower()
    if isinstance(talk.get("gemini_look_sec"), int) and 0 <= talk["gemini_look_sec"] <= 30:
        overrides["TALK_GEMINI_LOOK_SEC"] = talk["gemini_look_sec"]
    if str(talk.get("gemini_resolution", "")).strip().lower() in ("low", "medium", "high"):
        overrides["TALK_GEMINI_RESOLUTION"] = str(talk["gemini_resolution"]).strip().lower()
    for v in base.TALK_GEMINI_VOICES:   # case-insensitive, stored as Google spells it
        if v.lower() == str(talk.get("gemini_voice", "")).strip().lower():
            overrides["TALK_GEMINI_VOICE"] = v
    if str(talk.get("live_model", "")).strip():
        overrides["TALK_LIVE_MODEL"] = str(talk["live_model"]).strip()
    if str(talk.get("live_voice", "")).strip():
        overrides["TALK_LIVE_VOICE"] = str(talk["live_voice"]).strip().lower()
    if str(talk.get("live_delegation", "")).strip().lower() in base.TALK_LIVE_DELEGATIONS:
        overrides["TALK_LIVE_DELEGATION"] = str(talk["live_delegation"]).strip().lower()
    if str(talk.get("live_backend_model", "")).strip():
        overrides["TALK_LIVE_BACKEND_MODEL"] = str(talk["live_backend_model"]).strip()
    if "live_turn_gap" in talk:
        overrides["TALK_LIVE_TURN_GAP"] = float(talk["live_turn_gap"])
    if str(talk.get("live_web_search", "")).strip().lower() in base.TALK_LIVE_WEB_SEARCHES:
        overrides["TALK_LIVE_WEB_SEARCH"] = str(talk["live_web_search"]).strip().lower()
    if "barge_in" in talk:
        overrides["TALK_BARGE_IN"] = bool(talk["barge_in"])
    if "barge_in_ms" in talk:
        overrides["TALK_BARGE_IN_MS"] = int(talk["barge_in_ms"])
    if "barge_in_keep" in talk:
        overrides["TALK_BARGE_IN_KEEP"] = float(talk["barge_in_keep"])
    if "barge_in_margin" in talk:
        overrides["TALK_BARGE_IN_MARGIN"] = float(talk["barge_in_margin"])
    if "headset" in talk and bool(talk["headset"]):
        overrides["TALK_ECHO_GUARD"] = "headset"
    if str(talk.get("echo_guard", "")).strip().lower() in base.TALK_ECHO_GUARDS:
        overrides["TALK_ECHO_GUARD"] = str(talk["echo_guard"]).strip().lower()
    if str(talk.get("system_prompt", "")).strip():
        overrides["TALK_SYSTEM_PROMPT"] = str(talk["system_prompt"]).strip()
    if "chat_prompt" in talk and str(talk["chat_prompt"]).strip():
        overrides["TALK_CHAT_PROMPT"] = str(talk["chat_prompt"]).strip()
    if "instructions" in talk:
        overrides["TALK_INSTRUCTIONS"] = str(talk["instructions"]).strip()
    if str(talk.get("generate_prompt", "")).strip():
        overrides["TALK_GENERATE_PROMPT"] = str(talk["generate_prompt"]).strip()

    clip = data.get("clipboard", {})
    if "paste_delay" in clip:
        overrides["CLIPBOARD_PASTE_DELAY"] = float(clip["paste_delay"])
    if "restore_delay" in clip:
        overrides["CLIPBOARD_RESTORE_DELAY"] = float(clip["restore_delay"])
    if "terminal_cache_ttl" in clip:
        overrides["TERMINAL_CACHE_TTL"] = float(clip["terminal_cache_ttl"])

    models = data.get("models", {})
    if "provider" in models:
        overrides["AI_PROVIDER"] = str(models["provider"])
    if "chat" in models:
        overrides["MODEL_CHAT"] = str(models["chat"])
    if models.get("agent_provider", "") in base.AI_PROVIDERS + ("",):
        overrides["AGENT_PROVIDER"] = str(models.get("agent_provider", ""))
    if "agent" in models:
        overrides["MODEL_AGENT"] = str(models["agent"]).strip()
    if models.get("vision_provider") in base.AI_PROVIDERS:
        overrides["VISION_PROVIDER"] = str(models["vision_provider"])
    if "vision" in models:
        overrides["MODEL_VISION"] = str(models["vision"])
    if models.get("research_provider") in base.RESEARCH_PROVIDERS:
        overrides["RESEARCH_PROVIDER"] = str(models["research_provider"])
    if str(models.get("research", "")).strip():
        overrides["MODEL_RESEARCH"] = str(models["research"]).strip()
    for key, name, kind in (("agent_max_turns", "AGENT_MAX_TURNS", int),
                            ("agent_max_sec", "AGENT_MAX_SEC", float)):
        try:
            if kind(talk.get(key, 0)) > 0:
                overrides[name] = kind(talk[key])
        except (TypeError, ValueError):
            pass
    if "research" in talk:
        overrides["TALK_RESEARCH"] = bool(talk["research"])
    if "write_tool" in talk:
        overrides["TALK_WRITE_TOOL"] = bool(talk["write_tool"])
    if "mail_signature" in talk:
        overrides["TALK_MAIL_SIGNATURE"] = str(talk["mail_signature"])
    if "look_tool" in talk:
        overrides["TALK_LOOK_TOOL"] = bool(talk["look_tool"])
    desktop = data.get("desktop", {})
    if "enabled" in desktop:
        overrides["DESKTOP"] = desktop["enabled"] is True
    if isinstance(desktop.get("apps"), list):
        overrides["DESKTOP_APPS"] = tuple(str(a).strip() for a in desktop["apps"] if str(a).strip())
    if "mode" in desktop:       # an unknown value is the strict one
        overrides["DESKTOP_MODE"] = "except" if desktop["mode"] == "except" else "only"
    for key, name in (("excluded", "DESKTOP_EXCLUDED"), ("editors_allowed", "DESKTOP_EDITORS_ALLOWED")):
        value = desktop.get(key, [])
        value = [value] if isinstance(value, str) else value
        if isinstance(value, list):
            overrides[name] = tuple(str(a).strip() for a in value if str(a).strip())
        elif key == "excluded":             # what was meant to be left out is unknown
            overrides["DESKTOP_MODE"] = "only"
    if "confirm" in desktop:
        overrides["DESKTOP_CONFIRM"] = str(desktop["confirm"])
    if "files" in desktop:
        overrides["DESKTOP_FILES"] = desktop["files"] is not False
    if "cursor" in desktop:
        overrides["DESKTOP_CURSOR"] = desktop["cursor"] is not False
    if "images" in desktop:
        overrides["DESKTOP_IMAGES"] = desktop["images"] is True
    chrome = data.get("chrome", {})
    if "enabled" in chrome:
        overrides["CHROME"] = chrome["enabled"] is True
    if "access" in chrome:      # anything but "act" reads only
        overrides["CHROME_ACCESS"] = "act" if chrome["access"] == "act" else "read"
    if "sites" in chrome:       # an unknown mode shows the allowed list only
        overrides["CHROME_SITES"] = "blocked" if chrome["sites"] == "blocked" else "allowed"
    for key, name in (("blocked", "CHROME_BLOCKED"), ("allowed", "CHROME_ALLOWED")):
        if key in chrome:
            value = chrome[key] if isinstance(chrome[key], list) else [chrome[key]]
            overrides[name] = tuple(str(v).strip() for v in value if str(v).strip())
    if "confirm" in chrome:
        overrides["CHROME_CONFIRM"] = str(chrome["confirm"])
    if "user_data_dir" in chrome:
        overrides["CHROME_USER_DATA_DIR"] = str(chrome["user_data_dir"]).strip()
    if "board" in talk:
        overrides["TALK_BOARD"] = bool(talk["board"])
    if "board_pushed_only" in talk:
        overrides["TALK_BOARD_PUSHED_ONLY"] = bool(talk["board_pushed_only"])
    if "board_catchup_sec" in talk:
        overrides["TALK_BOARD_CATCHUP_SEC"] = float(talk["board_catchup_sec"])
    if "tts" in models:
        overrides["MODEL_TTS"] = str(models["tts"])

    overlay = data.get("overlay", {})
    if "width" in overlay:
        overrides["OVERLAY_WIDTH"] = int(overlay["width"])
    if "height" in overlay:
        overrides["OVERLAY_HEIGHT"] = int(overlay["height"])
    if "chat_auto_hide" in overlay:
        overrides["CHAT_AUTO_HIDE_SEC"] = int(overlay["chat_auto_hide"])

    hotkeys = dict(data.get("hotkeys", {}))
    scope = str(hotkeys.pop("active", "all")).strip().lower()
    if scope not in HOTKEY_SCOPES:
        print(f"⚠️ config.toml [hotkeys] active: '{scope}' unknown — using 'all'")
        scope = "all"
    overrides["HOTKEYS_ACTIVE"] = scope
    if hotkeys:
        overrides["HOTKEY_DEFS"] = _build_hotkeys(base.HOTKEY_DEFS, hotkeys)

    return replace(base, **overrides)


# Global config instance
CFG = _build_config()


def reload_config() -> Config:
    """
    Re-read config.toml and rebuild the global ``CFG`` (used by the settings UI
    to apply edits live).

    Note: modules that did ``from loquivox.config import CFG`` keep their old
    reference, so settings that are only read at import/startup (e.g. overlay
    size) still need a service restart. Transcription settings apply live because
    the dispatcher is reconfigured from the returned fresh config; hotkeys apply
    live because KeyboardHandler.reload_hotkeys() rebuilds its keycode map from it.
    """
    global CFG
    CFG = _build_config()
    return CFG
