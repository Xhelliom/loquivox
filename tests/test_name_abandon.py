"""
The wake by name never gives up in silence: every dropped utterance leaves one
journal line with its reason, never the words.

    python tests/test_name_abandon.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import contextlib
import dataclasses
import io
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import loquivox.config as config_module  # noqa: E402
from loquivox.handlers import companion  # noqa: E402
from loquivox.services import addressee, media, presence, turn_detector  # noqa: E402
from loquivox.services.vad import VoiceActivityDetector  # noqa: E402
from loquivox.state import STATE  # noqa: E402
from loquivox.transcription.whispercpp_backend import WhisperCppBackend  # noqa: E402

SECRET = "zanzibar"
BLOCKS = [np.zeros(presence.BLOCK, "float32")]


def _cfg(**kw):
    base = dict(COMPANION_NAME_ANYWHERE=True, COMPANION_NAMES=("Loki",))
    config_module.CFG = dataclasses.replace(config_module.CFG, **{**base, **kw})


def _quiet_state():
    STATE.presence_mode, STATE.active_listening = "active", False
    STATE.recording = STATE.talk_active = STATE.companion_session = False


def _log(fn) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn()
    assert SECRET not in out.getvalue().lower(), out.getvalue()
    return out.getvalue()


class _P:
    listening = True
    def keep_tail(self, blocks): pass


def _companion(text=SECRET, busy="", during=None):
    def transcribe(_audio):
        if during:
            during()
        return text
    _cfg()
    _quiet_state()
    c = companion.Companion(_P(), None, transcribe=transcribe, mic_busy=lambda: busy)
    c.woke = []
    c.wake = lambda force=False, cause="wake_word": c.woke.append(cause)
    return c


def _abandoned(reason: str, c=None, setup=lambda: None) -> None:
    c = c or _companion()
    setup()
    log = _log(lambda: c._name_heard(BLOCKS))
    assert log.count("énoncé abandonné") == 1 and reason in log, (reason, log)
    assert not c.woke
    _quiet_state()


def test_every_reason_the_companion_gives_up_for():
    _abandoned("écoute coupée", setup=lambda: _cfg(COMPANION_NAME_ANYWHERE=False))
    _abandoned("compagnon en silence", setup=lambda: setattr(STATE, "presence_mode", "silent"))
    _abandoned("dictée en cours", setup=lambda: setattr(STATE, "recording", True))
    _abandoned("conversation en cours", setup=lambda: setattr(STATE, "talk_active", True))
    _abandoned("micro occupé (Firefox)", _companion(busy="Firefox"))
    _abandoned("dictée en cours pendant la transcription",
               _companion(during=lambda: setattr(STATE, "recording", True)))
    _abandoned("rien reconnu", _companion(text=""))
    _abandoned("nom non entendu", _companion())
    _abandoned("seconde passe", _companion(text=companion._Unconfirmed(SECRET)))


def test_the_second_pass_marks_what_it_refutes():
    _cfg()
    _quiet_state()
    texts = iter(["Loki " + SECRET, SECRET])
    real = WhisperCppBackend.transcribe
    WhisperCppBackend.transcribe = lambda self, *a: next(texts)
    try:
        assert isinstance(companion._transcribe_locally(BLOCKS[0]), companion._Unconfirmed)
    finally:
        WhisperCppBackend.transcribe = real


def test_a_wake_refused_after_the_name_or_the_judge_is_said():
    c = _companion()
    del c.wake
    STATE.recording = True            # a dictation started just before
    log = _log(lambda: c.wake(cause="name"))
    assert "énoncé abandonné : dictée en cours" in log, log
    c = _companion()
    STATE.active_listening = True
    real = addressee.judge
    addressee.judge = lambda *a: (setattr(STATE, "recording", True), (True, "oui"))[1]
    try:
        log = _log(lambda: c._name_heard(BLOCKS))
    finally:
        addressee.judge = real
        _quiet_state()
    assert "énoncé abandonné : dictée en cours" in log and not c.woke, log


def test_mic_busy_names_the_program():
    import json
    import subprocess
    real = media.subprocess.run
    out = json.dumps([{"properties": {"application.name": "Firefox", "media.name": SECRET}}])
    media.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")
    try:
        assert media.mic_busy() == "Firefox"
    finally:
        media.subprocess.run = real


class _Stream:
    def __init__(self, callback): pass
    def start(self): pass
    def stop(self): pass
    def close(self): pass


class _Model:
    def predict(self, frame): return {}
    def reset(self): pass


def _presence():
    _cfg()
    _quiet_state()
    p = presence.Presence(lambda: None, model=_Model(), stream_factory=_Stream)
    p.heard = []
    p.on_utterance, p.keep_all = p.heard.append, lambda: True
    p.start()
    return p


def _push(p, level, n):
    for _ in range(n):
        p._on_audio(np.full(presence.BLOCK, level, "float32"), 0, None, None)


def _talking(p):
    _push(p, 0.0, 6)
    _push(p, 0.3, 6)


def test_an_error_in_the_audio_callback_says_the_sentence_is_lost():
    p = _presence()
    _talking(p)
    def boom(_level):
        raise RuntimeError("boom")
    p.on_level = boom
    log = _log(lambda: _push(p, 0.3, 1))
    assert log.count("énoncé abandonné : erreur audio") == 1, log
    p.on_level = None
    p.release()


def test_every_reason_the_listener_gives_up_for():
    p = _presence()
    _talking(p)
    assert "micro relâché" in _log(p.release)
    assert "énoncé" not in _log(p.release)            # nothing under way, nothing said

    p = _presence()
    _talking(p)
    p.keep_all = lambda: False
    assert "écoute coupée" in _log(lambda: _push(p, 0.3, 3))

    p = _presence()
    assert "trop court" in _log(lambda: (_push(p, 0.0, 6), _push(p, 0.3, 2), _push(p, 0.0, 40)))
    assert not p.heard

    p = _presence()
    log = _log(lambda: (_push(p, 0.0, 6), _push(p, 0.3, presence.TAIL_MAX * 13 + 40)))
    assert log.count("sans pause") == 1, log


def test_a_dictation_drops_the_sentence_and_says_it_once():
    p = _presence()
    c = companion.Companion(p, type("B", (), {"set_level": lambda s, x: None})())
    STATE.recording = True
    log = _log(lambda: (_talking(p), _push(p, 0.3, 40)))
    assert log.count("énoncé abandonné : dictée en cours") == 1, log
    STATE.recording = False
    assert c and not p.heard
    p.release()


def test_an_unfinished_turn_still_ends_after_the_cap():
    """rearm() restarted the silence count, so TALK_TURN_MAX_SILENCE_MS never came."""
    _cfg()
    real = turn_detector.ready_detector
    turn_detector.ready_detector = lambda: type("D", (), {"probability": lambda *a: 0.01})()
    vad = VoiceActivityDetector(presence.RATE)
    try:
        quiet, loud = np.zeros(presence.BLOCK, "float32"), np.full(presence.BLOCK, 0.3, "float32")
        for block in [quiet] * 6 + [loud] * 6:
            vad.feed(block)
        with contextlib.redirect_stdout(io.StringIO()):
            for n in range(1, 200):
                vad.feed(quiet)
                if vad.ended and turn_detector.turn_complete(vad, lambda: quiet, presence.RATE):
                    break
    finally:
        turn_detector.ready_detector = real
    assert n * 0.08 <= config_module.CFG.TALK_TURN_MAX_SILENCE_MS / 1000 + 1.0, n * 0.08


def test_the_name_is_transcribed_with_a_short_window():
    seen = []
    real = WhisperCppBackend.__init__
    def init(self, *a, **k):
        seen.append(k.get("audio_ctx"))
        real(self, *a, **k)
    WhisperCppBackend.__init__, run = init, WhisperCppBackend.transcribe
    WhisperCppBackend.transcribe = lambda self, *a: ""
    try:
        _cfg()
        for seconds in (1, 20, 40):
            companion._transcribe_locally(np.zeros(16000 * seconds, "float32"))
    finally:
        WhisperCppBackend.__init__, WhisperCppBackend.transcribe = real, run
    assert seen == [512, 1128, 1500], seen
    cmd = WhisperCppBackend(model="base", audio_ctx=512)._build_cmd("w", Path("m"), "a", "o", "fr")
    assert cmd[cmd.index("-ac") + 1] == "512"
    assert "-ac" not in WhisperCppBackend(model="base")._build_cmd("w", Path("m"), "a", "o", "fr")


def test_the_name_is_confirmed_on_the_whole_window():
    """The short window only speeds up the first pass: it must not decide the wake alone."""
    seen = []
    real = WhisperCppBackend.transcribe
    def transcribe(self, *a):
        seen.append(self._audio_ctx)
        return "Loki"
    WhisperCppBackend.transcribe = transcribe
    try:
        _cfg()
        _quiet_state()
        companion._transcribe_locally(BLOCKS[0])
    finally:
        WhisperCppBackend.transcribe = real
    assert seen == [512, 0], seen


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
