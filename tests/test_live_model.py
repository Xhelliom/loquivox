"""
The Live model and what it is told: gpt-live-1.1 without any setting (talk and
companion), the 16/10 voices, and a plain-language delegation policy in the
session instructions.

No microphone, no GTK, no network:

    python tests/test_live_model.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import loquivox.config as config_module  # noqa: E402
from loquivox.handlers import companion as comp  # noqa: E402
from loquivox.services import plugins  # noqa: E402
from loquivox.services.live_talk import LiveTalk  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402

NEW_VOICES = ("brise", "sillage", "nuri", "juni", "flitz", "nira", "harema",
              "shida", "noeul")


def test_both_sessions_open_on_1_1_without_a_setting():
    cfg = config_module.CFG
    assert cfg.TALK_LIVE_MODEL == "gpt-live-1.1"
    assert LiveTalk(TalkSession())._config()["model"] == "gpt-live-1.1"
    companion = LiveTalk(TalkSession(write=False), **comp.live_options(cfg))
    assert companion._config()["model"] == "gpt-live-1.1"
    print("✓ talk and companion Live sessions open on gpt-live-1.1")


def test_the_new_voices_are_offered():
    voices = config_module.CFG.TALK_LIVE_VOICES
    assert set(NEW_VOICES) <= set(voices), set(NEW_VOICES) - set(voices)
    assert len(voices) == len(set(voices)) == 31
    print("✓ the nine voices of 16/10 are in the list")


def test_the_instructions_say_when_to_delegate():
    plugins.register(plugins.Plugin(
        name="water_plants", description="Water the plants on the balcony.",
        parameters={"type": "object", "properties": {}},
        run=lambda args: "done", message=lambda *a: {"role": "system", "content": "x"},
        started=lambda args: "ok", enabled=lambda: True))
    for delegation in ("client", "responses"):
        text = LiveTalk(TalkSession(write=False),
                        delegation=delegation)._config()["instructions"]
        for part in ("Delegation policy", "Delegate to the backend when",
                     "Do not delegate when", "Do not guess the result",
                     "water_plants: Water the plants on the balcony."):
            assert part in text, (delegation, part)
    print("✓ both delegation modes describe, in plain words, when to delegate")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
