# /// script
# dependencies = ["numpy", "scipy", "pyarrow", "soundfile", "evdev", "groq"]
# ///
"""
A meeting of 10 minutes, captured and transcribed as it goes: does the text keep
up? Not a self-check. Two tracks of free French speech (MLS = LibriVox, CC BY
4.0) take turns in real time on virtual PipeWire nodes, in the bubble of
``bench_meeting_audio`` (no sound card, no network: nothing can leave).

    uv run --python /usr/bin/python3 tests/bench_meeting_live.py --parquet mls-dev.parquet \\
        --cli <venv>/lib/loquivox/whisper-cli [--minutes 10] [--model base]

The system Python: uv's own has no ``os.memfd_create``. The model is read from ~/.local/share/loquivox/models, never downloaded.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import resource
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

from bench_meeting_audio import isolate, pactl, props

REPO = Path(__file__).resolve().parents[1]
RATE = 16000


def words(text: str) -> list:
    return re.findall(r"\w+", text.lower())


def errors(ref: list, got: list) -> int:
    row = list(range(len(got) + 1))
    for i, x in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(got, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def build(parquet: str, seconds: float) -> dict:
    """``me.wav`` and ``others.wav``: the speakers answer each other, one after
    the other. Returns the words each one says."""
    import pyarrow.parquet as pq
    import soundfile as sf

    table = pq.read_table(parquet, columns=["audio", "transcript"])
    tracks = {name: np.zeros(int(seconds * RATE), np.float32) for name in ("me", "others")}
    said = {name: [] for name in tracks}
    rng = np.random.default_rng(0)
    at, i, row = 2 * RATE, 0, 0
    while row < table.num_rows:
        audio, rate = sf.read(io.BytesIO(table["audio"][row].as_py()["bytes"]), dtype="float32")
        assert rate == RATE
        if at + len(audio) > len(tracks["me"]) - 2 * RATE:
            break
        who = "others" if i % 3 else "me"   # the others speak twice as much
        tracks[who][at:at + len(audio)] = audio
        said[who] += words(table["transcript"][row].as_py())
        at += len(audio) + int(rng.uniform(0.3, 2.0) * RATE)
        i, row = i + 1, row + 7
    for name, samples in tracks.items():
        with wave.open(f"{name}.wav", "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    return said


def meeting(args: argparse.Namespace) -> None:
    assert os.environ.get("MEETING_BENCH_ISOLATED"), "never outside the isolation"
    home = Path(os.environ["HOME"])
    os.chdir(home)
    (home / ".local/share/loquivox").mkdir(parents=True)
    (home / ".local/share/loquivox/models").symlink_to(os.environ["BENCH_MODELS"])
    (home / ".config/loquivox").mkdir(parents=True)
    (home / ".config/loquivox/config.toml").write_text(
        f'[meeting]\nmodel = "{args.model}"\n[transcription]\nlanguage = "fr"\n')
    for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        os.environ.pop(key, None)
    sys.path.insert(0, str(REPO / "src"))
    from loquivox.services.meeting_transcribe import Meeting

    seconds = args.minutes * 60
    said = build(args.parquet, seconds)
    procs: list = []

    def start(*cmd: str, env: dict | None = None) -> subprocess.Popen:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        return p

    for server in ("pipewire", "wireplumber", "pipewire-pulse"):
        start(server)
        time.sleep(1.5)
    pactl("load-module", "module-null-sink", "sink_name=headset")
    pactl("load-module", "module-null-sink", "sink_name=mic",
          "media.class=Audio/Source/Virtual")
    pactl("set-default-sink", "headset")
    pactl("set-default-source", "mic")
    time.sleep(1)
    session = Meeting()
    session.start()
    time.sleep(1)
    began = time.monotonic()
    start("pw-play", "me.wav", env=props("me-feeder", **{"node.autoconnect": "false"}))
    start("pw-play", "others.wav", env=props("Zen"))
    time.sleep(0.3)
    for port in subprocess.run(["pw-link", "-i"], capture_output=True, text=True).stdout.split():
        if port.startswith("mic:"):
            subprocess.run(["pw-link", "me-feeder:output_MONO", port], check=True)

    usage = lambda: resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu0 = usage().ru_utime + usage().ru_stime
    worst, loads, delays = 0, [], session.transcriber.delays
    while time.monotonic() - began < seconds:
        time.sleep(5)
        worst = max(worst, session.transcriber.backlog())
        loads.append(os.getloadavg()[0])
        if len(loads) % 12 == 0:
            print(f"  {time.monotonic() - began:4.0f} s: {len(delays)} sentences, "
                  f"{session.transcriber.backlog()} waiting, "
                  f"last delay {delays[-1][1] if delays else 0:.1f} s, load {loads[-1]:.0f}",
                  flush=True)
    stopped = time.monotonic()
    session.stop()
    tail = time.monotonic() - stopped
    cpu = usage().ru_utime + usage().ru_stime - cpu0
    for p in reversed(procs):
        p.terminate()

    path = session.folder / "transcript.md"
    lines = path.read_text().splitlines()
    assert all(re.match(r"\d\d:\d\d:\d\d · (moi|autres) · \S", line) for line in lines)
    sound = sum(s for s, _ in delays)
    late = sorted(d for _, d in delays)
    half = len(delays) // 2
    mean = lambda xs: sum(d for _, d in xs) / max(1, len(xs))
    print(f"\n{args.minutes} min, model {args.model}, load {min(loads):.0f}-{max(loads):.0f} "
          f"on {os.cpu_count()} cores")
    print(f"sentences {len(delays)}, not transcribed {session.transcriber.failed}, "
          f"lines {len(lines)}, sound sent {sound:.0f} s of {2 * seconds:.0f} s recorded")
    print(f"delay after the pause: median {late[len(late) // 2]:.1f} s, "
          f"95th {late[int(len(late) * .95)]:.1f} s, max {late[-1]:.1f} s")
    print(f"mean delay, first half {mean(delays[:half]):.1f} s, second {mean(delays[half:]):.1f} s; "
          f"at most {worst} waiting; {tail:.1f} s to finish after the stop")
    print(f"CPU {cpu:.0f} s = {cpu / sound:.2f} per s of speech, "
          f"{cpu / seconds:.1f} cores on average")
    for track, who in (("me", "moi"), ("others", "autres")):
        got = words(" ".join(l.split(" · ", 2)[2] for l in lines if l.split(" · ")[1] == who))
        print(f"{who}: {errors(said[track], got) / len(said[track]):.0%} wrong words "
              f"({len(got)} read, {len(said[track])} said)")
    print(f"transcript mode {path.stat().st_mode & 0o777:o}, "
          f"wav files left in the meeting folder: {len(list(session.folder.glob('*.wav')))}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--parquet", required=True)
    ap.add_argument("--cli", required=True)
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--model", default="base")
    args = ap.parse_args()
    if os.environ.get("MEETING_BENCH_ISOLATED"):
        args.parquet = os.environ["BENCH_PARQUET"]
        meeting(args)
    else:
        os.environ.update(
            LOQUIVOX_WHISPER_CLI=os.path.abspath(args.cli),
            BENCH_PARQUET=os.path.abspath(args.parquet),
            BENCH_MODELS=str(Path.home() / ".local/share/loquivox/models"))
        sys.exit(isolate(__file__))
