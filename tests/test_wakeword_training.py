"""
The wake-word training script (``scripts/wakeword/``): phrases, voice split,
detection counting, the report, and — when trained models are on this machine —
that Loquivox's own listener loads each of them.

    python tests/test_wakeword_training.py

No network, no GPU, no torch.
"""
from __future__ import annotations

import os
from pathlib import Path

REAL_HOME = Path.home()
MODELS = Path(os.environ.get("LOQUIVOX_WAKE_MODELS", REAL_HOME / ".local/share/loquivox/wake"))
import _hermetic  # noqa: F401,E402

import sys  # noqa: E402

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts" / "wakeword"))

import wakelib  # noqa: E402

NAMES = ("Alyx", "Orion", "Zéphyr", "Véga", "Loqui", "Loquivox")


def test_a_name_gives_the_phrase_and_the_file_name():
    assert wakelib.phrase("Orion") == "Hé Orion"
    assert [wakelib.slug(n) for n in NAMES] == [
        "he_alyx", "he_orion", "he_zephyr", "he_vega", "he_loqui", "he_loquivox"]


def test_confusables_never_contain_the_phrase_itself():
    for name in NAMES:
        near = wakelib.confusables(name)
        assert len(near) > 20 and wakelib.phrase(name) not in near
    assert "Hé Zéphyr" in wakelib.confusables("Orion")
    # "Hé Loqui" is the start of "Hé Loquivox": the same address, not a negative
    assert "Hé Loquivox" not in wakelib.confusables("Loqui")
    assert "Hé Loqui" not in wakelib.confusables("Loquivox")


def test_held_out_voices_are_never_trained_on():
    voices = [f"v{i}" for i in range(30)]
    train, held = wakelib.split_voices(voices)
    assert set(train) | set(held) == set(voices) and not set(train) & set(held)
    assert 5 <= len(held) <= 10
    assert (train, held) == wakelib.split_voices(list(reversed(voices)))   # stable
    assert len(wakelib.split_voices(["only"])[1]) == 0
    assert len(wakelib.split_voices(["a", "b"])[1]) == 1


def test_one_detection_per_refractory_period():
    scores = np.zeros(200)
    scores[[10, 11, 12, 30, 100]] = 0.9      # 80 ms frames; Presence waits 2 s = 25
    assert wakelib.count_detections(scores, 0.5) == 2
    assert wakelib.count_detections(scores, 0.95) == 0


def test_calibration_has_no_ceiling():
    logits = np.full(1000, -5.0)
    logits[[100, 500, 900]] = 9.0, 12.0, 3.0
    assert wakelib.calibrate(logits, allowed=1) == 9.25   # only the 12.0 may still wake
    assert wakelib.calibrate(logits, allowed=3) == 0.0    # Loquivox's own 0.5 already holds


def test_an_api_error_fits_on_one_line():
    error = 'HTTP 401: {"detail": {"message": "missing the permission text_to_speech", "status": "x"}}'
    assert wakelib.reason(error) == "HTTP 401 : missing the permission text_to_speech"
    cut = 'HTTP 429: {"error": {"message": "You exceeded your quota, see'
    assert wakelib.reason(cut) == "HTTP 429 : You exceeded your quota, see"
    assert wakelib.reason("<urlopen error\n timed out>") == "<urlopen error timed out>"


def test_the_report_says_what_was_measured_and_on_what():
    results = {"Orion": {"clips": {"piper": 100, "openai": 20}, "misses": 3, "positives": 100,
                         "misses_noisy": 9, "fa_fr": 2, "hours_fr": 8.0, "fa_en": 1,
                         "hours_en": 11.0, "confused": 4, "confusables": 200}}
    text = wakelib.report(results, costs={"openai": "0,03 $"}, notes=["ElevenLabs : refusé"])
    for expected in ("Hé Orion", "synthèse", "3,0 %", "9,0 %", "0,25", "0,09", "ElevenLabs : refusé",
                     "0,03 $", "CC-BY-NC-SA", "Piper", "OpenAI", "Gemini", "MLS"):
        assert expected in text, expected
    assert "Aucune : Hé Orion" in text                     # 3 % and 9 %, 0,25 and 0,09/h
    results["Orion"].update(misses_noisy=30, fa_en=11)
    assert "- Hé Orion : ratés en bruit 30,0 %, faux réveils anglais et musique 1,00/h" in \
        wakelib.report(results, costs={}, notes=[])
    unused = "aucun audio ElevenLabs"
    assert unused in text
    results["Orion"]["clips"]["elevenlabs"] = 8
    assert unused not in wakelib.report(results, costs={}, notes=[])


def test_loquivox_loads_every_trained_model():
    paths = [MODELS / f"{wakelib.slug(n)}.onnx" for n in NAMES]
    if not any(p.exists() for p in paths):
        print(f"   SKIP: no trained model in {MODELS}")
        return
    from loquivox.services import presence
    for path in paths:
        assert path.exists(), path
        assert presence.wake_problem(str(path)) == ""
        p = presence.Presence(lambda: None, wake_model=str(path))
        p._model = p._load_model()
        scores = p._model.predict(np.zeros(presence.BLOCK, np.int16))
        assert list(scores) == [path.stem] and scores[path.stem] < presence.WAKE_THRESHOLD


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"✓ {name}")
