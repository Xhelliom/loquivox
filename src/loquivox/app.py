"""
Loquivox — Application entry point.

``loquivox`` starts the app; ``loquivox --report`` writes the diagnostic
report and exits, ``--version`` prints the version, ``--rules-check`` and
``--rules-catalog`` serve whoever writes the event rules. These flags are handled
before GTK is imported, because the machine that needs a report is often the
one where the GTK stack is what is broken.
"""
from __future__ import annotations

import os
import sys
import threading
import warnings

# Suppress libEGL warnings by forcing software rendering for GTK/WebKit
os.environ["LIBGL_ALWAYS_SOFTWARE"] = "1"
os.environ["WEBKIT_DISABLE_COMPOSITING_MODE"] = "1"
# Our audio streams carry a name of our own, so "lower everything else" can
# tell them from the music (services/media.py). Before any stream opens.
os.environ.update(PULSE_PROP="application.name=Loquivox application.id=loquivox",
                  PIPEWIRE_PROPS="{ application.name=Loquivox application.id=loquivox }")

warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", message=".*Specified provider 'CUDAExecutionProvider'.*")

from loquivox import __version__

USAGE = """\
usage: loquivox [--report [PATH] | --export-log [PATH]] [--keep-content] [--version]
       loquivox --rules-check | --rules-catalog

  (no flag)           run the assistant (tray icon + global hotkeys)
  --report [PATH]     write the redacted diagnostic report (default:
                      ~/loquivox-report-<date>.txt; '-' prints it) and exit
  --export-log [PATH] write the whole log, redacted the same way (default:
                      ~/loquivox-log-<date>.txt; '-' prints it) and exit
  --keep-content      keep transcripts and screen descriptions in either
                      (keys, addresses and names are removed regardless)
  --rules-check       validate the [[rules]] of config.toml against the events and
                      the MCP servers' tools; exit 1 if one is wrong (no GTK)
  --rules-catalog     list the events and each MCP server's tools with their
                      argument schemas — what a rule can use (no GTK)
  --version           print the version and exit
"""


def _warm_webkit() -> bool:
    """
    Pay WebKit's one-off startup cost now instead of on the first hotkey.

    The first WebView in a process takes ~270 ms to build — library init and
    the web process pool — and every one after it takes ~3 ms. That first one
    used to be the chat overlay opening on F4 or F6, which froze the GTK loop,
    and with it the recording overlay's animation, at exactly the moment a
    window was supposed to be appearing. The warmth outlives the view, so one
    throwaway is enough. Silent on failure: a machine without WebKit has no
    chat overlay either.
    """
    try:
        import gi
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2
        WebKit2.WebView()
    except Exception:
        pass
    return False


def _start_companion() -> bool:
    """Bubble + local listener. No cloud session until the wake word."""
    try:
        from loquivox import config as config_module
        from loquivox.handlers import companion
        from loquivox.i18n import _
        from loquivox.services.presence import Presence
        from loquivox.state import STATE
        from loquivox.ui.companion_bubble import CompanionBubble

        holder = []
        bubble = CompanionBubble(
            on_click=lambda: holder[0].click(),
            modes=[(_(label), lambda m=m: holder[0].set_mode(m)) for m, label in companion.MODES],
            current=lambda: next((i for i, (m, _l) in enumerate(companion.MODES)
                                  if m == STATE.presence_mode), -1),
            extras=companion.bubble_menu)
        presence = Presence(lambda: holder[0].on_wake(),
                             wake_model=config_module.CFG.COMPANION_WAKE_WORD)
        holder.append(companion.install(presence, bubble))
        holder[0].start()
    except Exception as e:  # no mic, no layer-shell…: the app runs without it
        print(f"⚠️  Companion unavailable: {e}")
    return False


def main() -> None:
    """Application entry point: flags first, the app itself otherwise."""
    argv = sys.argv[1:]
    if "--help" in argv or "-h" in argv:
        print(USAGE, end="")
        return
    if "--version" in argv:
        print(f"loquivox {__version__}")
        return
    if "--report" in argv or "--export-log" in argv:
        from loquivox.diagnostics import report_cli
        rest = [a for a in argv if a not in ("--report", "--export-log")]
        sys.exit(report_cli(rest, full_log="--export-log" in argv))
    if "--rules-check" in argv or "--rules-catalog" in argv:
        from loquivox.services import rules
        sys.exit(rules.cli(argv))
    _run()


def _start_mcp() -> None:
    from loquivox.services import plugins
    plugins.all_plugins()    # imports mcp_tools, which connects the servers


def _run() -> None:
    """Start the assistant: log file, keys, keyboard thread, GTK tray loop."""
    # Mirror stdout/stderr into ~/.local/state/loquivox/loquivox.log before
    # the first print, so the report has something to carry when the app
    # was started from the autostart entry and nobody saw the terminal.
    from loquivox.diagnostics import install_log_file
    log_path = install_log_file()

    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib

    from loquivox.config import CFG, HOTKEY_DESCRIPTIONS, spec_active
    from loquivox.handlers.keyboard import KeyboardHandler
    from loquivox.secrets import load_secrets
    from loquivox.state import STATE
    from loquivox.ui.hotkey_bar import HotkeyBar
    from loquivox.ui.tray import TrayManager

    # Load UI-managed API keys into the environment before any backend reads
    # them (keys present in the file win; inherited env keys still apply).
    load_secrets()
    from loquivox import i18n
    i18n.init()

    print(f"🚀 Loquivox {__version__} is running.")
    if log_path is not None:
        print(f"🪵 Log: {log_path} · bug report: loquivox --report")

    i = 1
    for mode_id, (_label, specs) in CFG.HOTKEY_DEFS.items():
        label = " / ".join(sp for sp in specs
                           if spec_active(mode_id, sp, CFG.HOTKEYS_ACTIVE))
        if specs and not label:
            continue
        desc = HOTKEY_DESCRIPTIONS.get(mode_id, "Unknown Mode")
        print(f" {i}. {label:<13}: {desc}")
        i += 1
    print(f"\n🧠 {STATE.ai_provider}: chat {STATE.ai_chat_model} · "
          f"vision {STATE.ai_vision_model}")
    print("📌 System tray icon active")

    # Start keyboard listener in background thread
    keyboard_thread = threading.Thread(target=KeyboardHandler.run, daemon=True)
    keyboard_thread.start()

    # MCP servers connect beside the keys, so their tools are there by the
    # first conversation (a slow or dead one is a warning, never a block).
    if CFG.MCP_SERVERS:
        threading.Thread(target=_start_mcp, daemon=True).start()

    if CFG.RULES:
        from loquivox.services import rules
        rules.start()

    # Screen-edge hotkey cheat sheet (no-op when turned off in Settings).
    HotkeyBar.start()

    GLib.idle_add(_warm_webkit, priority=GLib.PRIORITY_LOW)

    if CFG.COMPANION_ENABLED:
        GLib.idle_add(_start_companion)

    # Run GTK main loop (blocks)
    try:
        TrayManager.start()
    finally:
        if CFG.MCP_SERVERS:
            from loquivox.services import mcp_tools
            mcp_tools.stop()


if __name__ == "__main__":
    main()
