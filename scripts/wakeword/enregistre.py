#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "sounddevice"]
# ///
"""
Prises de voix pour un mot d'éveil. Tout reste sur cette machine, hors de git.

    uv run scripts/wakeword/enregistre.py [nom] [combien]
"""
import os, sys, time, wave
from pathlib import Path
import numpy as np
import sounddevice as sd

RATE, SEC = 16000, 2.4
name = sys.argv[1] if len(sys.argv) > 1 else "vega"
count = int(sys.argv[2]) if len(sys.argv) > 2 else 60
data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
out = data / "loquivox-wakeword" / "real" / name
out.mkdir(parents=True, exist_ok=True)
STYLES = ["normalement", "normalement, un peu plus loin du micro", "vite", "doucement, à voix basse",
          "fort, comme de l'autre bout de la pièce", "en tournant la tête"]
bip = (0.15 * np.sin(2 * np.pi * 880 * np.arange(int(0.12 * RATE)) / RATE)).astype("float32")
kept, tries = 0, 0
print(f"{count} prises : dis « Hé {name.capitalize() if name != 'vega' else 'Véga'} » UNE fois après chaque bip. Ctrl+C pour arrêter, les prises sont gardées.", flush=True)
try:
    while kept < count and tries < count * 2:
        if kept % 10 == 0:
            print(f"\n→ Maintenant, dis-le {STYLES[kept // 10 % len(STYLES)]}.", flush=True)
            time.sleep(3)
        tries += 1
        sd.play(bip, RATE, blocking=True)
        time.sleep(0.15)   # le bip ne doit pas finir dans la prise
        x = sd.rec(int(SEC * RATE), samplerate=RATE, channels=1, dtype="float32", blocking=True)[:, 0]
        frames = np.sqrt((x[: len(x) // 320 * 320].reshape(-1, 320) ** 2).mean(1))
        peak, voice, room = np.abs(x).max(), np.percentile(frames, 95), np.percentile(frames, 10)
        if peak > 0.99 or voice < max(0.004, 2.5 * room):
            print("  ✗ " + ("trop fort (saturé)" if peak > 0.99 else "je n'ai rien entendu") + ", on recommence", flush=True)
            continue
        with wave.open(str(out / f"{int(time.time() * 1000)}.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
            w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        kept += 1
        print(f"  ✓ {kept}/{count}", flush=True)
except KeyboardInterrupt:
    pass
print(f"\n{kept} prises gardées, {len(list(out.glob('*.wav')))} en tout dans {out}")
