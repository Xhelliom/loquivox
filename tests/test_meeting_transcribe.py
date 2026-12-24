"""
Meeting transcription, with a stand-in ``whisper-cli`` that reads the sound it
is given and answers with a marker text:

    python tests/test_meeting_transcribe.py

What it holds: silence is never sent; the lines are timed and owner-only; no
text reaches the log or the session memory and no socket is opened; no sound and
no text is written anywhere else, a kill in mid-sentence included; a missing
model is never downloaded. No capture is ever started: no microphone is opened.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import io
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np

SRC = str(Path(__file__).resolve().parents[1] / "src")
sys.path.insert(0, SRC)

import loquivox.config as config_module  # noqa: E402
from loquivox import diagnostics  # noqa: E402
from loquivox.services import meeting_transcribe as mt  # noqa: E402
from loquivox.transcription import whispercpp_backend as wc  # noqa: E402

RATE = mt.RATE
SECRET = "le budget secret de la réunion"
HOME = Path(os.environ["HOME"])
# Whatever anyone writes "temporarily" lands where the checks look.
(HOME / "tmp").mkdir(exist_ok=True)
os.environ["TMPDIR"], tempfile.tempdir = str(HOME / "tmp"), None

# Answers on stdout like whisper-cli -nt; says how long the sound it read was,
# and logs each call. SLOW: keeps the sound open, to be killed with it.
FAKE = f"""#!{sys.executable}
import os, sys, time, wave
args = sys.argv[1:]
path = args[args.index("-f") + 1]
with wave.open(path) as w:
    seconds = w.getnframes() / w.getframerate()
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(f"{{os.getpid()}} {{seconds:.1f}} {{path}} {{'-oj' in args}}\\n")
if os.environ.get("SLOW"):
    time.sleep(60)
