"""
[companion] name_anywhere: the name heard anywhere in a sentence wakes the companion.

No microphone, no whisper, no cloud: transcriptions are injected.

    python tests/test_name_anywhere.py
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
from loquivox.services import presence  # noqa: E402
from loquivox.state import STATE  # noqa: E402
from test_presence import _Model, _speak, _Stream  # noqa: E402

BLOCKS = [np.zeros(presence.BLOCK, "float32")]


def _cfg(**kw):
    config_module.CFG = dataclasses.replace(config_module.CFG, **kw)


def test_the_option_is_off_by_default_and_read_from_toml():
    assert config_module.Config().COMPANION_NAME_ANYWHERE is False
    path = Path(_hermetic.HOME) / ".config" / "loquivox" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[companion]\nname_anywhere = true\n")
    try:
        assert config_module._build_config().COMPANION_NAME_ANYWHERE is True
    finally:
        path.unlink()


def test_the_name_is_matched_with_tolerance_anywhere_in_the_sentence():
    for text in ("Rappelle-moi ça demain, Loquivox.", "Loquivox, quelle heure est-il ?",
                 "Dis loquivox, tu m'entends.", "D'Loquivox, sur mon temps.", "Loki Vox, tu es là",
                 "Ajoute ça à la liste \"Loquivox\" s'il te plaît.", "et Lokivox", "Merci Loquivoxe",
                 "Diloquivox, tu m'entends."):
        assert companion.heard_name(text), text
    for text in ("", "Rappelle-moi ça demain", "L'eau qui vole retombe toujours.",
                 "L'eau qui va le retomber", "Lo qui va le retourne", "Il est plutôt loquace",
                 "La boîte vocale est pleine", "Le kiwi et la voix", "Lucky Luke tire vite",
                 "Le Coquivox claire"):
        assert not companion.heard_name(text), text


def test_the_names_are_a_setting_and_an_empty_or_invalid_list_means_loquivox():
    assert config_module.Config().COMPANION_NAMES == ("Loquivox",)
    path = Path(_hermetic.HOME) / ".config" / "loquivox" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        for toml, want in (('[" Toto ", "Alex", "Toto"]', ("Toto", "Alex")),
                           ('["Zéphyr", "", "42", 7]', ("Zéphyr",)),
                           ("[]", ("Loquivox",)), ('["  ", "!!"]', ("Loquivox",)),
                           ('"Toto"', ("Loquivox",)), ("3", ("Loquivox",))):
            path.write_text(f"[companion]\nnames = {toml}\n")
            assert config_module._build_config().COMPANION_NAMES == want, toml
    finally:
        path.unlink()


def test_each_configured_name_wakes_at_any_position_and_no_other():
    _cfg(COMPANION_NAMES=("Toto", "Alex", "Hé Zéphyr"))
    try:
        for name in ("Toto", "Alex", "Hé Zéphyr"):
            for template in ("{} !", "{}, quelle heure est-il ?", "Note ça {} avant midi.",
                             "Tu en penses quoi, {} ?"):
                assert companion.heard_name(template.format(name)), template.format(name)
        assert not companion.heard_name("Loquivox, quelle heure est-il ?")
        assert not companion.heard_name("Rappelle-moi ça demain")
    finally:
        _cfg(COMPANION_NAMES=("Loquivox",))


def test_the_prompts_follow_the_names():
    from loquivox.transcription.whispercpp_backend import WhisperCppBackend
    prompts = []
    real = WhisperCppBackend.transcribe
    WhisperCppBackend.transcribe = (lambda self, a, sr, lang:
                                    prompts.append(self._prompt) or "Alex.")
    try:
        _cfg(COMPANION_NAME_ANYWHERE=True, VOCABULARY="", COMPANION_NAMES=("Toto", "Alex"))
        companion._transcribe_locally(BLOCKS[0])
    finally:
        WhisperCppBackend.transcribe = real
        _cfg(COMPANION_NAME_ANYWHERE=False, COMPANION_NAMES=("Loquivox",))
    assert len(prompts) == 2 and all("Toto" in p and "Alex" in p and "Loquivox" not in p
                                     for p in prompts), prompts


def _listening(always: bool):
    heard = []
    _Stream.opened = []
    p = presence.Presence(lambda: None, stream_factory=_Stream, model=_Model())
    p.on_utterance, p.keep_all = heard.append, lambda: always
    p.start()
    return p, _Stream.opened[-1], heard


def test_every_utterance_is_handed_over_only_while_the_option_is_on():
    p, s, heard = _listening(False)
    _speak(s); time.sleep(0.1)
    assert not heard and p._utt == []            # off: nothing buffered, nothing handed
    p.stop()
    p, s, heard = _listening(True)
    _speak(s); time.sleep(0.2)
    _speak(s); time.sleep(0.2)
    assert len(heard) == 2, heard                # no window needed, one per sentence
    window = []
    p.open_follow_up(10, window.append)          # the follow-up window has priority
    _speak(s); time.sleep(0.2)
    assert len(window) == 1 and len(heard) == 2
    p.stop()


def test_nothing_buffered_survives_a_release_or_a_drop_and_an_endless_voice_is_capped():
    p, s, heard = _listening(True)
    for _ in range(5): s.push(0.0)
    for _ in range(6): s.push(0.3)
    assert p._utt
    p.release()
    assert p._utt == []
    p.resume(); s = _Stream.opened[-1]
    for _ in range(5): s.push(0.0)
    for _ in range(6): s.push(0.3)
    p.drop_utterance()
    assert p._utt == [] and not p._vad.speech_started
    for _ in range(5): s.push(0.0)
    for _ in range(presence.TAIL_MAX * presence.RATE // presence.BLOCK + 50): s.push(0.3)
    assert len(p._utt) <= presence.TAIL_MAX * presence.RATE // presence.BLOCK
    p.stop()


class _FPresence:
    listening = True
    def __init__(self): self.kept, self.dropped = None, 0
    def release(self): pass
    def resume(self): pass
    def start(self): pass
    def take_tail(self): return []
    def open_follow_up(self, sec, cb): pass
    def keep_tail(self, blocks): self.kept = blocks
    def drop_utterance(self, why=""): self.dropped += 1


class _FBubble:
    def set_state(self, s): pass
    def set_level(self, x): pass
    def restyle(self): pass


def _companion(said, busy=False):
    _cfg(COMPANION_NAME_ANYWHERE=True, COMPANION_FOLLOW_UP_JUDGE=False)
    STATE.presence_mode, STATE.recording = "active", False
    STATE.talk_active = STATE.companion_session = False
    transcribed, woke = [], []
    c = companion.Companion(_FPresence(), _FBubble(), look=lambda s: None,
                            converse=lambda s, prefix=(): None,
                            transcribe=lambda audio: (transcribed.append(1), said)[1],
                            mic_busy=lambda: busy)
    c.wake = lambda force=False, cause="wake_word": woke.append(cause)
    return c, woke, transcribed


def _hear(c, method="_name_heard"):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        getattr(c, method)(list(BLOCKS))
    return out.getvalue()


def test_the_name_wakes_with_the_whole_sentence_and_the_journal_never_quotes():
    c, woke, _t = _companion("Rappelle-moi ça demain, Loquivox.")
    log = _hear(c)
    assert woke == ["name"] and len(c.presence.kept) == 1, (woke, log)
    assert "demain" not in log.lower() and "rappel" not in log.lower()
    c, woke, _t = _companion("Je vais déjeuner avec Paul.")
    log = _hear(c)
    assert "nom non entendu" in log and "paul" not in log.lower(), log
    assert woke == [] and c.presence.kept is None


def test_nothing_is_transcribed_when_it_must_not_listen():
    for flag in ("recording", "talk_active", "companion_session"):
        c, woke, transcribed = _companion("Loquivox !")
        setattr(STATE, flag, True)
        _hear(c)
        setattr(STATE, flag, False)
        assert not transcribed and not woke, flag
    c, woke, transcribed = _companion("Loquivox !", busy=True)    # a call is on the mic
    _hear(c)
    assert not transcribed and not woke
    c, woke, transcribed = _companion("Loquivox !")
    _cfg(COMPANION_NAME_ANYWHERE=False)                           # unticked meanwhile
    _hear(c)
    assert not transcribed and not woke


def test_a_dictation_that_says_the_name_never_wakes_the_companion():
    c, _woke, _t = _companion("x")
    STATE.recording = True
    c._mic_level(0.4)
    STATE.recording = False
    assert c.presence.dropped == 1
    _cfg(COMPANION_NAME_ANYWHERE=False)
    STATE.recording = True
    c._mic_level(0.4)                          # option off: the mic behaves as before
    STATE.recording = False
    assert c.presence.dropped == 1


def test_in_the_follow_up_window_the_name_needs_no_judge():
    c, woke, _t = _companion("Loquivox, et pour demain ?")
    log = _hear(c, "_follow_up")
    assert woke == ["name"] and "demain" not in log, (woke, log)
    c, woke, _t = _companion("Loquivox, et pour demain ?")
    _cfg(COMPANION_NAME_ANYWHERE=False)
    _hear(c, "_follow_up")
    assert woke == []                          # off: the follow-up behaves as before


def test_the_transcription_is_whisper_cpp_with_the_name_in_the_prompt():
    from loquivox.transcription.whispercpp_backend import WhisperCppBackend
    prompts = []
    real = WhisperCppBackend.transcribe
    WhisperCppBackend.transcribe = lambda self, a, sr, lang: prompts.append(self._prompt) or "ok"
    try:
        for on in (True, False):
            _cfg(COMPANION_NAME_ANYWHERE=on, BACKEND="groq", VOCABULARY="git")
            assert companion._transcribe_locally(BLOCKS[0]) == "ok"
    finally:
        WhisperCppBackend.transcribe = real
        _cfg(BACKEND="groq", VOCABULARY="", COMPANION_NAME_ANYWHERE=False)
    assert "Loquivox" in prompts[0] and "git" in prompts[0] and prompts[1] == "git", prompts


def test_a_name_only_one_prompt_hears_is_not_a_name():
    from loquivox.transcription.whispercpp_backend import WhisperCppBackend
    real = WhisperCppBackend.transcribe
    answers = {companion._name_prompts()[0]: "Loquivox, comment vas-tu ?",
               companion._name_prompts()[1]: "Un lot qui vaut le coup."}
    WhisperCppBackend.transcribe = lambda self, a, sr, lang: answers[self._prompt]
    try:
        _cfg(COMPANION_NAME_ANYWHERE=True, VOCABULARY="")
        assert not companion.heard_name(companion._transcribe_locally(BLOCKS[0]))   # recited
        answers[companion._name_prompts()[1]] = "Loquivox."
        assert companion.heard_name(companion._transcribe_locally(BLOCKS[0]))
    finally:
        WhisperCppBackend.transcribe = real
        _cfg(COMPANION_NAME_ANYWHERE=False)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"✓ {name}")
