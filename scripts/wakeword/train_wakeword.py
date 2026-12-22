#!/usr/bin/env python3
# /// script
# requires-python = "==3.11.*"
# dependencies = [
#   "openwakeword==0.6.0", "piper-tts>=1.4", "numpy<2", "scipy", "torch", "onnx",
#   "soundfile", "pyarrow<18",
# ]
# ///
"""
A name in, an openWakeWord model of « Hé <name> » out. See README.md beside it.

    uv run scripts/wakeword/train_wakeword.py Orion
    uv run scripts/wakeword/train_wakeword.py Alyx Orion Zéphyr Véga Loqui Loquivox \
        --report docs/explorations/mots-d-eveil.md

``uv`` builds its own Python 3.11 environment; nothing is installed in Loquivox's
venv or on the system. Everything resumable: clips and downloads are kept in
``--work``, so a second name only costs its own clips and training.
"""
from __future__ import annotations

import argparse
import base64
import http.client
import io
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.pool import ThreadPool
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve, resample_poly

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wakelib  # noqa: E402

RATE = 16000
SAMPLES = 3 * RATE        # what a training window is cut from
FRAMES = 16               # embeddings the model looks at (1.28 s)
HF = "https://huggingface.co"
FEATURES = f"{HF}/datasets/davidscripka/openwakeword_features/resolve/main"
MLS = f"{HF}/datasets/facebook/multilingual_librispeech/resolve/main/french"
MLS_PARTS = {"train": "9_hours-00000-of-00001", "dev": "dev-00000-of-00001",
             "test": "test-00000-of-00001"}
OPENAI_MODEL = "gpt-4o-mini-tts"
GEMINI_MODEL = "gemini-3.8-flash-lite-tts"
ELEVEN_MODEL = "eleven_flash_v2_5"
#: premade voices, usable without the ``voices_read`` permission
ELEVEN_VOICES = ("JBFqnCBsd6RMkjVDRZzb", "EXAVITQu4vr4xnSDxMaL", "FGY2WhTYpPnrIDTdsKH5",
                 "IKne3meq5aSn9XLyUdCD", "XB0fDUnXU5powFXDhCwa", "TX3LPaxmHKxFdv7VOQHJ",
                 "pFZP5JQG7iQjIQuC4Bku", "onwK4e9ZLuTAKqWW03F9", "nPczCjzI2devNBz1zQrb",
                 "cgSgspJ2msm6clMCkdW9", "iP95p4xoKVk53GoZ742B", "SAz9YHcvj6GT2YYXdXww")
STYLES = ("Appelle quelqu'un, d'une voix normale.", "Dis-le vite, comme au passage.",
          "Dis-le doucement, presque à voix basse.", "Appelle à voix haute, de loin.",
          "Voix fatiguée, débit lent.", "Ton enjoué et interrogatif.")
TARGET_FA_PER_HOUR = 0.2  # what the threshold is calibrated to, on the dev speech


# ── downloads ──────────────────────────────────────────────────────────────

def fetch_url(url: str, headers=None, data=None, tries: int = 5) -> bytes:
    """GET (or POST ``data`` as JSON); retries what is worth retrying."""
    body = None if data is None else json.dumps(data).encode()
    headers = {"User-Agent": "wakeword-trainer", **(headers or {})}
    if body:
        headers["Content-Type"] = "application/json"
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503) or attempt == tries - 1:
                raise RuntimeError(f"HTTP {exc.code}: {exc.read()[:300].decode(errors='replace')}")
        except (OSError, http.client.HTTPException):
            if attempt == tries - 1:
                raise
        time.sleep(5 * 2 ** attempt)
    raise AssertionError("unreachable")