print(" {SECRET}")
"""


def install_fake(model: str = "base") -> Path:
    cli = HOME / "whisper-cli"
    cli.write_text(FAKE)
    cli.chmod(0o755)
    os.environ["LOQUIVOX_WHISPER_CLI"] = str(cli)
    os.environ["FAKE_LOG"] = str(HOME / "calls.log")
    wc.WhisperCppBackend._binary_probed = False
    models = HOME / ".local/share/loquivox/models"
    models.mkdir(parents=True, exist_ok=True)
    (models / f"ggml-{model}.bin").write_bytes(b"model")
    return cli


def calls() -> list:
    log = HOME / "calls.log"
    return [line.split() for line in log.read_text().splitlines()] if log.exists() else []


def tone(seconds: float, level: float = 0.2) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    return (level * 32767 * np.sin(2 * np.pi * 440 * t)).astype(np.int16)


def quiet(seconds: float) -> np.ndarray:
    return np.zeros(int(RATE * seconds), np.int16)


def cut(audio: np.ndarray, chunk: int = 1000) -> list:
    got: list = []
    segmenter = mt.Segmenter(lambda at, samples: got.append((at, len(samples) / RATE)))
    for i in range(0, len(audio), chunk):
        segmenter.feed(i / RATE, audio[i:i + chunk])
    segmenter.flush()
    return got


def check_segmenter() -> None:
    assert cut(quiet(60)) == []
    hum = (np.random.default_rng(0).standard_normal(60 * RATE) * 0.002 * 32768).astype(np.int16)
    assert cut(hum) == [], "a room's noise is not speech"
    assert cut(np.concatenate([quiet(1), tone(0.1), quiet(2)])) == [], "a click"
    got = cut(np.concatenate([quiet(2), tone(3), quiet(2), tone(1), quiet(2)]))
    assert len(got) == 2, got
    assert abs(got[0][0] - 1.7) < 0.1 and 3.9 < got[0][1] < 4.3, got
    assert abs(got[1][0] - 6.7) < 0.1, got
    long = cut(np.concatenate([tone(70), quiet(2)]))
    assert len(long) > 2 and all(s <= mt.MAX_SENTENCE + 0.1 for _, s in long), long
    assert abs(sum(s for _, s in long) - 70.8) < 0.5, "a forced cut loses nothing"
    gap: list = []
    segmenter = mt.Segmenter(lambda at, s: gap.append((at, len(s) / RATE)))
    segmenter.feed(0.0, tone(1))
    segmenter.feed(10.0, tone(1))   # a recorder replaced: two sentences
    segmenter.flush()
    assert [round(at) for at, _ in gap] == [0, 10], gap
    print("sentences cut on pauses; silence, noise and clicks are never sent")


class NoNetwork:
    """Every way out, closed and counted, for this process."""

    def __enter__(self):
        self.tried: list = []
        self.real = socket.socket.connect, socket.socket.sendto, socket.getaddrinfo

        def refuse(*args, **kwargs):
            self.tried.append(args)
            raise OSError("network")

        socket.socket.connect = socket.socket.sendto = socket.getaddrinfo = refuse
        return self

    def __exit__(self, *_exc):
        socket.socket.connect, socket.socket.sendto, socket.getaddrinfo = self.real


def files() -> dict:
    """Every file under HOME, the temporary directory included, with its bytes."""
    return {path: path.read_bytes() for path in HOME.rglob("*") if path.is_file()}


def no_sound_left() -> None:
    left = [p for p, data in files().items() if data[:4] == b"RIFF" or p.suffix == ".wav"]
    assert not left, left


def check_meeting() -> None:
    install_fake()
    before = set(files())
    log = HOME / "loquivox.log"
    printed = io.StringIO()
    with NoNetwork() as net, redirect_stdout(printed), redirect_stderr(printed):
        os.environ["LOQUIVOX_LOG_FILE"] = str(log)
        kept = sys.stdout, sys.stderr
        diagnostics.install_log_file()
        session = mt.Meeting()
        t = session.transcriber
        t.started = time.mktime((2026, 12, 24, 14, 3, 0, 0, 0, -1))
        for i, chunk in enumerate(np.split(np.concatenate([quiet(2), tone(2), quiet(2)]), 60)):
            t.feed("me", i / 10, chunk)
            t.feed("others", i / 10, quiet(0.1))
        for i, chunk in enumerate(np.split(np.concatenate([tone(2), quiet(2)]), 40)):
            t.feed("others", 6 + i / 10, chunk)
        t.close()
        t.feed("me", 20.0, tone(2))   # too late: ignored
        sys.stdout, sys.stderr = kept
    assert net.tried == []
    lines = (session.folder / "transcript.md").read_text().splitlines()
    assert lines == [f"14:03:01 · moi · {SECRET}", f"14:03:05 · autres · {SECRET}"], lines
    assert (session.folder / "transcript.md").stat().st_mode & 0o777 == 0o600
    assert session.folder.stat().st_mode & 0o777 == 0o700
    assert len(calls()) == 2, "silence was sent"
    assert all(path.startswith("/proc/self/fd/") and oj == "False"
               for _, _, path, oj in calls()), calls()
    said = printed.getvalue() + (log.read_text() if log.exists() else "")
    assert SECRET not in said, said
    new = {p: d for p, d in files().items() if p not in before}
    holding = [p for p, d in new.items() if SECRET.encode() in d]
    assert holding == [session.folder / "transcript.md"], holding
    assert not [p for p in new if p.name in ("facts.toml", "memory.toml", "settings.json")], new
    no_sound_left()
    print("timed lines, owner only; no socket, no text in the log or the memory, no sound left")


def check_failures() -> None:
    cli = install_fake()
    out = HOME / "t.md"
    printed = io.StringIO()
    with redirect_stdout(printed):
        cli.write_text(f"#!/bin/sh\necho '{SECRET}' >&2\nexit 3\n")
        t = mt.MeetingTranscriber(out, mt.meeting_backend(), "fr")
        t.feed("me", 0.0, tone(2))
        t.close()
        cli.write_text("#!/bin/sh\necho ' Merci.'\necho ' [BLANK_AUDIO]'\n")
        t2 = mt.MeetingTranscriber(out, mt.meeting_backend(), "fr")
        t2.feed("me", 0.0, tone(2))
        t2.close()
    assert t.failed == 1 and out.read_text() == "" and SECRET not in printed.getvalue()
    print("a failed run says nothing of the words; inventions are dropped")

    install_fake()
    models = HOME / ".local/share/loquivox/models"
    config_module.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    config_module.CONFIG_FILE.write_text('[meeting]\nmodel = "small"\n')
    config_module.reload_config()
    fetched: list = []
    real, wc.download_file = wc.download_file, lambda *a, **k: fetched.append(a)
    try:
        with redirect_stdout(io.StringIO()):
            assert mt.meeting_backend()._model_name == "base"
        (models / "ggml-small.bin").write_bytes(b"model")
        assert mt.meeting_backend()._model_name == "small"
        (models / "ggml-small.bin").unlink()
        (models / "ggml-base.bin").unlink()
        try:
            mt.meeting_backend()
        except RuntimeError:
            pass
        else:
            raise AssertionError("no model, yet a backend")
        try:
            wc.WhisperCppBackend("small", private=True).transcribe(
                tone(1).astype(np.float32) / 32768, RATE, "fr")
        except wc.BackendUnavailable:
            pass
        assert not fetched, fetched
    finally:
        wc.download_file = real
        config_module.CONFIG_FILE.unlink()
        config_module.reload_config()
    print("a model is never downloaded by a meeting")


# A meeting whose engine hangs, to be killed. Run with -c: importing this file
# would give the child another HOME. No capture is started.
CHILD = """
import time, numpy as np
from loquivox.services import meeting_transcribe as mt
session = mt.Meeting()
session.transcriber.feed("me", 0.0, np.full(3 * mt.RATE, 6000, np.int16))
session.transcriber.feed("me", 3.0, np.zeros(2 * mt.RATE, np.int16))
time.sleep(60)
"""


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1][0] != "Z"
    except OSError:
        return False


def check_kill() -> None:
    install_fake()
    (HOME / "calls.log").unlink(missing_ok=True)
    env = {**os.environ, "SLOW": "1", "PYTHONPATH": SRC}
    p = subprocess.Popen([sys.executable, "-c", CHILD], env=env,
                         stdout=subprocess.DEVNULL)
    end = time.monotonic() + 30
    while not calls():
        assert p.poll() is None and time.monotonic() < end, "the engine never started"
        time.sleep(0.1)
    engine = int(calls()[0][0])
    time.sleep(0.5)
    no_sound_left()                    # while it is being transcribed
    p.send_signal(signal.SIGKILL)
    p.wait()
    time.sleep(1)
    if shutil.which("setpriv"):
        assert not alive(engine), "the engine outlived the app, holding the sound"
    elif alive(engine):
        os.kill(engine, signal.SIGKILL)
    no_sound_left()
    subprocess.run([sys.executable, "-c",   # « restart »: a new meeting finds nothing to redo
                    "from loquivox.services import meeting_transcribe as mt\n"
                    "mt.Meeting().stop()"], env={**env, "SLOW": ""}, check=True,
                   stdout=subprocess.DEVNULL)
    assert len(calls()) == 1
    no_sound_left()
    print("killed in mid-sentence, then restarted: no sound on disk")


if __name__ == "__main__":
    check_segmenter()
    check_meeting()
    check_failures()
    check_kill()
    print("meeting transcribe: OK")
