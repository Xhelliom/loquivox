# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow", "numpy", "sherpa-onnx"]
# ///
"""
Telling "the others" apart, locally: sherpa-onnx diarization (pyannote
segmentation 3.0 + a speaker embedding) on a conversation glued together from
public-domain French readers (MLS = LibriVox). No microphone. Not a self-check.

    uv run tests/bench_meeting_speakers.py --parquet mls-dev.parquet \
        --segmentation sherpa-onnx-pyannote-segmentation-3-0/model.onnx \
        --embedding wespeaker_en_voxceleb_resnet34_LM.onnx

Models: github.com/k2-fsa/sherpa-onnx releases ``speaker-segmentation-models``
and ``speaker-recongition-models`` (sic). The excerpt is much easier than a real
call: clean, one voice at a time, no overlap.
"""
from __future__ import annotations

import argparse
import itertools
import subprocess
import time

import numpy as np
import pyarrow.parquet as pq
import sherpa_onnx

RATE = 16000


def conversation(parquet: str, speakers: int, seconds: float):
    """(audio, [(start, end, speaker)]): clips of ``speakers`` readers in turn."""
    rows = pq.read_table(parquet, columns=["audio", "speaker_id", "id"]).to_pylist()
    by: dict[str, list] = {}
    for row in sorted(rows, key=lambda r: r["id"]):
        by.setdefault(row["speaker_id"], []).append(row)
    chosen = sorted(by)[:speakers]
    audio, truth, at, rank = [], [], 0.0, 0
    while at < seconds:
        for who, speaker in enumerate(chosen):
            pcm = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1",
                 "-ar", str(RATE), "pipe:1"], input=by[speaker][rank]["audio"]["bytes"],
                capture_output=True, check=True).stdout
            clip = np.frombuffer(pcm, dtype=np.float32)[:8 * RATE]   # a meeting-like turn
            audio += [clip, np.zeros(RATE // 2, dtype=np.float32)]
            truth.append((at, at + len(clip) / RATE, who))
            at += len(clip) / RATE + 0.5
        rank += 1
    return np.concatenate(audio), truth


def error(truth, found, total: float) -> tuple[float, float]:
    """(missed, wrong voice) as shares of the reference speech (10 ms frames,
    best one-to-one mapping). The reference holds each clip whole, its pauses
    included, so "missed" is overstated."""
    ref = np.full(int(total * 100) + 1, -1)
    hyp = ref.copy()
    for start, end, who in truth:
        ref[int(start * 100):int(end * 100)] = who
    for start, end, who in found:
        hyp[int(start * 100):int(end * 100)] = who
    speech = ref >= 0
    names = sorted({w for _, _, w in found})
    people = sorted({w for _, _, w in truth})
    names += [-2] * max(0, len(people) - len(names))
    best = max(sum(np.sum((ref == p) & (hyp == n)) for p, n in zip(people, perm))
               for perm in itertools.permutations(names, len(people)))
    missed = np.sum(speech & (hyp < 0))
    return missed / speech.sum(), (speech.sum() - missed - best) / speech.sum()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", required=True)
    ap.add_argument("--segmentation", required=True)
    ap.add_argument("--embedding", required=True)
    ap.add_argument("--seconds", type=float, default=90.0)
    ap.add_argument("--threads", type=int, default=4)
    args = ap.parse_args()
    print("| speakers | told the count | found | missed | wrong voice | wall s | audio s |")
    print("|" + "---|" * 7)
    for people in (2, 4):
        audio, truth = conversation(args.parquet, people, args.seconds)
        for known in (True, False):
            config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
                segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                    pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                        model=args.segmentation), num_threads=args.threads),
                embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=args.embedding, num_threads=args.threads),
                clustering=sherpa_onnx.FastClusteringConfig(
                    num_clusters=people if known else -1, threshold=0.5))
            diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
            start = time.monotonic()
            found = [(s.start, s.end, s.speaker)
                     for s in diarizer.process(audio).sort_by_start_time()]
            wall = time.monotonic() - start
            total = len(audio) / RATE
            missed, wrong = error(truth, found, total)
            print(f"| {people} | {'yes' if known else 'no'} | {len({f[2] for f in found})} "
                  f"| {missed:.1%} | {wrong:.1%} | {wall:.1f} | {total:.0f} |",
                  flush=True)


if __name__ == "__main__":
    main()
