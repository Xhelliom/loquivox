"""
Meeting audio sources under PipeWire, on virtual nodes only. Not a self-check
(needs bwrap, pipewire, wireplumber, pw-play, pw-record, pactl):

    python tests/bench_meeting_audio.py

It re-runs itself in bubblewrap: ``/run`` is empty (the real PipeWire and D-Bus
sockets do not exist there), ``/dev`` has no sound card, no network. Three tones
stand for three voices, so what each capture holds is read from its spectrum:
``me`` 440 Hz into a virtual microphone, ``others`` 1000 Hz played by a fake
browser "Zen", ``music`` 2500 Hz played by another program.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

RATE = 16000
TONES = {"me": 440, "others": 1000, "music": 2500}
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def isolate(script: str = __file__) -> int:
    """Re-run ``script`` in the bubble: no real sound card, socket or network."""
    with tempfile.TemporaryDirectory() as home:
        return subprocess.run(
            ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
             "--tmpfs", "/run", "--dir", "/run/meet", "--tmpfs", "/tmp", "--bind", home, home,
             "--unshare-net", "--unshare-pid", "--die-with-parent",
             "--setenv", "XDG_RUNTIME_DIR", "/run/meet", "--setenv", "HOME", home,
             "--unsetenv", "PULSE_SERVER", "--unsetenv", "PIPEWIRE_REMOTE",
             "--setenv", "MEETING_BENCH_ISOLATED", "1",
             "dbus-run-session", "--", sys.executable, os.path.abspath(script), *sys.argv[1:]],
        ).returncode


def pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True,
                          check=True).stdout


def listing(kind: str) -> list:
    return json.loads(pactl("--format=json", "list", kind))


def mic_busy() -> str:
    """``media.mic_busy`` as the app would see this session."""
    code = "from loquivox.services.media import mic_busy; print(repr(mic_busy()))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**os.environ, "PYTHONPATH": os.path.join(REPO, "src")})
    return out.stdout.strip() or "(not importable with this Python)"


def props(name: str, **extra: str) -> dict:
    values = {"application.name": name, "node.name": name, **extra}
    return {**os.environ, "PIPEWIRE_PROPS": json.dumps(values)}


def record(path: str, target: str, name: str, *args: str) -> subprocess.Popen:
    return subprocess.Popen(
        ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16",
         "--target", target, *args, path], env=props(name))


def tone_file(path: str, hz: int, seconds: float = 60) -> None:
    t = np.arange(int(RATE * seconds)) / RATE
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((0.2 * 32767 * np.sin(2 * np.pi * hz * t)).astype(np.int16).tobytes())


def read(path: str) -> np.ndarray:
    with open(path, "rb") as f:
        data = f.read()
    start = data.find(b"data") + 8
    return np.frombuffer(data[start:len(data) - (len(data) - start) % 2],
                         dtype=np.int16) / 32768


def heard(audio: np.ndarray) -> str:
    """Amplitude of each tone (the played one is 0.200)."""
    if len(audio) < RATE // 2:
        return f"almost nothing ({len(audio) / RATE:.1f} s)"
    t = np.arange(len(audio)) / RATE
    return "  ".join(
        f"{who}={2 * abs(np.exp(-2j * np.pi * hz * t) @ audio) / len(audio):.3f}"
        for who, hz in TONES.items())


def main() -> None:
    assert os.environ.get("MEETING_BENCH_ISOLATED"), "never outside the isolation"
    os.chdir(os.environ["HOME"])
    procs: list[subprocess.Popen] = []

    def start(*cmd: str, env: dict | None = None) -> subprocess.Popen:
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        procs.append(p)
        return p

    for server in ("pipewire", "wireplumber", "pipewire-pulse"):
        start(server)
        time.sleep(1.5)
    pactl("load-module", "module-null-sink", "sink_name=call_out")
    pactl("load-module", "module-null-sink", "sink_name=mic",
          "media.class=Audio/Source/Virtual")
    pactl("set-default-sink", "call_out")
    pactl("set-default-source", "mic")
    time.sleep(1)
    print("real sound cards seen:",
          [s["name"] for s in listing("sinks") if s["name"].startswith(("alsa", "bluez"))])

    for who, hz in TONES.items():
        tone_file(f"{who}.wav", hz)
    start("pw-play", "me.wav", env=props("me-feeder", **{"node.autoconnect": "false"}))
    time.sleep(1)
    ports = subprocess.run(["pw-link", "-i"], capture_output=True, text=True).stdout.split()
    for port in (p for p in ports if p.startswith("mic:")):
        subprocess.run(["pw-link", "me-feeder:output_MONO", port], check=True)
    zen = start("pw-play", "--target", "call_out", "others.wav", env=props("Zen"))
    start("pw-play", "--target", "call_out", "music.wav", env=props("Music"))
    time.sleep(1)
    print("\nmic_busy, nobody recording:", mic_busy())
    browser = record("browser.wav", "mic", "Zen-mic")
    procs.append(browser)
    time.sleep(1)
    print("mic_busy, the call holds the mic:", mic_busy())

    def snapshot() -> tuple:
        return (sorted((i["properties"].get("application.name", ""), str(i["sink"]),
                        i["volume"].get("mono", i["volume"].get("front-left", {}))
                        .get("value_percent")) for i in listing("sink-inputs")
                       if i["properties"].get("application.name") in ("Zen", "Music")),
                [(o["source"], o["mute"]) for o in listing("source-outputs")
                 if o["properties"].get("application.name") == "Zen-mic"])

    before = snapshot()
    captures = {
        "microphone": record("microphone.wav", "mic", "cap-mic"),
        "sink monitor": record("monitor.wav", "call_out", "cap-monitor",
                               "-P", "{ stream.capture.sink = true }"),
        "browser stream only": record("app.wav", "Zen", "cap-app"),
    }
    procs.extend(captures.values())
    time.sleep(4)
    print("the call's streams untouched by our captures:", before == snapshot())
    for p in captures.values():
        p.terminate()
        p.wait()
    print("\nwhat each capture holds (played at 0.200):")
    for label, path in (("microphone", "microphone.wav"), ("sink monitor", "monitor.wav"),
                        ("browser stream only", "app.wav"),
                        ("the call's own mic", "browser.wav")):
        print(f"  {label:20s} {heard(read(path)[RATE:])}")

    browser.terminate()
    browser.wait()
    monitor = record("alone.wav", "call_out", "cap-monitor",
                     "-P", "{ stream.capture.sink = true }")
    procs.append(monitor)
    time.sleep(1)
    print("\nmic_busy, only a monitor capture by someone else:", mic_busy())
    pactl("set-sink-volume", "call_out", "30%")
    time.sleep(3)
    audio = read("alone.wav")
    print("sink volume 100% → 30% during a monitor capture:")
    print("  before", heard(audio[-int(3.5 * RATE):-int(3 * RATE)]) if len(audio) > 4 * RATE
          else heard(audio))
    time.sleep(1)
    print("  after ", heard(read("alone.wav")[-int(1.5 * RATE):]))
    pactl("set-sink-volume", "call_out", "100%")

    # The browser closes its playback stream (page reload, call reconnecting).
    for label, extra in (("default", []),
                         ("dont-fallback", ["-P", "{ node.dont-fallback = true, "
                                                   "node.dont-reconnect = true }"])):
        app = record(f"gone-{label}.wav", "Zen", "cap-app", *extra)
        procs.append(app)
        time.sleep(2)
        zen.terminate()
        zen.wait()
        time.sleep(3)
        print(f"\nbrowser stream closed under a per-stream capture ({label}):")
        print(f"  recorder still alive: {app.poll() is None}; last 2 s:",
              heard(read(f"gone-{label}.wav")[-2 * RATE:]))
        app.terminate()
        app.wait()
        zen = start("pw-play", "--target", "call_out", "others.wav", env=props("Zen"))
        time.sleep(1)

    # A sink whose monitor ignores the volume, the default of a hardware sink.
    subprocess.run(["pw-cli", "create-node", "adapter",
                    "{ factory.name=support.null-audio-sink node.name=hw_like "
                    "media.class=Audio/Sink object.linger=true "
                    "monitor.channel-volumes=false }"], check=True, capture_output=True)
    time.sleep(1)
    start("pw-play", "--target", "hw_like", "others.wav", env=props("Other"))
    pactl("set-sink-volume", "hw_like", "30%")
    flat = record("flat.wav", "hw_like", "cap-flat", "-P", "{ stream.capture.sink = true }")
    procs.append(flat)
    time.sleep(3)
    print("\nsink at 30% with monitor.channel-volumes=false:", heard(read("flat.wav")[-2 * RATE:]))
    flat.terminate()

    # A headset changing profile: its sink goes away and comes back under the same name.
    number = next(line.split()[0] for line in
                  pactl("list", "short", "modules").splitlines()
                  if "sink_name=call_out" in line)
    size = len(read("alone.wav"))
    pactl("unload-module", number)
    time.sleep(2)
    pactl("load-module", "module-null-sink", "sink_name=call_out")
    time.sleep(1)
    start("pw-play", "--target", "call_out", "others.wav", env=props("Zen2"))
    time.sleep(4)
    audio = read("alone.wav")
    print("\nsink destroyed then recreated under a running monitor capture:")
    print(f"  recorder still alive: {monitor.poll() is None}; "
          f"{(len(audio) - size) / RATE:.1f} s written since")
    print("  last 2 s:", heard(audio[-2 * RATE:]))

    # The default output changes mid-meeting (a headset is plugged in) and the call follows.
    pactl("set-default-sink", "call_out")
    follow = subprocess.Popen(
        ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16",
         "-P", "{ stream.capture.sink = true }", "follow.wav"], env=props("cap-follow"))
    named = record("named.wav", "call_out", "cap-named", "-P", "{ stream.capture.sink = true }")
    procs.extend((follow, named))
    time.sleep(2)
    pactl("set-default-sink", "hw_like")
    for stream in listing("sink-inputs"):
        if stream["properties"].get("application.name") in ("Zen", "Zen2", "Music"):
            pactl("move-sink-input", str(stream["index"]), "hw_like")
    time.sleep(4)
    print("\ndefault output changed, the call moved with it (last 2 s):")
    print("  capture with no target   ", heard(read("follow.wav")[-2 * RATE:]))
    print("  capture of the named sink", heard(read("named.wav")[-2 * RATE:]))

    for p in reversed(procs):
        if p.poll() is None:
            p.terminate()


if __name__ == "__main__":
    if os.environ.get("MEETING_BENCH_ISOLATED"):
        main()
    else:
        sys.exit(isolate())
