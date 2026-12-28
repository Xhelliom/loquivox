"""
What whisper really makes of the fictional meetings: their text is spoken by
local Piper voices (two tracks, 30 or 60 minutes long, room noise added), cut and
transcribed by the meeting's own code, faster than real time.

    <venv>/bin/python tests/bench_meeting_whisper.py --case appli --out appli.md \\
        [--snr 12] [--model base] [--parts 3]

Not a self-check. No microphone, no sound server, no network: the sound only
exists in memory. ``--out`` is a transcript.md, to be given to
``bench_meeting_notes.py --transcripts``. The voices come from
~/.local/share/loquivox-wakeword/voices (scripts/wakeword/), never downloaded.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from loquivox.services import meeting_transcribe as mt  # noqa: E402
from loquivox.transcription.whispercpp_backend import WhisperCppBackend  # noqa: E402

CASES = ROOT / "tests" / "meeting_cases"
VOICES = Path.home() / ".local/share/loquivox-wakeword/voices"
RATE = mt.RATE
ME = ("tom-medium", None)
OTHERS = (("upmc-medium", 0), ("upmc-medium", 1), ("siwis-medium", None), ("gilles-low", None))
STARTED = time.mktime((2026, 12, 28, 10, 0, 0, 0, 0, -1))


def words(text: str) -> list:
    return re.findall(r"\w+", text.lower())


def errors(ref: list, got: list) -> int:
    row = list(range(len(got) + 1))
    for i, x in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(got, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def speak(lines: list, minutes: int) -> list:
    """(track, start in seconds, int16 at 16 kHz), spread over ``minutes``."""
    from piper import PiperVoice, SynthesisConfig
    from scipy.signal import resample_poly
    loaded: dict = {}
    clips, turn = [], 0
    for track, text in lines:
        if track == "others":
            turn += 1
        name, speaker = ME if track == "me" else OTHERS[turn % len(OTHERS)]
        voice = loaded.get(name) or loaded.setdefault(
            name, PiperVoice.load(VOICES / f"fr_FR-{name}.onnx"))
        chunks = list(voice.synthesize(text, SynthesisConfig(speaker_id=speaker)))
        x = np.concatenate([c.audio_float_array for c in chunks])
        rate = chunks[0].sample_rate
        clips.append((track, resample_poly(x, RATE, rate) if rate != RATE else x))
    spoken = sum(len(x) for _, x in clips) / RATE
    pause = max(0.3, (minutes * 60 - spoken) / len(clips))
    at, out = 1.0, []
    for track, x in clips:
        out.append((track, at, x))
        at += len(x) / RATE + pause
    print(f"{len(clips)} turns, {spoken / 60:.1f} min of speech in {at / 60:.1f} min", flush=True)
    return out


def write(clips: list, snr: float, path: Path, model: str) -> mt.MeetingTranscriber:
    """The meeting's own cutting and transcription, sentence after sentence."""
    rng = np.random.default_rng(0)
    path.unlink(missing_ok=True)
    backend = WhisperCppBackend(model, n_threads=4, private=True)
    assert backend.is_model_downloaded(), model     # never fetched here
    t = mt.MeetingTranscriber(path, backend, "fr", started=STARTED)
    for track, at, x in clips:
        x = np.concatenate([x, np.zeros(int(1.2 * RATE), np.float32)])
        level = float(np.sqrt(np.mean(x ** 2))) / 10 ** (snr / 20)
        x = np.clip(x + rng.standard_normal(len(x)) * level, -1, 1)
        t.feed(track, at, (x * 32767).astype(np.int16))
        t.flush()
        while t.backlog():      # live, a sentence is transcribed before the next one ends
            time.sleep(0.02)
    t.close()
    return t


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--case", default="appli")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--snr", type=float, default=12.0, help="dB between voice and noise")
    ap.add_argument("--model", default="base", help="base, small, or a ggml file")
    ap.add_argument("--parts", type=int, default=3, help="stretches transcribed side by side")
    ap.add_argument("--first", type=int, help="only the first N turns")
    a = ap.parse_args()
    minutes = tomllib.loads((CASES / "attendu.toml").read_text())[a.case]["minutes"]
    lines = [("me" if m[1] == "MOI" else "others", m[2]) for raw in
             (CASES / f"{a.case}.txt").read_text().splitlines()
             if (m := re.match(r"(MOI|AUTRES)\s*:\s*(.+)", raw.strip()))]
    if a.first:
        minutes, lines = minutes * a.first // len(lines) + 1, lines[:a.first]
    clips = speak(lines, minutes)
    began = time.monotonic()
    size = -(-len(clips) // a.parts)
    stretches = [clips[i:i + size] for i in range(0, len(clips), size)]
    paths = [a.out.with_suffix(f".{i}") for i in range(len(stretches))]
    with ThreadPoolExecutor(a.parts) as pool:
        done = list(pool.map(lambda s, p: write(s, a.snr, p, a.model), stretches, paths))
    text = "".join(p.read_text() for p in paths)
    for p in paths:
        p.unlink()
    a.out.write_text(text)
    ref = [w for _, line in lines for w in words(line)]
    got = [w for line in text.splitlines() for w in words(line.split(" · ", 2)[2])]
    print(f"{a.case} ({Path(a.model).stem}): {len(ref)} words said, {len(got)} written, "
          f"{errors(ref, got) / len(ref):.0%} wrong, {sum(t.failed for t in done)} failures, "
          f"{time.monotonic() - began:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
