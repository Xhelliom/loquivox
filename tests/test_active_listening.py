"""
Active listening: a mode switched on and off, where a sentence addressed to the
companion wakes it without its name — judged on this machine only.

No microphone, no whisper, no model, no cloud: transcriptions are injected.

    python tests/test_active_listening.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import contextlib
import io
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import loquivox.config as config_module  # noqa: E402
from loquivox.handlers import companion  # noqa: E402
from loquivox.services import addressee  # noqa: E402
from loquivox.state import STATE  # noqa: E402
from test_name_anywhere import BLOCKS, _cfg, _FBubble, _FPresence  # noqa: E402

ASK = "Quelle heure est-il ?"
CHAT = "Paul, tu peux fermer la fenêtre ?"


def _companion(said=ASK, busy=False):
    _cfg(COMPANION_NAME_ANYWHERE=False, COMPANION_FOLLOW_UP_JUDGE=True)
    STATE.presence_mode, STATE.recording, STATE.active_listening = "active", False, False
    STATE.talk_active = STATE.companion_session = False
    transcribed, woke, cloud = [], [], []
    c = companion.Companion(_FPresence(), _FBubble(), look=lambda s: None,
                            converse=lambda s, prefix=(): None,
                            transcribe=lambda audio: (transcribed.append(1), said)[1],
                            mic_busy=lambda: busy)
    c.wake = lambda force=False, cause="wake_word": woke.append(cause)
    companion.FOLLOW_UP_JUDGE = lambda t, last: (cloud.append(t), (True, "cloud"))[1]
    return c, woke, transcribed, cloud


def _hear(c, method="_name_heard"):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        getattr(c, method)(list(BLOCKS))
    return out.getvalue()


def test_off_by_default_never_persisted_and_every_utterance_is_kept_only_while_on():
    from loquivox.state import AppState, SettingsManager
    assert AppState().active_listening is False
    c, woke, transcribed, _ = _companion()
    assert c.presence.keep_all() is False
    _hear(c)
    assert not transcribed and not woke
    before = SettingsManager.load()
    c.set_listening(True)
    assert STATE.active_listening and c.presence.keep_all()
    assert SettingsManager.load() == before          # off again after a restart
    c.set_listening(False)
    assert not c.presence.keep_all()


def test_an_addressed_sentence_opens_the_session_with_the_audio_heard():
    c, woke, _t, cloud = _companion()
    c.set_listening(True)
    log = _hear(c)
    assert woke == ["addressed"] and len(c.presence.kept) == 1, (woke, log)
    assert "heure" not in log.lower() and not cloud
    c, woke, _t, cloud = _companion(CHAT)
    c.set_listening(True)
    log = _hear(c)
    assert woke == [] and c.presence.kept is None and not cloud
    assert "Paul" not in log and "fenêtre" not in log
    c.set_listening(False)


def test_the_follow_up_window_never_asks_the_cloud_judge_in_this_mode():
    for said, want in ((ASK, ["addressed"]), (CHAT, [])):
        c, woke, _t, cloud = _companion(said)
        c.set_listening(True)
        _hear(c, "_follow_up")
        assert woke == want and cloud == [], (said, woke, cloud)
        c.set_listening(False)


def test_suspended_during_a_call_a_dictation_f4_f6_a_session_and_in_silence():
    for flag in ("recording", "talk_active", "companion_session", "silent", "busy"):
        c, woke, transcribed, _ = _companion(busy=flag == "busy")
        c.set_listening(True)
        if flag == "silent":
            STATE.presence_mode = "silent"
        elif flag != "busy":
            setattr(STATE, flag, True)
        _hear(c)
        STATE.presence_mode = "active"
        STATE.recording = STATE.talk_active = STATE.companion_session = False
        assert not transcribed and not woke, flag
        c.set_listening(False)


def test_a_dictation_is_dropped_from_the_utterance():
    c, _w, _t, _ = _companion()
    c.set_listening(True)
    STATE.recording = True
    c._mic_level(0.4)
    STATE.recording = False
    assert c.presence.dropped == 1
    c.set_listening(False)


def test_switching_it_on_from_silence_listens_and_the_bubble_menu_says_so():
    c, _w, _t, _ = _companion()
    companion._companion = c
    try:
        STATE.presence_mode = "silent"
        labels = lambda: [e[1] for e in companion.bubble_menu()]
        assert "Start active listening" in labels()
        c.set_listening(True)
        assert STATE.presence_mode == "active" and "Stop active listening" in labels()
        c.set_listening(False)
    finally:
        companion._companion = None


def test_the_tray_icon_shows_the_mode():
    from loquivox.ui.tray import TrayManager
    STATE.recording, STATE.presence_mode = False, "active"
    STATE.active_listening = True
    path = TrayManager._icon_path()
    assert path.name == "loquivox-listening-symbolic.svg" and path.is_file()
    STATE.presence_mode = "silent"
    assert TrayManager._icon_path().name == "loquivox-silent-symbolic.svg"
    STATE.presence_mode, STATE.active_listening = "active", False


def test_the_local_model_setting_is_read_from_toml():
    assert config_module.Config().COMPANION_LISTEN_MODEL == ""
    path = Path(_hermetic.HOME) / ".config" / "loquivox" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[companion]\nlisten_model = "~/m.gguf"\n')
    try:
        assert config_module._build_config().COMPANION_LISTEN_MODEL == "~/m.gguf"
    finally:
        path.unlink()


def test_the_local_judge_talks_to_this_machine_only_and_quotes_nothing():
    import math
    real_open, real_proc, real_ready = addressee._open, addressee._proc, addressee._ready
    seen = []

    def fake(path, body=None):
        seen.append(path)
        top = [{"token": "A", "logprob": math.log(0.9)}, {"token": "B", "logprob": math.log(0.1)}]
        return {"choices": [{"logprobs": {"content": [{"top_logprobs": top}]}}]}
    try:
        addressee._open, addressee._proc, addressee._ready = fake, object(), True
        ok, why = addressee.judge("Une phrase secrète")
        assert ok and "secr" not in why and seen == ["/v1/chat/completions"]
        addressee._ready = False
        assert addressee.judge("Quelle heure est-il ?") == (False, "juge en chargement")
    finally:
        addressee._open, addressee._proc, addressee._ready = real_open, real_proc, real_ready


def test_a_missing_model_falls_back_to_the_rules():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        addressee.start("/nonexistent.gguf")
    assert addressee._proc is None and "rules" in out.getvalue()
    assert addressee.judge(ASK)[0] and not addressee.judge(CHAT)[0]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"✓ {name}")
