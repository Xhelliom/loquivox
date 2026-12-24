"""Local transcription keeps everything past whisper's 30 s window, short utterances
are asked for as before, and no timestamp reaches the text.

    python tests/test_whispercpp_long.py

The first part needs nothing. The second runs the real engine on synthetic French
(Piper) and is skipped, saying so, without whisper-cli, ggml-base.bin or a voice.
"""
from __future__ import annotations

from pathlib import Path

REAL_HOME = Path.home()
import _hermetic  # noqa: F401,E402  (first: isolates HOME)

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from loquivox.transcription import whispercpp_backend as wc  # noqa: E402
from loquivox.transcription.util import to_mono_16k  # noqa: E402

STAMP = re.compile(r"\d\d:\d\d|-->|<\|")
TEXT = (
    "La réunion commence lundi matin dans la grande salle du deuxième étage.",
    "Marie présentera le budget prévu pour le prochain trimestre.",
    "Nous devons choisir un nouveau fournisseur avant la fin du mois.",
    "Le jardinier a planté trois cerisiers près de la vieille fontaine.",
    "Paul enverra le compte rendu à toute l'équipe vendredi soir.",
    "La livraison des ordinateurs a pris deux semaines de retard.",
    "Il faudra réserver les billets de train pour le congrès de Lyon.",
    "Les enfants ont construit une cabane au fond de la forêt.",
    "Le serveur principal sera arrêté dimanche pour une mise à jour.",
    "Chacun doit relire le contrat et noter ses remarques.",
    "La boulangerie du village ferme le mercredi après-midi.",
    "Sophie prépare une formation sur la sécurité des données.",
    "Nous reparlerons du calendrier à la prochaine séance.",
    "Le musée expose des peintures venues de plusieurs pays.",
    "Merci à tous pour votre attention et à bientôt.",
)


def words(text: str) -> list:
    return re.findall(r"\w+", text.lower())


def asked(seconds: float, segments: list) -> tuple:
    """(command, text) of one transcribe() call whose engine answers ``segments``."""
    seen = []

    def fake(cmd, **_):
        seen.append(cmd)
        Path(cmd[cmd.index("-of") + 1] + ".json").write_text(json.dumps(
            {"transcription": [{"timestamps": {"from": "00:00:00,000", "to": "00:00:05,000"},
                                "text": t} for t in segments]}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    backend = wc.WhisperCppBackend(model=__file__ + ".bin")
    backend._binary = lambda: "whisper-cli"
    backend._model_path = lambda: Path(__file__)
    real, wc.subprocess.run = wc.subprocess.run, fake
    try:
        text = backend.transcribe(np.zeros(int(seconds * 16000), "float32"), 16000, "fr")
    finally:
        wc.subprocess.run = real
    return seen[0], text


def check_command() -> None:
    cmd, text = asked(31, [" Bonjour à tous,", " [BLANK_AUDIO]", " on commence aujourd'", "hui."])
    assert "-nt" not in cmd, "past 30 s, -nt loses whole stretches"
    assert text == "Bonjour à tous, on commence aujourd'hui.", text
    assert not STAMP.search(text), text
    for seconds in (1, 30):
        cmd, text = asked(seconds, [" Bonjour."])
        assert "-nt" in cmd and text == "Bonjour.", (seconds, cmd, text)


def speech(voice_path: Path) -> np.ndarray:
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(str(voice_path))
    # no noise: the same audio every run. Unhurried, 2 s of thought between
    # sentences, like a long dictation — the old -nt call kept 36 % of it.
    steady = SynthesisConfig(length_scale=1.15, noise_scale=0.0, noise_w_scale=0.0)
    out = []
    for sentence in TEXT:
        chunks = list(voice.synthesize(sentence, steady))
        pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, np.int16) for c in chunks])
        out += [to_mono_16k(pcm.astype("float32") / 32768, chunks[0].sample_rate),
                np.zeros(32000, "float32")]
    return np.concatenate(out)


def check_engine() -> None:
    model = REAL_HOME / ".local/share/loquivox/models/ggml-base.bin"
    voice = REAL_HOME / ".cache/loquivox/piper/fr_FR-siwis-medium.onnx"
    missing = [str(p) for p in (model, voice) if not p.is_file()]
    if wc.WhisperCppBackend._binary() is None:
        missing.append("whisper-cli (or $LOQUIVOX_WHISPER_CLI)")
    try:
        import piper  # noqa: F401
    except ImportError:
        missing.append("piper")
    if missing:
        print(f"real engine skipped, missing: {', '.join(missing)}")
        return
    audio = speech(voice)
    assert len(audio) > 45 * 16000
    text = wc.WhisperCppBackend(model=str(model), n_threads=os.cpu_count() // 4 or 4
                                ).transcribe(audio, 16000, "fr") or ""
    said, got = words(" ".join(TEXT)), words(text)
    # words said that come back, in order (longest common subsequence)
    row = [0] * (len(got) + 1)
    for s in said:
        prev = 0
        for j, g in enumerate(got, 1):
            prev, row[j] = row[j], prev + 1 if s == g else max(row[j], row[j - 1])
    kept = row[-1] / len(said)
    print(f"real engine: {len(audio) / 16000:.0f} s, {kept:.0%} of {len(said)} words kept")
    assert kept > 0.85, f"only {kept:.0%} of the words came back: {text}"
    assert not STAMP.search(text), text


if __name__ == "__main__":
    check_engine()   # first: on the old code, show what is lost
    check_command()
    print("OK")
