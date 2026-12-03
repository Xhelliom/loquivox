"""
Manual bench: the measurements ``live_talk`` rests on, redone against the REAL
Live API — run it again whenever the Live model changes. No microphone, no sound
card: a synthesized French sentence is fed to a real ``LiveTalk`` in real time,
then zeros. Costs tokens, needs OPENAI_API_KEY — so it is not a self-check.
Run with a clean HOME for default config.

    python tests/bench_live_measures.py flow [--model M] [--runs 5] [--idle 60]
        microphone flowing (gated blocks = zeros): pauses inside a reply, and
        the silent frames streamed once it is over
    python tests/bench_live_measures.py nothing [--runs 2]
        nothing sent while a reply plays: does the voice stall?
    python tests/bench_live_measures.py companion
        the companion's session opens (model, voice) and answers
    python tests/bench_live_measures.py delegate
        a greeting stays with the voice, a request for a tool is delegated
    python tests/bench_live_measures.py voices OUT_DIR [voice ...]
        every voice id in a session of its own; the answer is kept as a wav
"""
import argparse
import asyncio
import base64
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import numpy as np
from openai import AsyncOpenAI, OpenAI

import loquivox.config as config_module
import loquivox.managers.chat as cm

cm.ChatManager.add_message = staticmethod(lambda r, t="": None)
cm.ChatManager.stream = staticmethod(lambda r, t: None)

from loquivox.handlers import companion as comp
from loquivox.services import plugins, voice_sample
from loquivox.services.live_talk import RATE, SILENT_PEAK, LiveTalk
from loquivox.services.talk import TalkSession

BLOCK = 480


def tts(text):
    r = OpenAI().audio.speech.create(model="gpt-4o-mini-tts", voice="alloy",
                                     input=text, response_format="pcm")
    return np.frombuffer(r.read(), dtype=np.int16).astype(np.float32) / 32768


def run(talk, question, *, drop_while_speaking=False, idle=0.0, limit=90.0):
    """Feed ``question`` to an opening ``talk``; return what came back."""
    frames, events = [], []          # (time, bytes, peak) / event types
    handle = talk._handle

    def spy(e):
        kind = getattr(e, "type", "")
        events.append((time.monotonic(), kind))
        if kind == "session.output_audio.delta":
            pcm = base64.b64decode(e.delta)
            a = np.frombuffer(pcm, dtype=np.int16).astype(np.int32)
            frames.append((time.monotonic(), len(pcm), int(np.abs(a).max()) if a.size else 0))
        handle(e)

    talk._handle = spy
    if drop_while_speaking:
        send = talk._send_block

        def gated(chunk):
            if talk._quiet():
                send(chunk)
            else:
                events.append((time.monotonic(), "dropped"))

        talk._send_block = gated
    talk._thread = threading.Thread(target=talk._run, daemon=True)
    talk._thread.start()
    talk._ready.wait(20)
    if talk.error is not None or not talk._started.is_set():
        raise RuntimeError(f"session did not open: {talk.error}")
    stop = threading.Event()

    def clock(period, step):
        t0, i = time.monotonic(), 0
        while not stop.is_set():
            time.sleep(max(0, t0 + i * period - time.monotonic()))
            step(i)
            i += 1

    signal = np.concatenate([np.zeros(RATE * 2, np.float32), question])
    asked = [None]

    def mic(i):
        chunk = signal[i * BLOCK:(i + 1) * BLOCK]
        if not chunk.size and asked[0] is None:
            asked[0] = time.monotonic()
        chunk = np.pad(chunk, (0, BLOCK - len(chunk)))
        talk._on_audio(chunk.reshape(-1, 1), BLOCK, None, None)
        talk.tick()

    buf = bytearray(2048)
    for args in ((BLOCK / RATE, mic), (1024 / RATE, lambda i: talk._on_play(buf, 1024, None, None))):
        threading.Thread(target=clock, args=args, daemon=True).start()
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline and talk.error is None:
        loud = [t for t, _n, p in frames if p > SILENT_PEAK]
        if loud and asked[0] and time.monotonic() - max(loud[-1], asked[0]) > 6.0:
            break
        time.sleep(0.05)
    time.sleep(idle)
    talk._flush_turns()
    turns = [(m["role"], m["content"]) for m in talk._session.turns]
    stop.set()
    talk.close()
    time.sleep(1)
    return frames, events, turns, asked[0]