def size_of(url: str) -> int:
    req = urllib.request.Request(url, headers={"Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return int(r.headers["Content-Range"].rsplit("/", 1)[1])


def download(url: str, dest: Path, start: int = 0, length: int = 0, piece: int = 4 << 20) -> Path:
    """``length`` bytes from ``start`` (the whole file by default), in parallel, resumable."""
    if dest.exists():
        return dest
    length = length or size_of(url) - start
    parts = dest.with_name(dest.name + ".parts")
    parts.mkdir(parents=True, exist_ok=True)
    offsets = range(0, length, piece)

    def fetch(off: int) -> None:
        part, want = parts / f"{off:012d}", min(piece, length - off)
        for _ in range(8):
            if part.exists() and part.stat().st_size == want:
                return
            try:
                data = fetch_url(url, {"Range": f"bytes={start + off}-{start + off + want - 1}"})
            except (OSError, RuntimeError, http.client.HTTPException):
                time.sleep(10)
                continue
            part.write_bytes(data)
        raise RuntimeError(f"download failed: {url} @ {off}")

    print(f"⬇️  {dest.name}: {length / 1e6:.0f} MB", flush=True)
    with ThreadPoolExecutor(12) as pool:
        for i, _ in enumerate(pool.map(fetch, offsets)):
            if i and i % 50 == 0:
                print(f"   {i}/{len(offsets)}", flush=True)
    with open(dest.with_name(dest.name + ".tmp"), "wb") as out:
        for off in offsets:
            out.write((parts / f"{off:012d}").read_bytes())
    dest.with_name(dest.name + ".tmp").rename(dest)
    for p in parts.iterdir():
        p.unlink()
    parts.rmdir()
    return dest


def acav_subset(work: Path, rows: int) -> np.ndarray:
    """``rows`` negative windows, taken in 16 slices spread over the 2000 h file."""
    out = work / f"acav-{rows}.npy"
    if not out.exists():
        url = f"{FEATURES}/openwakeword_features_ACAV100M_2000_hrs_16bit.npy"
        head = io.BytesIO(fetch_url(url, {"Range": "bytes=0-511"}))
        version = np.lib.format.read_magic(head)
        read = np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
        shape, _, dtype = read(head)
        base, row = head.tell(), int(np.prod(shape[1:])) * dtype.itemsize
        slices = 16
        per = rows // slices
        chunks = []
        for i in range(slices):
            part = download(url, work / f"acav-{rows}-{i:02d}.bin",
                            base + (shape[0] // slices) * i * row, per * row)
            chunks.append(np.frombuffer(part.read_bytes(), dtype).reshape(per, *shape[1:]))
        np.save(out, np.concatenate(chunks))
        for i in range(slices):
            (work / f"acav-{rows}-{i:02d}.bin").unlink()
    return np.load(out, mmap_mode="r")


def piper_voice(work: Path, voice: str) -> Path:
    name, quality = voice.split("/")
    stem = f"fr_FR-{name}-{quality}.onnx"
    for suffix in ("", ".json"):
        download(f"{HF}/rhasspy/piper-voices/resolve/main/fr/fr_FR/{voice}/{stem}{suffix}",
                 work / "voices" / (stem + suffix))
    return work / "voices" / stem


def assets(work: Path, acav_rows: int) -> None:
    from openwakeword.utils import download_models
    download_models(model_names=["none"])       # the two feature extractors only
    (work / "voices").mkdir(parents=True, exist_ok=True)
    for voice in wakelib.PIPER_VOICES:
        piper_voice(work, voice)
    download(f"{FEATURES}/validation_set_features.npy", work / "validation.npy")
    for split, part in MLS_PARTS.items():
        download(f"{MLS}/{part}.parquet", work / f"mls-{split}.parquet")
    acav_subset(work, acav_rows)


# ── audio ──────────────────────────────────────────────────────────────────

def to16k(x: np.ndarray, rate: int) -> np.ndarray:
    return x.astype(np.float32) if rate == RATE else resample_poly(x, RATE, rate).astype(np.float32)


def trim(x: np.ndarray) -> np.ndarray:
    """Cut the silence around the phrase, so that it can be placed at the window's end."""
    if not x.size:
        return x
    env = np.convolve(np.abs(x), np.ones(320) / 320, mode="same")
    loud = np.flatnonzero(env > max(0.02 * env.max(), 1e-4))
    return x[max(0, loud[0] - 400):loud[-1] + 400] if loud.size else x[:0]


def save(path: Path, x: np.ndarray, rate: int) -> bool:
    x = trim(to16k(x, rate))
    if not 0.2 * RATE < x.size < 2.5 * RATE:   # empty, or a voice that rambled
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, x / max(1e-4, float(np.abs(x).max())) * 0.9, RATE, subtype="PCM_16")
    return True


def noise(rng, n: int, babble: np.ndarray) -> np.ndarray:
    kind = rng.integers(4)
    if kind == 0 and babble.size > 2 * n:        # other people talking
        i, j = rng.integers(0, babble.size - n, 2)
        return babble[i:i + n] + babble[j:j + n]
    white = rng.standard_normal(n).astype(np.float32)
    if kind == 1:
        return white
    spectrum = np.fft.rfft(white)
    f = np.maximum(np.arange(spectrum.size), 1.0)
    return np.fft.irfft(spectrum / (f ** (0.5 if kind == 2 else 1.0)), n).astype(np.float32)


def augment(clip: np.ndarray, rng, babble: np.ndarray, snr=(0.0, 30.0), clean: float = 0.1,
            level=(0.05, 0.95)) -> np.ndarray:
    """3 s of int16: the phrase ending just before the end, in a made-up room and noise."""
    x = resample_poly(clip, 100, int(rng.integers(80, 126))).astype(np.float32)
    if rng.random() < 0.5:
        rt = rng.uniform(0.1, 0.6)
        h = rng.standard_normal(int(rt * RATE)) * np.exp(-6.9 * np.arange(int(rt * RATE)) / (rt * RATE))
        h *= rng.uniform(0.1, 0.8) / np.sqrt(np.sum(h ** 2))
        h[0] = 1.0
        x = fftconvolve(x, h).astype(np.float32)[:x.size + int(0.1 * RATE)]
    x = x[-SAMPLES:]
    out = np.zeros(SAMPLES, np.float32)
    end = SAMPLES - int(rng.uniform(0, 0.25) * RATE)
    start = max(0, end - x.size)
    out[start:end] = x[-(end - start):]
    if rng.random() >= clean:
        n = noise(rng, SAMPLES, babble)
        power = np.sqrt(np.mean(x ** 2)) / max(1e-6, np.sqrt(np.mean(n ** 2)))
        out += n * power * 10 ** (-rng.uniform(*snr) / 20)
    out *= rng.uniform(*level) / max(1e-4, float(np.abs(out).max()))
    return (out * 32767).astype(np.int16)


# ── voices ─────────────────────────────────────────────────────────────────

def voice_ids() -> dict:
    piper = [f"{v}#{s}" for v, n in wakelib.PIPER_VOICES.items() for s in range(n)]
    return {"piper": piper, "openai": list(wakelib.OPENAI_VOICES),
            "gemini": list(wakelib.GEMINI_VOICES), "elevenlabs": list(ELEVEN_VOICES)}


def splits() -> dict:
    return {p: wakelib.split_voices([f"{p}:{v}" for v in ids]) for p, ids in voice_ids().items()}


def clip_path(root: Path, voice: str, i: int) -> Path:
    return root / (voice.replace("/", "-").replace(":", "_").replace("#", "-") + f"_{i:03d}.wav")


_PIPER: dict = {}


def piper_model(work: Path, voice: str):
    from piper_tts import PiperVoice
    name = voice.split(":", 1)[1].split("#")[0]
    if name not in _PIPER:
        _PIPER[name] = PiperVoice.load(str(piper_voice(work, name)))
    return _PIPER[name]


def can_say(work: Path, voice: str, text: str) -> bool:
    """False for an old voice with no sound for part of ``text`` (nasal vowels)."""
    model = piper_model(work, voice)
    return all(p in model.config.phoneme_id_map for s in model.phonemize(text) for p in s)


def piper_say(work: Path, voice: str, text: str, rng) -> tuple:
    from piper_tts import SynthesisConfig
    name, speaker = voice.split(":", 1)[1].split("#")
    model = piper_model(work, voice)
    config = SynthesisConfig(
        speaker_id=int(speaker) if wakelib.PIPER_VOICES[name] > 1 else None,
        length_scale=rng.uniform(0.75, 1.35), noise_scale=rng.uniform(0.4, 0.9),
        noise_w_scale=rng.uniform(0.5, 1.0))
    chunks = list(model.synthesize(text, config))
    pcm = np.concatenate([np.frombuffer(c.audio_int16_bytes, np.int16) for c in chunks])
    return pcm.astype(np.float32) / 32768, chunks[0].sample_rate


def pcm24(data: bytes) -> tuple:
    return np.frombuffer(data[:len(data) // 2 * 2], np.int16).astype(np.float32) / 32768, 24000


def openai_say(voice: str, text: str, i: int, spent: dict) -> tuple:
    data = fetch_url("https://api.openai.com/v1/audio/speech",
                {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                {"model": OPENAI_MODEL, "voice": voice.split(":")[1], "input": text,
                 "instructions": "Parle en français. " + STYLES[i % len(STYLES)],
                 "response_format": "pcm"})
    spent["openai_seconds"] = spent.get("openai_seconds", 0) + len(data) / 48000
    return pcm24(data)


def gemini_say(voice: str, text: str, i: int, spent: dict) -> tuple:
    reply = json.loads(fetch_url(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
        {"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
        # the phrase alone: this model reads any style instruction out loud
        {"contents": [{"parts": [{"text": text}]}],
         "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
             "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice.split(":")[1]}}}}}))
    usage = reply.get("usageMetadata", {})
    for key, field in (("gemini_in", "promptTokenCount"), ("gemini_out", "candidatesTokenCount")):
        spent[key] = spent.get(key, 0) + usage.get(field, 0)
    part = reply["candidates"][0]["content"]["parts"][0]["inlineData"]
    data = base64.b64decode(part["data"])
    if data[:4] == b"RIFF":
        return sf.read(io.BytesIO(data), dtype="float32")
    return pcm24(data)


def eleven_say(voice: str, text: str, i: int, spent: dict) -> tuple:
    data = fetch_url(f"https://api.elevenlabs.io/v1/text-to-speech/{voice.split(':')[1]}?output_format=pcm_24000",
                {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]},
                {"text": text, "model_id": ELEVEN_MODEL, "language_code": "fr"})
    spent["elevenlabs_chars"] = spent.get("elevenlabs_chars", 0) + len(text)
    return pcm24(data)


CLOUD = {"openai": (openai_say, "OPENAI_API_KEY", 16), "gemini": (gemini_say, "GEMINI_API_KEY", 8),
         "elevenlabs": (eleven_say, "ELEVENLABS_API_KEY", 8)}


def cloud_clips(work: Path, name: str, text: str, spent: dict, notes: set) -> None:
    for provider, (say, env, per_voice) in CLOUD.items():
        if not os.environ.get(env):
            notes.add(f"{provider} : clé {env} absente, aucune voix.")
            continue
        errors, failed, why = [0], [0], [""]
        lock = threading.Lock()

        def one(job) -> None:
            part, voice, i = job
            path = clip_path(work / "clips" / wakelib.slug(name) / part / provider, voice, i)
            if path.exists() or errors[0] >= 5:
                return
            try:
                audio = say(voice, text + (" !", ".", " ?")[i % 3], i, spent)
                save(path, *audio)
            except (RuntimeError, OSError, KeyError, IndexError, http.client.HTTPException) as exc:
                msg = str(exc)
                with lock:
                    errors[0] += 5 if msg.startswith(("HTTP 401", "HTTP 403")) else 1
                    failed[0], why[0] = failed[0] + 1, wakelib.reason(msg)
                    print(f"⚠️  {provider} {voice}: {msg[:200]}", flush=True)

        jobs = [(part, voice, i) for part, voices in zip(("train", "held"), splits()[provider])
                for voice in voices for i in range(per_voice)]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(one, jobs))
        if failed[0]:
            got = len(list((work / "clips" / wakelib.slug(name)).glob(f"*/{provider}/*.wav")))
            notes.add(f"{provider}, {wakelib.phrase(name)} : {got} clips sur {len(jobs)}, {failed[0]} appels "
                      f"en échec{', arrêté' if errors[0] >= 5 else ''} ({why[0]})")
        print(f"   {provider}: done", flush=True)


def piper_clips(work: Path, name: str, say_as: str, notes: set) -> None:
    root, (train, held) = work / "clips" / wakelib.slug(name), splits()["piper"]

    def render(folder: Path, voice: str, i: int, text: str) -> None:
        path = clip_path(folder, voice, i)
        if not path.exists():
            rng = random.Random(f"{wakelib.slug(name)}:{folder.parent.name}:{path.name}")
            save(path, *piper_say(work, voice, text + rng.choice((".", " !", " ?")), rng))

    mute = sorted({v.split(":")[1].split("#")[0] for v in train + held if not can_say(work, v, say_as)})
    if mute:
        notes.add(f"{wakelib.phrase(name)} : voix Piper écartées (un son leur manque) : {', '.join(mute)}")
    train, held = ([v for v in part if v.split(":")[1].split("#")[0] not in mute] for part in (train, held))
    for voice in train:
        for i in range(250):
            render(root / "train" / "piper", voice, i, say_as)
    for voice in held:
        for i in range(8):
            render(root / "held" / "piper", voice, i, say_as)
    near = wakelib.confusables(name)
    for part, voices, count in (("train", train, 3000), ("held", held, 300)):
        folder = root / f"near-{part}" / "piper"
        if dropped := wakelib.purge_duplicates(folder):
            print(f"   {part}: {dropped} duplicate near-word clips removed", flush=True)
        for i, voice in wakelib.near_plan(wakelib.slug(name), part, count, voices,
                                          wakelib.clip_indices(folder)):
            render(folder, voice, i, near[i % len(near)])
    print("   piper: done", flush=True)


def load_clips(folder: Path) -> list:
    return [(p, sf.read(p, dtype="float32")[0]) for p in sorted(folder.rglob("*.wav"))]


# ── features ───────────────────────────────────────────────────────────────

def extractor():
    from openwakeword.utils import AudioFeatures
    return AudioFeatures(inference_framework="onnx")


def window_features(ext, audio: np.ndarray) -> np.ndarray:
    return ext.embed_clips(audio, batch_size=256, ncpu=os.cpu_count() or 1)[:, -FRAMES:].astype(np.float16)


def mls_audio(work: Path, split: str) -> np.ndarray:
    import pyarrow.parquet as pq
    rows = pq.read_table(work / f"mls-{split}.parquet", columns=["audio"])["audio"]
    out = []
    for row in rows:
        x, rate = sf.read(io.BytesIO(row["bytes"].as_py()), dtype="float32")
        out.append(to16k(x, rate))
    return np.concatenate(out)


def speech_frames(work: Path, ext, split: str) -> np.ndarray:
    """The embeddings (T, 96), one per 80 ms, of a whole MLS split."""
    out = work / f"mls-{split}-frames.npy"
    if not out.exists():
        audio = (np.clip(mls_audio(work, split), -1, 1) * 32767).astype(np.int16)
        step = 60 * RATE
        print(f"   embedding {audio.size / RATE / 3600:.1f} h of French speech ({split})", flush=True)
        chunks = [audio[i:i + step] for i in range(0, audio.size - RATE, step)]
        with ThreadPool(os.cpu_count()) as pool:     # each session runs on one thread
            np.save(out, np.concatenate(pool.map(
                lambda c: ext._get_embeddings(c).astype(np.float16), chunks)))
    return np.load(out)


def clip_features(work: Path, ext, name: str, kind: str, copies: int, babble: np.ndarray) -> np.ndarray:
    root = work / "clips" / wakelib.slug(name) / kind
    out = work / "features" / f"{wakelib.slug(name)}-{kind}.npy"
    clips = load_clips(root)
    # cloud voices are few: each of their clips is worn more
    wear = [copies * (1 if p.parent.name == "piper" else 3) for p, _ in clips]
    if (not out.exists() or out.stat().st_mtime < max(p.stat().st_mtime for p, _ in clips)
            or len(np.load(out, mmap_mode="r")) != sum(wear)):
        rng = np.random.default_rng(0)
        blocks = []
        for start in range(0, len(clips), 500):
            batch = [augment(x, rng, babble)
                     for (_, x), n in zip(clips[start:start + 500], wear[start:start + 500])
                     for _ in range(n)]
            blocks.append(window_features(ext, np.stack(batch)))
        out.parent.mkdir(exist_ok=True)
        np.save(out, np.concatenate(blocks))
    return np.load(out)


# ── the model ──────────────────────────────────────────────────────────────

def train(pos, near, french, acav, steps: int, hidden: int = 128, voice=None):
    """openWakeWord's own shape: a small dense net over 16 embeddings."""
    import torch
    from torch import nn
    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    net = nn.Sequential(
        nn.Flatten(), nn.Linear(FRAMES * 96, hidden), nn.LayerNorm(hidden), nn.ReLU(), nn.Dropout(0.4),
        nn.Linear(hidden, hidden), nn.LayerNorm(hidden), nn.ReLU(), nn.Dropout(0.2), nn.Linear(hidden, 1)).to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=1e-3, weight_decay=0.05)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 1e-3, total_steps=steps)
    pos_t = torch.from_numpy(pos).to(device)
    near_t = torch.from_numpy(near).to(device)
    french_t = torch.from_numpy(french).to(device)
    offsets = torch.arange(FRAMES, device=device)
    voice_t = None if voice is None else torch.from_numpy(voice).to(device)

    def pick(t, n):
        return t[torch.randint(len(t), (n,), device=device)]

    # ACAV stays on disk; a fresh slab of it is brought to the GPU now and then
    slab = None
    for step in range(steps):
        if step % 500 == 0:
            start = int(rng.integers(0, len(acav) - 200_000)) if len(acav) > 200_000 else 0
            slab = torch.from_numpy(np.array(acav[start:start + 200_000])).to(device)
        starts = torch.randint(len(french_t) - FRAMES, (256,), device=device)
        said = pick(pos_t, 256) if voice_t is None else torch.cat([pick(pos_t, 128), pick(voice_t, 128)])
        x = torch.cat([said, pick(near_t, 256), french_t[starts[:, None] + offsets],
                       pick(slab, 1024)]).float()
        x = x + 2.0 * torch.randn_like(x)         # the voice is never exactly the one heard
        y = torch.zeros(len(x), device=device)
        y[:256] = 1
        weight = torch.ones_like(y)
        weight[256:] = 1 + 5 * step / steps        # false wakes cost more and more
        logits = net(x)[:, 0]
        loss = (nn.functional.binary_cross_entropy_with_logits(logits, y, reduction="none") * weight).mean()
        opt.zero_grad()
        loss.backward()
        opt.step()
        sched.step()
        if step % 2000 == 0:
            print(f"   step {step}/{steps} loss {loss.item():.4f} ({device})", flush=True)
    return net.eval().cpu()


def stream_scores(score, frames: np.ndarray) -> np.ndarray:
    """One score per 80 ms over (T, 96) embeddings, as the listener would see them."""
    windows = np.lib.stride_tricks.sliding_window_view(frames, FRAMES, axis=0).transpose(0, 2, 1)
    return np.concatenate([score(np.ascontiguousarray(windows[i:i + 4096], np.float32))
                           for i in range(0, len(windows), 4096)])


def export(net, dev_frames: np.ndarray, path: Path, target: float = TARGET_FA_PER_HOUR) -> float:
    """Shift the output so that Loquivox's fixed 0.5 is the threshold calibrated on ``dev_frames``."""
    import torch
    net.requires_grad_(False)          # the exporter folds the weights in as constants

    def score(x):
        with torch.no_grad():
            return net(torch.from_numpy(x))[:, 0].numpy()

    hours = len(dev_frames) * 0.08 / 3600
    shift = wakelib.calibrate(stream_scores(score, dev_frames), int(target * hours))

    class Calibrated(torch.nn.Module):
        def forward(self, x):
            return torch.sigmoid(net(x) - shift)

    path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(Calibrated().eval(), torch.zeros(1, FRAMES, 96), str(path), dynamo=False,
                      input_names=["input"], output_names=["score"],
                      dynamic_axes={"input": {0: "n"}, "score": {0: "n"}})
    return float(1 / (1 + np.exp(-shift)))


def soften(path: Path, logits: float) -> None:
    """Give back ``logits`` of the calibration shift of an exported model: it wakes more easily."""
    import onnx
    from onnx import numpy_helper
    model = onnx.load(str(path))
    sigmoid = next(n for n in model.graph.node if n.op_type == "Sigmoid")
    sub = next(n for n in model.graph.node if sigmoid.input[0] in n.output)
    assert sub.op_type == "Sub", sub.op_type        # logit - shift, as export() wrote it
    constant = next((t for t in model.graph.initializer if t.name == sub.input[1]), None)
    if constant is None:
        constant = next(n for n in model.graph.node if sub.input[1] in n.output).attribute[0].t
    value = numpy_helper.to_array(constant)
    constant.CopyFrom(numpy_helper.from_array((value - logits).astype(value.dtype), constant.name))
    onnx.save(model, str(path))


# ── measures ───────────────────────────────────────────────────────────────

def heard(model, pcm: np.ndarray) -> dict:
    """Best score per model over one utterance, fed exactly as Presence does."""
    model.reset()
    pad = np.zeros(2 * RATE, np.int16)
    audio = np.concatenate([pad, pcm, pad[:RATE]])
    best: dict = {}
    for i in range(0, len(audio) - 1279, 1280):
        for label, s in model.predict(audio[i:i + 1280]).items():
            if i >= len(pad):                    # the tail of the previous clip is over
                best[label] = max(best.get(label, 0.0), float(s))
    return best


def utterance(x: np.ndarray, rng, babble, noisy: bool) -> np.ndarray:
    if noisy:
        return augment(x, rng, babble, snr=(5.0, 15.0), clean=0.0)
    return (x * rng.uniform(0.3, 1.0) * 32767).astype(np.int16)


def measure(work: Path, out: Path, ext, names: list, babble: np.ndarray) -> dict:
    import onnxruntime as ort
    from openwakeword.model import Model
    test_frames = speech_frames(work, ext, "test")
    english = np.load(work / "validation.npy")
    results = {}
    for name in names:
        slug, root = wakelib.slug(name), work / "clips" / wakelib.slug(name)
        path = out / f"{slug}.onnx"
        model = Model(wakeword_models=[str(path)], inference_framework="onnx")
        rng = np.random.default_rng(1)
        r = {"misses": 0, "misses_noisy": 0, "confused": 0}
        positives = load_clips(root / "held")
        family: dict = {}
        for clip, x in positives:
            miss = heard(model, utterance(x, rng, babble, False))[slug] < wakelib.THRESHOLD
            r["misses"] += miss
            r["misses_noisy"] += heard(model, utterance(x, rng, babble, True))[slug] < wakelib.THRESHOLD
            seen = family.setdefault(clip.parent.name, [0, 0])
            seen[0] += int(miss)
            seen[1] += 1
        r["by_family"] = family
        near = load_clips(root / "near-held")
        for _, x in near:
            r["confused"] += heard(model, utterance(x, rng, babble, False))[slug] >= wakelib.THRESHOLD
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])

        def score(x):
            return session.run(None, {"input": x})[0][:, 0]

        for key, frames in (("fr", test_frames), ("en", english)):
            r[f"fa_{key}"] = wakelib.count_detections(stream_scores(score, frames))
            r[f"hours_{key}"] = len(frames) * 0.08 / 3600
        r.update(positives=len(positives), confusables=len(near),
                 clips={p.name: len(list(p.glob("*.wav"))) for p in sorted((root / "train").iterdir())})
        results[name] = {k: int(v) if isinstance(v, np.integer) else v for k, v in r.items()}
        print(f"📏 {wakelib.phrase(name)}: {results[name]}", flush=True)
    return results


def real_takes(out: Path, name: str, folder: Path) -> None:
    """Misses on your own recordings (16 kHz or not), one « Hé <name> » per file."""
    from openwakeword.model import Model
    slug = wakelib.slug(name)
    model = Model(wakeword_models=[str(out / f"{slug}.onnx")], inference_framework="onnx")
    scores = {}
    for path in sorted(folder.glob("*.wav")):
        x, rate = sf.read(path, dtype="float32", always_2d=True)
        scores[path.name] = heard(model, (to16k(x[:, 0], rate) * 32767).astype(np.int16))[slug]
    missed = [k for k, s in scores.items() if s < wakelib.THRESHOLD]
    print(f"real takes of {wakelib.phrase(name)}: {len(missed)}/{len(scores)} missed {missed}")


# ── your own voice ─────────────────────────────────────────────────────────
# The takes never leave this machine: no call is made on them, and neither they
# nor the model they give belong in git.

CURVE = (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95)


def read_take(path: Path) -> np.ndarray:
    x, rate = sf.read(path, dtype="float32", always_2d=True)
    return to16k(x[:, 0], rate)


def own_takes(folder: Path) -> tuple:
    """(trained on, held out, dropped): the split is made before anything is augmented."""
    names = [p.name for p in folder.glob("*.wav")]
    train_names, held_names = wakelib.split_takes(names)
    spans = {n: wakelib.speech_span(read_take(folder / n), RATE) for n in names}
    dropped = sorted(n for n in names if spans[n] is None)
    cut = {n: read_take(folder / n)[max(0, spans[n][0] - 800):spans[n][1] + 800]
           for n in train_names if spans[n]}
    return cut, [folder / n for n in held_names if spans[n]], dropped


def voice_features(ext, takes: dict, copies: int, babble: np.ndarray) -> np.ndarray:
    """Each take worn many ways: speed, room, noise, level."""
    rng = np.random.default_rng(2)
    blocks = []
    for name in sorted(takes):
        x = takes[name] / max(1e-4, float(np.abs(takes[name]).max())) * 0.9
        blocks.append(window_features(ext, np.stack(
            [augment(x, rng, babble, snr=(3.0, 30.0), clean=0.35, level=(0.01, 0.8))
             for _ in range(copies)])))
    return np.concatenate(blocks)


def compare(work: Path, ext, name: str, models: list, held: list, every: list,
            babble: np.ndarray) -> dict:
    """The same held-out takes and the same hours of audio through each model."""
    import onnxruntime as ort
    from openwakeword.model import Model
    streams = {"fr": speech_frames(work, ext, "test"), "en": np.load(work / "validation.npy")}
    root = work / "clips" / wakelib.slug(name)
    synth, near = load_clips(root / "held"), load_clips(root / "near-held")
    results = {}
    for path in models:
        model = Model(wakeword_models=[str(path)], inference_framework="onnx")
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])

        def best(pcm):
            return heard(model, pcm)[path.stem]

        def score(x):
            return session.run(None, {"input": x})[0][:, 0]

        def pcm(x):
            return (x * 32767).astype(np.int16)

        rng = np.random.default_rng(1)
        r = {"held": {p.name: best(pcm(read_take(p))) for p in held},
             "all": {p.name: best(pcm(read_take(p))) for p in every}}
        noisy = [best(augment(read_take(p), rng, babble, snr=(5.0, 15.0), clean=0.0))
                 for p in held for _ in range(10)]
        r["noisy"] = [sum(s < wakelib.THRESHOLD for s in noisy), len(noisy)]
        r["synth"] = [sum(best(utterance(x, rng, babble, False)) < wakelib.THRESHOLD for _, x in synth),
                      len(synth)]
        r["near"] = [sum(best(utterance(x, rng, babble, False)) >= wakelib.THRESHOLD for _, x in near),
                     len(near)]
        scores = {k: stream_scores(score, f) for k, f in streams.items()}
        r["hours"] = {k: len(f) * 0.08 / 3600 for k, f in streams.items()}
        r["curve"] = [{"threshold": t,
                       "missed": sum(s < t for s in r["held"].values()),
                       **{f"fa_{k}": wakelib.count_detections(v, t) for k, v in scores.items()}}
                      for t in CURVE]
        results[path.stem] = r
        print(f"📏 {path.stem} done", flush=True)
    return results


def train_voice(args, work: Path, ext, name: str, babble: np.ndarray) -> None:
    takes, held, dropped = own_takes(args.voice)
    print(f"   {len(takes)} takes trained on, {len(held)} held out, {len(dropped)} dropped {dropped}",
          flush=True)
    french = speech_frames(work, ext, "train")
    dev = speech_frames(work, ext, "dev")
    pos = clip_features(work, ext, name, "train", 5, babble)
    near = clip_features(work, ext, name, "near-train", 3, babble)
    voice = voice_features(ext, takes, args.voice_copies, babble)
    print(f"   positives: {len(pos)} synthetic, {len(voice)} from your takes; near words: {len(near)}",
          flush=True)
    net = train(pos, near, french, acav_subset(work, args.acav_rows), args.steps, voice=voice)
    path = args.out / f"{wakelib.slug(name)}_voix.onnx"
    threshold = export(net, dev, path, args.fa_target)
    if args.soften:
        soften(path, args.soften)
    print(f"✅ {path} (threshold on the dev speech: {threshold:.5f}, moved to 0.5;"
          f" {args.soften} logit given back)", flush=True)
    old = args.out / f"{wakelib.slug(name)}.onnx"
    results = compare(work, ext, name, [p for p in (old, path) if p.exists()], held,
                      sorted(args.voice.glob("*.wav")), babble)
    stored = work / f"{wakelib.slug(name)}_voix.json"
    stored.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    text = wakelib.voice_report(results, dropped, len(takes), args.soften)
    stored.with_suffix(".md").write_text(text, encoding="utf-8")
    print(text)


# ── all together ───────────────────────────────────────────────────────────

def costs_of(spent: dict) -> dict:
    """What the cloud voices cost, from what the calls reported."""
    out = {}
    if s := spent.get("openai_seconds"):
        out["OpenAI"] = f"{s / 60:.1f} min d'audio, environ {s / 60 * 0.015:.3f} $ (0,015 $/min annoncé, estimé)"
    if "gemini_out" in spent:
        usd = (0.50 * spent["gemini_in"] + 6.0 * spent["gemini_out"]) / 1e6
        out["Gemini"] = (f"{spent['gemini_in']} jetons en entrée, {spent['gemini_out']} en sortie ({GEMINI_MODEL}),"
                         f" environ {usd:.3f} $ (tarif Cloud 2026 relevé, 0,50 et 6 $/M)")
    out["ElevenLabs"] = (f"{spent['elevenlabs_chars']} caractères" if spent.get("elevenlabs_chars")
                         else "0 (aucun clip produit)")
    out["Piper"] = "0 (local)"
    return out


def main() -> int:
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="+", help="the name, without « Hé »")
    ap.add_argument("--say", help="spelling handed to the voices if they misread the name (one name only)")
    ap.add_argument("--out", type=Path, default=data / "loquivox" / "wake", help="where the .onnx go")
    ap.add_argument("--work", type=Path, default=data / "loquivox-wakeword", help="downloads and clips")
    ap.add_argument("--no-cloud", action="store_true", help="Piper only: nothing sent, nothing spent")
    ap.add_argument("--acav-rows", type=int, default=1_000_000, help="negative windows (2000 h: 5625000)")
    ap.add_argument("--steps", type=int, default=12_000)
    ap.add_argument("--report", type=Path, help="write the Markdown report there")
    ap.add_argument("--real", type=Path, help="only measure the model on your own takes (a folder of .wav)")
    ap.add_argument("--voice", type=Path, help="train with your own takes (a folder of .wav, 10 per style):"
                    " writes <name>_voix.onnx and compares it with <name>.onnx (one name only)")
    ap.add_argument("--voice-copies", type=int, default=200, help="augmented windows per take")
    ap.add_argument("--fa-target", type=float, default=TARGET_FA_PER_HOUR,
                    help="false wakes per hour the threshold is calibrated to (with --voice)")
    ap.add_argument("--soften", type=float, default=0.0,
                    help="logits of that calibration given back to <name>_voix.onnx: read the curve of the report")
    args = ap.parse_args()
    if args.say and len(args.names) > 1:
        ap.error("--say goes with a single name")
    if args.voice:
        if len(args.names) > 1:
            ap.error("--voice goes with a single name")
        if len(list(args.voice.glob("*.wav"))) < 30:
            ap.error(f"--voice: fewer than 30 takes in {args.voice}")
    if args.real:
        for name in args.names:
            real_takes(args.out, name, args.real)
        return 0

    work: Path = args.work
    work.mkdir(parents=True, exist_ok=True)
    ledger = work / "spent.json"
    book = json.loads(ledger.read_text()) if ledger.exists() else {}
    spent, notes = book.get("spent", {}), set(book.get("notes", []))

    print("1/4 assets", flush=True)
    assets(work, args.acav_rows)
    print("2/4 voices", flush=True)
    for name in args.names:
        print(f"  {wakelib.phrase(name)}", flush=True)
        say_as = args.say or wakelib.phrase(name)
        piper_clips(work, name, say_as, notes)
        if not args.no_cloud:
            try:
                cloud_clips(work, name, say_as, spent, notes)
            finally:                               # what was paid is written down, even on a crash
                ledger.write_text(json.dumps({"spent": spent, "notes": sorted(notes)}))
        ledger.write_text(json.dumps({"spent": spent, "notes": sorted(notes)}))

    print("3/4 features and training", flush=True)
    ext = extractor()
    babble = mls_audio(work, "train")
    if args.voice:
        train_voice(args, work, ext, args.names[0], babble)
        return 0
    french = speech_frames(work, ext, "train")
    dev = speech_frames(work, ext, "dev")
    acav = acav_subset(work, args.acav_rows)
    for name in args.names:
        pos = clip_features(work, ext, name, "train", 5, babble)
        near = clip_features(work, ext, name, "near-train", 3, babble)
        net = train(pos, near, french, acav, args.steps)
        path = args.out / f"{wakelib.slug(name)}.onnx"
        threshold = export(net, dev, path)
        print(f"✅ {path} (threshold on the dev speech: {threshold:.5f}, moved to 0.5)", flush=True)

    print("4/4 measures", flush=True)
    stored = work / "results.json"
    results = json.loads(stored.read_text()) if stored.exists() else {}
    results.update(measure(work, args.out, ext, args.names, babble))
    stored.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    text = wakelib.report(results, costs_of(spent), sorted(notes))
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
