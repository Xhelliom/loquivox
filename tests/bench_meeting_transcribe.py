# /// script
# requires-python = ">=3.11"
# dependencies = ["pyarrow", "numpy"]
# ///
"""
Local transcription over a meeting's length: whisper.cpp speed, load and French
word error rate. Not a self-check: it takes minutes. No microphone, no network —
it reads public-domain French speech (MLS French = LibriVox, CC BY 4.0).

    uv run tests/bench_meeting_transcribe.py \
        --parquet ~/.local/share/loquivox-wakeword/mls-dev.parquet \
        --cli <venv>/lib/loquivox/whisper-cli \
        --model ~/.local/share/loquivox/models/ggml-base.bin --model ggml-small.bin

``whole``: one call on the whole excerpt, with ``-nt`` (what ``WhisperCppBackend``
did until 24/12/2026; it now keeps ``-nt`` for 30 s of audio or less);
``whole-ts``: the same with timestamps, as it does past 30 s (notes at the end). ``clips``: one call
per utterance (notes as the meeting goes), model reloaded each time, as
``WhisperCppBackend`` does today.
"""
from __future__ import annotations

import argparse
import os
import re
import resource
import subprocess
import tempfile
import time
import wave

import numpy as np
import pyarrow.parquet as pq

RATE = 16000
_cpu_seen = 0.0


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower().replace("’", "'"))


def wer(ref: list[str], hyp: list[str]) -> float:
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1] / max(1, len(ref))


def save(path: str, audio: np.ndarray) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(audio.tobytes())


def clips(parquet: str, seconds: float) -> list[tuple[np.ndarray, str]]:
    """Clips from as many speakers in turn as possible, about ``seconds`` in all."""
    table = pq.read_table(parquet, columns=["audio", "transcript", "speaker_id", "id"])
    by_speaker: dict[str, list] = {}
    for row in sorted(table.to_pylist(), key=lambda r: r["id"]):
        by_speaker.setdefault(row["speaker_id"], []).append(row)
    out, total, rank = [], 0.0, 0
    while total < seconds:
        for speaker in sorted(by_speaker):
            row = by_speaker[speaker][rank]
            pcm = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1",
                 "-ar", str(RATE), "pipe:1"],
                input=row["audio"]["bytes"], capture_output=True, check=True).stdout
            audio = np.frombuffer(pcm, dtype=np.int16)
            out.append((audio, row["transcript"]))
            total += len(audio) / RATE
            if total >= seconds:
                break
        rank += 1
    return out


def run(cli: str, model: str, wav: str, threads: int,
        stamps: bool = False) -> tuple[str, float, float, int]:
    """(text, wall s, CPU s, peak RSS KiB) of one whisper-cli call. ``stamps``
    drops ``-nt``: without timestamps a long file loses whole stretches."""
    cmd = [cli, "-m", model, "-f", wav, "-l", "fr", "-t", str(threads), "-np"]
    with tempfile.TemporaryFile() as out:
        start = time.monotonic()
        proc = subprocess.Popen(cmd if stamps else cmd + ["-nt"], stdout=out,
                                stderr=subprocess.DEVNULL)
        peak = 0   # VmHWM, polled: ru_maxrss would inherit this process's own
        while proc.poll() is None:
            try:
                with open(f"/proc/{proc.pid}/status") as f:
                    peak = next((int(line.split()[1]) for line in f
                                 if line.startswith("VmHWM")), peak)
            except OSError:
                pass
            time.sleep(0.05)
        wall = time.monotonic() - start
        if proc.returncode:
            raise SystemExit(f"whisper-cli failed: {proc.returncode}")
        out.seek(0)
        text = re.sub(r"\[[\d:.]+ --> [\d:.]+\]", " ", out.read().decode(errors="replace"))
    now = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = now.ru_utime + now.ru_stime
    global _cpu_seen
    cpu, _cpu_seen = cpu - _cpu_seen, cpu
    return text, wall, cpu, peak


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", required=True)
    ap.add_argument("--cli", required=True)
    ap.add_argument("--model", action="append", required=True)
    ap.add_argument("--threads", type=int, action="append")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--mode", choices=["whole", "whole-ts", "clips", "both"], default="both")
    args = ap.parse_args()

    data = clips(args.parquet, args.seconds)
    global _cpu_seen   # ffmpeg's share is not whisper's
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    _cpu_seen = before.ru_utime + before.ru_stime
    gap = np.zeros(int(0.6 * RATE), dtype=np.int16)
    whole = np.concatenate([x for audio, _ in data for x in (audio, gap)])
    length = len(whole) / RATE
    ref = words(" ".join(text for _, text in data))
    print(f"{len(data)} clips, {length:.0f} s, {len(ref)} words, {os.cpu_count()} CPUs")
    print("| model | threads | mode | wall s | audio/wall | CPU s | CPU s per audio s "
          "| peak MB | WER | load |")
    print("|" + "---|" * 10)
    with tempfile.TemporaryDirectory() as tmp:
        save(os.path.join(tmp, "whole.wav"), whole)
        for i, (audio, _) in enumerate(data):
            save(os.path.join(tmp, f"{i}.wav"), audio)
        for model in args.model:
            for threads in args.threads or [4]:
                for mode in (["whole", "whole-ts", "clips"] if args.mode == "both" else [args.mode]):
                    names = ["whole"] if mode.startswith("whole") else [str(i) for i in range(len(data))]
                    load = os.getloadavg()[0]
                    got = [run(args.cli, model, os.path.join(tmp, f"{n}.wav"), threads,
                               mode == "whole-ts") for n in names]
                    wall = sum(g[1] for g in got)
                    cpu = sum(g[2] for g in got)
                    error = wer(ref, words(" ".join(g[0] for g in got)))
                    print(f"| {os.path.basename(model)} | {threads} | {mode} | {wall:.1f} "
                          f"| {length / wall:.1f}x | {cpu:.0f} | {cpu / length:.2f} "
                          f"| {max(g[3] for g in got) / 1024:.0f} | {error:.1%} "
                          f"| {load:.0f} |", flush=True)


if __name__ == "__main__":
    main()