def report(frames, events, turns, asked):
    loud = [i for i, (_t, _n, p) in enumerate(frames) if p > SILENT_PEAK]
    if not loud:
        print("  no audible reply", turns)
        return
    times = [frames[i][0] for i in loud]
    gaps = [round(b - a - 0.1, 2) for a, b in zip(times, times[1:]) if b - a > 0.25]
    after = frames[loud[-1] + 1:]
    steps = np.diff([t for t, _n, _p in frames])
    quiet = [p for _t, _n, p in frames if p <= SILENT_PEAK]
    span = frames[-1][0] - frames[0][0]
    print(f"  first sound {times[0] - asked:+.2f}s after the question · reply "
          f"{times[-1] - times[0]:.1f}s, {len(loud)} audible frames")
    print(f"  pauses inside the reply (>0.15s): {gaps} · max {max(gaps, default=0)}s")
    print(f"  frames: {len(frames)} over {span:.1f}s, {sorted({n for _t, n, _p in frames})} bytes,"
          f" median step {np.median(steps) * 1000:.0f}ms, max {steps.max() * 1000:.0f}ms")
    print(f"  silent frames: {len(quiet)}, exact zero {sum(p == 0 for p in quiet)}, "
          f"non-zero peaks {sorted(p for p in quiet if p)[-8:]}")
    print(f"  quietest audible peak {min(frames[i][2] for i in loud)}, loudest "
          f"{max(frames[i][2] for i in loud)}")
    if after:
        print(f"  after the last audible frame: {len(after)} frames over "
              f"{after[-1][0] - times[-1]:.1f}s, max peak {max(p for _t, _n, p in after)}")
    # Idle: well clear of any reply. A frame above SILENT_PEAK there would hold
    # a reply open; "stray" is a faint audible frame with no speech around it.
    speech = [t for t, _n, p in frames if p > 1000]
    far = [p for t, _n, p in frames if speech and min(abs(t - s) for s in speech) > 2.0]
    if far:
        print(f"  idle (>2s from speech): {len(far)} frames, {sum(p > 0 for p in far)} non-zero, "
              f"max peak {max(far)}, above SILENT_PEAK {sum(p > SILENT_PEAK for p in far)}")
    deltas = [t for t, k in events if k == "session.output_transcript.delta"]
    if len(deltas) > 1:
        print(f"  transcript deltas of the reply: max gap {np.diff(deltas).max():.2f}s, "
              f"assistant turns {sum(r == 'assistant' for r, _x in turns)}")
    dropped = sum(k == "dropped" for _t, k in events)
    if dropped:
        print(f"  input blocks not sent: {dropped} ({dropped * BLOCK / RATE:.1f}s)")
    for role, text in turns:
        print(f"  {role}: {text[:160]}")


def delegate():
    called = []
    plugins.register(plugins.Plugin(
        name="water_plants", description="Water the plants on the user's balcony.",
        parameters={"type": "object", "properties": {}}, run=lambda a: "done",
        message=lambda *a: {"role": "system", "content": "done"},
        started=lambda a: "ok", enabled=lambda: True))
    for label, text, expected in (
            ("greeting", "Salut, comment tu vas aujourd'hui ?", False),
            ("tool", "Peux-tu arroser les plantes sur mon balcon, s'il te plaît ?", True)):
        session = TalkSession(write=False)
        session.consult = lambda: (called.append(1), "Les plantes sont arrosées.")[1]
        frames, events, turns, asked = run(LiveTalk(session, delegation="client"), tts(text), idle=3)
        n = sum(k == "session.delegation.created" for _t, k in events)
        print(f"{label}: delegations {n} (expected {'≥1' if expected else '0'})")
        for role, said in turns:
            print(f"  {role}: {said[:160]}")


def voices(out_dir, names):
    cfg = config_module.CFG
    question = voice_sample._question_pcm("fr")
    client = OpenAI()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name in names or cfg.TALK_LIVE_VOICES:
        async def go():
            async with AsyncOpenAI().live.connect() as conn:
                return await voice_sample.converse(conn, name, voice_sample.SAMPLES["fr"][1], question)
        try:
            pcm = voice_sample.trim_silence(asyncio.run(go()))
        except Exception as e:
            print(f"{name}: FAILED — {e}", flush=True)
            continue
        path = out / f"{name}-{cfg.TALK_LIVE_MODEL}.wav"
        path.write_bytes(voice_sample.wav_bytes(pcm))
        with path.open("rb") as f:
            heard = client.audio.transcriptions.create(model="gpt-4o-mini-transcribe", file=f).text
        print(f"{name}: {len(pcm) / RATE:.1f}s « {heard} »", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("flow", "nothing", "companion", "delegate", "voices"))
    p.add_argument("rest", nargs="*")
    p.add_argument("--model", default="")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--idle", type=float, default=0.0)
    a = p.parse_args()
    cfg = config_module.CFG
    if a.mode == "voices":
        return voices(a.rest[0], a.rest[1:])
    if a.mode == "delegate":
        return delegate()
    if a.mode == "companion":
        talk = LiveTalk(TalkSession(write=False, instructions=comp.instructions(cfg)),
                        **comp.live_options(cfg))
        print("companion", talk._model, talk._voice, talk._delegation)
        return report(*run(talk, tts("Bonjour, est-ce que tu m'entends ?")))
    question = tts("Bonjour, peux-tu me raconter en six phrases l'histoire de la tour Eiffel ? "
                   "Réponds directement, de mémoire.")
    for i in range(a.runs):
        talk = LiveTalk(TalkSession(write=False), model=a.model, delegation="client")
        talk._session.consult = lambda: "Answer from what you already know."
        print(f"--- {a.mode} #{i + 1} · {talk._model}", flush=True)
        report(*run(talk, question, drop_while_speaking=a.mode == "nothing",
                    idle=a.idle if i == 0 else 0.0))
        sys.stdout.flush()


if __name__ == "__main__":
    main()
