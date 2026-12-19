"""
Active-listening judge bench: French phrases meant for the companion or not
(``listen_cases.py``), everything local.

    python tests/bench_listen.py                     # the wording rules
    python tests/bench_listen.py --model X.gguf      # the local model too (llama-server)

``DEV`` is what was tuned on; read ``BLIND``.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from listen_cases import BLIND, DEV, HELD_OUT  # noqa: E402
from loquivox.services import addressee  # noqa: E402


def score(judge, cases) -> dict:
    fp = fn = 0
    wrong = []
    for text, last, want in cases:
        got = judge(text, last)[0]
        fp += got and not want
        fn += want and not got
        if got != want:
            wrong.append((want, text))
    yes = sum(c[2] for c in cases)
    return {"false_wakes": fp, "no": len(cases) - yes, "missed": fn, "yes": yes, "wrong": wrong}


def main() -> int:
    args = argparse.ArgumentParser()
    args.add_argument("--model", help="GGUF file for llama-server")
    args.add_argument("-v", action="store_true", help="list the wrong verdicts")
    args = args.parse_args()
    judges = {"règles": addressee.rules}
    if args.model:
        addressee.start(args.model)
        for _ in range(360):
            if addressee._ready or addressee._proc is None:
                break
            time.sleep(0.5)
        if not addressee._ready:
            print("the local judge did not come up")
            return 1
        judges["modèle"] = addressee.judge
        judges["modèle ET règles"] = lambda t, l: (addressee.judge(t, l)[0] and addressee.rules(t, l)[0], "")
    try:
        for name, judge in judges.items():
            for label, cases in (("DEV", DEV), ("HELD_OUT", HELD_OUT), ("BLIND", BLIND)):
                t0 = time.monotonic()
                r = score(judge, cases)
                ms = (time.monotonic() - t0) / len(cases) * 1000
                print(f"{name:18} {label:9} faux réveils {r['false_wakes']}/{r['no']} "
                      f"({r['false_wakes'] / r['no']:.0%}) · ratés {r['missed']}/{r['yes']} "
                      f"({r['missed'] / r['yes']:.0%}) · {ms:.0f} ms")
                if args.v:
                    for want, text in r["wrong"]:
                        print(f"     {'raté ' if want else 'réveil'} {text}")
    finally:
        addressee.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
