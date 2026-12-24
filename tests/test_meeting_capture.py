"""
Meeting capture, on virtual PipeWire nodes in a bubble with no sound card (needs
bwrap, pipewire, wireplumber, pipewire-pulse, pactl; skipped without them):

    python tests/test_meeting_capture.py

440 Hz is "me" (virtual microphone), 1000 Hz the others (a fake call, "Zen"),
2500 Hz music beside it.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import os
import shutil
import signal
import subprocess
import sys
import time

import numpy as np

from bench_meeting_audio import isolate, listing, pactl, props, record, tone_file

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from loquivox.services import media  # noqa: E402
from loquivox.services import meeting_capture as mc  # noqa: E402

NEEDS = ("bwrap", "dbus-run-session", "pipewire", "wireplumber", "pipewire-pulse",
         "pw-record", "pw-play", "pw-link", "pactl")
got = {name: [] for name in mc.TRACKS}     # (at, samples)
states: list = []


def amplitude(track: str, hz: int, seconds: float = 1.0) -> float:
    """Of one tone in the last ``seconds`` of a track (played at 0.2)."""
    audio = np.concatenate([s for _, s in got[track][-100:]] or [np.zeros(1, np.int16)])
    audio = audio[-int(seconds * mc.RATE):] / 32768
    t = np.arange(len(audio)) / mc.RATE
    return 2 * abs(np.exp(-2j * np.pi * hz * t) @ audio) / len(audio)


def holds(label: str) -> None:
    """Both tracks still arrive, each with its own voice and nothing of the other."""
    for track in mc.TRACKS:
        got[track].clear()
    time.sleep(2)
    me = [amplitude("me", hz) for hz in (440, 1000, 2500)]
    others = [amplitude("others", hz) for hz in (440, 1000, 2500)]
    print(f"  {label}: me {np.round(me, 3)}  others {np.round(others, 3)}")
    assert me[0] > 0.15 and max(me[1:]) < 0.005, f"{label}: me {me}"
    assert min(others[1:]) > 0.15 and others[0] < 0.005, f"{label}: others {others}"


def wait(capture, track: str, state: str, seconds: float = 20) -> None:
    end = time.monotonic() + seconds
    while capture.state(track) != state:
        assert time.monotonic() < end, f"{track} never {state}: {states}"
        time.sleep(0.1)
    assert (track, state) in states, states
    print(f"  {track} signalled {state}")


def snapshot() -> tuple:
    """Everything of the call and of the devices that a capture must not move."""
    def mine(o):
        return o["properties"].get("application.name") == "Loquivox"

    def streams(kind, end):
        return sorted((o["properties"].get("application.name", ""), o[end], o["mute"],
                       str(o["volume"])) for o in listing(kind)
                      if not mine(o) and o["properties"].get("application.name"))

    def devices(kind):
        return sorted((d["name"], d["mute"], str(d["volume"])) for d in listing(kind))

    return (streams("sink-inputs", "sink"), streams("source-outputs", "source"),
            devices("sinks"), devices("sources"),
            pactl("get-default-sink"), pactl("get-default-source"))


def main() -> None:
    assert os.environ.get("MEETING_BENCH_ISOLATED"), "never outside the isolation"
    os.chdir(os.environ["HOME"])
    procs: list = []

    def start(*cmd: str, env: dict | None = None) -> subprocess.Popen:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        return p

    def sink(name: str) -> str:
        return pactl("load-module", "module-null-sink", f"sink_name={name}").strip()

    def microphone() -> str:
        module = pactl("load-module", "module-null-sink", "sink_name=mic",
                       "media.class=Audio/Source/Virtual").strip()
        pactl("set-default-source", "mic")
        time.sleep(1)
        for port in subprocess.run(["pw-link", "-i"], capture_output=True,
                                   text=True).stdout.split():
            if port.startswith("mic:"):
                subprocess.run(["pw-link", "me-feeder:output_MONO", port], check=True)
        return module

    for server in ("pipewire", "wireplumber", "pipewire-pulse"):
        start(server)
        time.sleep(1.5)
    assert not [s for s in listing("sinks") if s["name"].startswith(("alsa", "bluez"))]
    for name, hz in (("me", 440), ("others", 1000), ("music", 2500)):
        tone_file(f"{name}.wav", hz, 180)
    sink("speakers")
    headset = sink("headset")
    pactl("set-default-sink", "headset")
    start("pw-play", "me.wav", env=props("me-feeder", **{"node.autoconnect": "false"}))
    time.sleep(1)
    mic = microphone()
    call = [start("pw-play", "others.wav", env=props("Zen")),
            start("pw-play", "music.wav", env=props("Music"))]
    procs.append(record("call-mic.wav", "mic", "Zen-mic"))
    time.sleep(1.5)

    mc.SILENT_AFTER["others"] = 6.0
    before = snapshot()
    capture = mc.MeetingCapture(lambda track, at, samples: got[track].append((at, samples)),
                                lambda track, state: states.append((track, state)))
    capture.start()
    try:
        time.sleep(1)
        holds("two tracks")
        assert snapshot() == before, f"the call was touched:\n{before}\n{snapshot()}"
        ours = [o for o in listing("source-outputs")
                if o["properties"].get("application.name") == "Loquivox"]
        assert len(ours) == 2 and all(media.is_ours(o["properties"]) for o in ours)
        assert media.mic_busy() == "Zen-mic", media.mic_busy()
        assert states == [], states
        times = [at for at, _ in got["me"]]
        assert times == sorted(times) and times[0] > 0.5, times[:3]
        print("  the call's volumes, streams and microphone are unchanged")

        pactl("set-default-sink", "speakers")
        for stream in listing("sink-inputs"):
            pactl("move-sink-input", str(stream["index"]), "speakers")
        time.sleep(1)
        holds("default output changed")
        pactl("set-default-sink", "headset")
        time.sleep(2)
        pactl("unload-module", headset)
        time.sleep(2)
        holds("headset gone")
        headset = sink("headset")
        pactl("set-default-sink", "headset")
        time.sleep(2)
        holds("headset back")

        pactl("set-source-mute", "mic", "1")
        wait(capture, "me", mc.SILENT)
        pactl("set-source-mute", "mic", "0")
        wait(capture, "me", mc.OK)

        # No microphone left: "me" must not turn to what the speakers play.
        pactl("unload-module", mic)
        time.sleep(2)
        got["me"].clear()
        time.sleep(4)
        assert amplitude("me", 1000) < 0.005, "me took the output"
        assert capture.state("me") != mc.OK, states
        print(f"  microphone gone: me is {capture.state('me')}")
        mic = microphone()
        wait(capture, "me", mc.OK)

        # A recorder that dies, then one that hangs: signalled, replaced.
        states.clear()
        capture._tracks["others"].proc.kill()
        wait(capture, "others", mc.DEAD)
        wait(capture, "others", mc.OK)
        states.clear()
        capture._tracks["me"].proc.send_signal(signal.SIGSTOP)
        wait(capture, "me", mc.DEAD)
        wait(capture, "me", mc.OK)
        holds("after both recorders were replaced")

        states.clear()
        for p in call:
            p.terminate()
        wait(capture, "others", mc.SILENT)
        assert capture.state("me") == mc.OK
        start("pw-play", "others.wav", env=props("Zen"))
        wait(capture, "others", mc.OK)
    finally:
        recorders = [t.proc for t in capture._tracks.values()]
        capture.stop()
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
    assert all(p.poll() is not None for p in recorders)
    print("meeting capture: OK")


if __name__ == "__main__":
    if os.environ.get("MEETING_BENCH_ISOLATED"):
        main()
    else:
        missing = [tool for tool in NEEDS if not shutil.which(tool)]
        if missing:
            print("skipped: missing", ", ".join(missing))
        else:
            sys.exit(isolate(__file__))
