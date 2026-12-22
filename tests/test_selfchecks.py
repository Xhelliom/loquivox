"""
Module self-checks (``if __name__ == "__main__"``) run on defaults, never on the
user's config: each one is run in a HOME whose config would break it, and must
pass without opening a single file of it. Some need GTK and a display.

    python tests/test_selfchecks.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import os
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
#: not self-checks: the app itself, a visual demo that wants the user's style, an installer
NOT_CHECKS = {"loquivox.app", "loquivox.ui.companion_bubble", "loquivox.ui.companion_cursor",
              "loquivox.services.desktop_driver"}
#: settings an operator may well have, each of which a self-check once tripped on
HOSTILE = {
    "config.toml": '[talk]\necho_guard = "off"\nlive_provider = "google"\n',
    "settings.json": "{}",
    "memory.toml": '[[rules]]\nid = "1"\ntext = "never mention ping"\ndate = "2026-01-01"\n',
    "facts.toml": "",
}
#: runs a module as ``python -m`` does, and reports any file of the user's config it opens
SPY = """
import os, runpy, sys
private = os.path.join(os.environ["HOME"], ".config", "loquivox")
read = []
def hook(event, args):
    if event == "open" and str(args[0]).startswith(private):
        read.append(os.path.basename(str(args[0])))
sys.addaudithook(hook)
try:
    runpy.run_module(sys.argv[1], run_name="__main__", alter_sys=True)
finally:
    if read:
        sys.stdout.flush()
        print("read the user's config:", sorted(set(read)), file=sys.stderr, flush=True)
        os._exit(3)
"""


def modules() -> list:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        if '\nif __name__ == "__main__":' in path.read_text():
            name = ".".join(path.relative_to(SRC).with_suffix("").parts)
            if name not in NOT_CHECKS:
                found.append(name)
    return found


def main() -> int:
    failed = []
    with tempfile.TemporaryDirectory(prefix="loquivox-hostile-") as home:
        private = Path(home, ".config", "loquivox")
        private.mkdir(parents=True)
        for name, text in HOSTILE.items():
            (private / name).write_text(text)
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=f"{home}/.config",
                   XDG_STATE_HOME=f"{home}/.local/state", PYTHONPATH=str(SRC))
        for key in ("GROQ_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY",
                    "ANTHROPIC_API_KEY", "DEEPGRAM_API_KEY"):
            env.pop(key, None)
        for module in modules():
            done = subprocess.run([sys.executable, "-c", SPY, module], env=env,
                                  capture_output=True, text=True, timeout=120)
            if done.returncode:
                failed.append(module)
                print(f"FAIL {module}\n  " + "\n  ".join(done.stderr.strip().splitlines()[-3:]))
            else:
                print(f"ok {module}")
    print(f"{len(failed)} failed" if failed else "✓ self-checks never read the user's config")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
