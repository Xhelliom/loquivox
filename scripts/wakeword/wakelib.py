"""
The pure half of ``train_wakeword.py``: phrases, voice split, detection
counting and the report. Standard library and numpy only, so it is tested
without torch (``tests/test_wakeword_training.py``).
"""
from __future__ import annotations

import hashlib
import math
import random
import re
import unicodedata

import numpy as np

#: Presence scores 80 ms frames and ignores a second wake for 2 s
REFRACTORY_FRAMES = 25
THRESHOLD = 0.5

OPENAI_VOICES = ("alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx",
                 "sage", "shimmer", "verse", "marin", "cedar")
GEMINI_VOICES = (
    "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe",
    "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome",
    "Algenib", "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux",
    "Pulcherrima", "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia",
    "Sadaltager", "Sulafat")
#: piper-voices path (under fr/fr_FR/) → number of speakers. Not ``mls`` nor
#: ``mls_1840``: on a phrase this short they babble (checked by transcription).
PIPER_VOICES = {"siwis/medium": 1, "upmc/medium": 2, "tom/medium": 1, "gilles/low": 1}

#: close to « Hé <quelque chose> » without being any of our names
_COMMON = (
    "Hé", "Hé toi", "Hé oh", "Hé là", "Hé dis donc", "Hé bien", "Hé non", "Et alors",
    "Et puis", "Et voilà", "Eh oui", "Hé Julie", "Hé Martin", "Hé Alexa", "Et après",
    "Et aussi", "Hé regarde", "Et à midi", "Et hop", "Écoute", "Et demain", "Hé les gars",
)
_NEAR = {
    "Alyx": ("Hé Alex", "Hé Alice", "Et Félix", "Hé Élise", "Et l'hélice", "Allez", "Et à Nice"),
    "Orion": ("Hé Marion", "Et au rayon", "À l'horizon", "Hé Adrien", "Et on y va", "Oignon", "Hé Florian"),
    "Zéphyr": ("Et c'est fini", "Et ses fils", "Hé Zéphirin", "Et ça suffit", "Et c'est pire", "Des fils", "Hé Céphise"),
    "Véga": ("Et les gars", "Hé Vera", "Végétal", "Et voilà quoi", "Hé Régis", "Et Léa", "Hé ben ça"),
    "Loqui": ("Hé Lucie", "Hé Rocky", "Et le kiwi", "Hé Lucky", "Et le quai", "Et l'eau qui coule", "Hé loulou"),
    "Loquivox": ("La boîte vocale", "Et l'eau qui vole", "Il est loquace", "L'équivoque", "Et le coq y voit",
                 "Le kiwi et la voix", "Hé Rocky"),
}
#: the same address said shorter or longer: never a negative for one another
_SAME = ({"Loqui", "Loquivox"},)


def phrase(name: str) -> str:
    return f"Hé {name}"


def slug(name: str) -> str:
    """The file name, which is also the label openWakeWord reports."""
    plain = unicodedata.normalize("NFKD", phrase(name)).encode("ascii", "ignore").decode()
    return "_".join(plain.lower().split())


def confusables(name: str) -> list:
    """Phrases the model of ``name`` must stay quiet on."""
    skip = next((group for group in _SAME if name in group), {name})
    others = [phrase(n) for n in _NEAR if n not in skip]
    banned = {phrase(n) for n in skip}
    return [p for p in dict.fromkeys([*_COMMON, *others, *_NEAR.get(name, ())]) if p not in banned]


def split_voices(voices, share: float = 0.25) -> tuple:
    """(trained on, held out for measuring). By hash, so it never moves between runs."""
    ranked = sorted(voices, key=lambda v: hashlib.sha256(v.encode()).digest())
    n = math.ceil(len(ranked) * share) if len(ranked) > 1 else 0
    return ranked[n:], ranked[:n]


def split_takes(names, block: int = 10, share: float = 0.25) -> tuple:
    """
    (trained on, held out) of your own takes. The takes come in blocks of
    ``block`` per speaking style, in name order: each block gives its share,
    rounded so that the total is the share of all. By hash, so it never moves.
    """
    ordered = sorted(names)
    train, held = [], []
    for start in range(0, len(ordered), block):
        chunk = sorted(ordered[start:start + block], key=lambda n: hashlib.sha256(n.encode()).digest())
        n = math.floor((start + len(chunk)) * share + 0.5) - math.floor(start * share + 0.5)
        held += chunk[:n]
        train += chunk[n:]
    return sorted(train), sorted(held)


def _index(path) -> int | None:
    found = re.search(r"_(\d+)\.wav$", path.name)
    return int(found[1]) if found else None


def clip_indices(folder) -> set:
    """The clip numbers already rendered in ``folder``, whichever voice said them."""
    return {i for p in folder.glob("*.wav") if (i := _index(p)) is not None}


def purge_duplicates(folder) -> int:
    """One clip per number: the oldest stays. Returns how many were removed."""
    seen, removed = set(), 0
    for path in sorted(folder.glob("*.wav"), key=lambda p: (p.stat().st_mtime_ns, p.name)):
        i = _index(path)
        if i in seen:
            path.unlink()
            removed += 1
        elif i is not None:
            seen.add(i)
    return removed


def near_plan(name: str, part: str, count: int, voices, done: set) -> list:
    """(number, voice) of the near-word clips still to render. A number's voice never moves."""
    return [(i, random.Random(f"{name}:{part}:{i}").choice(voices))
            for i in range(count) if i not in done]


def speech_span(x, rate: int) -> tuple | None:
    """
    (first sample, end) of the phrase in a take: the longest stretch of sound,
    low rumbles and clicks aside. None for a take with nothing in it.
    """
    hop = rate // 100
    sharp = np.diff(np.asarray(x, dtype=np.float64), prepend=0.0)     # thumps are low
    frames = sharp[:len(sharp) // hop * hop].reshape(-1, hop)
    energy = np.sqrt((frames ** 2).mean(axis=1))
    floor, top = np.percentile(energy, 10), np.percentile(energy, 98)
    if top < 2.5 * floor:
        return None
    loud = np.flatnonzero(energy > floor + 0.15 * (top - floor))
    spans = [[int(loud[0]), int(loud[0]) + 1]]
    for i in loud[1:]:
        if i - spans[-1][1] <= 15:            # the closure of the « g » is not an end
            spans[-1][1] = int(i) + 1
        else:
            spans.append([int(i), int(i) + 1])
    start, end = max(spans, key=lambda s: s[1] - s[0])
    return (start * hop, end * hop) if end - start >= 15 else None


def count_detections(scores, threshold: float = THRESHOLD) -> int:
    """Wakes Loquivox would have done on these per-frame scores."""
    count, last = 0, -REFRACTORY_FRAMES
    for i in np.flatnonzero(np.asarray(scores) >= threshold):
        if i - last >= REFRACTORY_FRAMES:
            count, last = count + 1, int(i)
    return count


def calibrate(logits, allowed: int) -> float:
    """The smallest shift (≥ 0) of the logit that leaves at most ``allowed`` wakes at 0.5."""
    shift = 0.0
    while count_detections(np.asarray(logits) - shift, 0.0) > allowed:
        shift += 0.25
    return shift


def reason(error: str) -> str:
    """One line out of an API error: its status and the message inside its JSON."""
    message = re.search(r'"message":\s*"([^"]+)', error)      # the body may be cut short
    text = f"{error.split(':')[0]} : {message[1]}" if message else error
    return " ".join(text.split())[:160]


FAMILIES = ("piper", "openai", "gemini", "elevenlabs")

SOURCES = (
    ("Piper — siwis (voix)", "CC-BY 4.0", "attribution"),
    ("Piper — upmc (voix)", "CC-BY-SA 4.0", "attribution, partage à l'identique"),
    ("Piper — tom (voix)", "AGPLv3", "licence du jeu de données ; effet sur un modèle entraîné non tranché"),
    ("Piper — gilles (voix)", "CC0", "libre"),
    ("OpenAI TTS (gpt-4o-mini-tts)", "conditions d'utilisation OpenAI",
     "les sorties nous appartiennent ; interdit de développer un modèle concurrent d'OpenAI ; "
     "voix de synthèse à signaler"),
    ("Google Gemini TTS", "conditions de l'API Gemini",
     "interdit de développer un modèle concurrent ; audio marqué SynthID"),
    ("ElevenLabs", "conditions ElevenLabs", "selon la formule du compte : à relire avant tout partage"),
    ("openWakeWord, traits ACAV100M et validation (négatifs)", "CC-BY-NC-SA 4.0",
     "**non commercial**, partage à l'identique : vaut pour les modèles obtenus"),
    ("MLS français, OpenSLR 94 (parole réelle : négatifs et faux réveils)", "CC-BY 4.0", "attribution"),
    ("openWakeWord (code et extracteur de traits Google speech_embedding)", "Apache 2.0", "attribution"),
)


def _fr(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def report(results: dict, costs: dict, notes: list) -> str:
    """The measurements and licences, in Markdown. ``results``: name → counts."""
    lines = [
        "# Mots d'éveil « Hé <nom> » — mesures",
        "",
        "**Nature de l'audio.** Les ratés et les mots proches sont mesurés sur de la **synthèse**"
        " (voix jamais vues à l'entraînement) : ce n'est pas une mesure avec une vraie voix, un vrai"
        " micro ni une vraie pièce. Les faux réveils sont mesurés sur de l'audio **réel**"
        " enregistré (livres lus en français, MLS ; mélange anglais et musique d'openWakeWord),"
        f" pas sur un bureau. Seuil de Loquivox : {_fr(THRESHOLD, 1)}.",
        "",
        "| Phrase | Voix d'entraînement (clips) | Ratés, calme | Ratés, bruit et écho"
        " | Faux réveils/h, français | Faux réveils/h, anglais et musique | Réveils sur mots proches |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        clips = ", ".join(f"{k} {v}" for k, v in r["clips"].items())
        n = r["positives"]
        lines.append(
            f"| {phrase(name)} | {clips} | {_fr(100 * r['misses'] / n, 1)} % ({r['misses']}/{n})"
            f" | {_fr(100 * r['misses_noisy'] / n, 1)} % ({r['misses_noisy']}/{n})"
            f" | {_fr(r['fa_fr'] / r['hours_fr'])} ({r['fa_fr']} en {_fr(r['hours_fr'], 1)} h)"
            f" | {_fr(r['fa_en'] / r['hours_en'])} ({r['fa_en']} en {_fr(r['hours_en'], 1)} h)"
            f" | {r['confused']}/{r['confusables']} |")
    lines += ["", "Ratés en calme, par type de voix (voix jamais vues à l'entraînement) :", "",
              "| Phrase | " + " | ".join(FAMILIES) + " |", "|---|" + "---|" * len(FAMILIES)]
    for name, r in results.items():
        cells = []
        for fam in FAMILIES:
            miss, total = r.get("by_family", {}).get(fam, (0, 0))
            cells.append(f"{_fr(100 * miss / total, 0)} % ({miss}/{total})" if total else "—")
        lines.append(f"| {phrase(name)} | " + " | ".join(cells) + " |")
    lines += ["", "## Face à la cible", "",
              "Cible de l'exploration du 27/10 : ≤ 0,5 faux réveil/h et ≤ 10 % de ratés. Hors cible :", ""]
    reached = []
    for name, r in results.items():
        over = [f"ratés {label} {_fr(100 * r[key] / r['positives'], 1)} %"
                for key, label in (("misses", "en calme"), ("misses_noisy", "en bruit"))
                if r[key] > 0.10 * r["positives"]]
        over += [f"faux réveils {label} {_fr(r['fa_' + key] / r['hours_' + key])}/h"
                 for key, label in (("fr", "français"), ("en", "anglais et musique"))
                 if r["fa_" + key] > 0.5 * r["hours_" + key]]
        if over:
            lines.append(f"- {phrase(name)} : {', '.join(over)}")
        else:
            reached.append(phrase(name))
    lines += ["", f"Aucune : {', '.join(reached)}." if reached else "Tous les noms manquent au moins une cible."]
    lines += ["", "## Coût des voix cloud", ""]
    lines += [f"- {k} : {v}" for k, v in costs.items()] or ["- aucun appel cloud"]
    if notes:
        lines += ["", "## Réserves", ""] + [f"- {n}" for n in notes]
    lines += ["", "## Licences, avant tout partage", "",
              "Rien n'est publié ; les modèles restent sur cette machine.", "",
              "| Source | Licence | Ce que ça implique |", "|---|---|---|"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in SOURCES]
    if not any("elevenlabs" in r["clips"] or "elevenlabs" in r.get("by_family", {}) for r in results.values()):
        lines += ["", "Ces modèles n'ont utilisé aucun audio ElevenLabs."]
    return "\n".join(lines) + "\n"


def voice_report(results: dict, dropped: list, trained: int, softened: float = 0.0) -> str:
    """Old and new model on the same held-out takes, in Markdown. ``results``: model → measures."""
    names = list(results)
    first = results[names[0]]
    held = len(first["held"])
    lines = ["# Mot d'éveil avec ta voix — comparaison", "",
             f"{trained} prises à l'entraînement, **{held} mises de côté** (jamais vues), "
             f"{len(dropped)} écartées{' : ' + ', '.join(dropped) if dropped else ''}. "
             f"Seuil de Loquivox : {_fr(THRESHOLD, 1)}.", "",
             *([f"Le nouveau modèle est rendu plus sensible que son calage ({_fr(softened)} logit, "
                "`--soften`) : la valeur est choisie sur les faux réveils de ces mêmes corpus.", ""]
               if softened else []),
             "| Mesure | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]

    def row(label, cell):
        lines.append(f"| {label} | " + " | ".join(cell(results[n]) for n in names) + " |")

    def missed(scores):
        n = sum(s < THRESHOLD for s in scores.values())
        return f"{n}/{len(scores)} ({_fr(100 * n / len(scores), 0)} %)"

    def fa(r, key):
        count = next(c for c in r["curve"] if c["threshold"] == THRESHOLD)[f"fa_{key}"]
        return f"{_fr(count / r['hours'][key])}/h ({count} en {_fr(r['hours'][key], 1)} h)"

    row("Ratés, prises mises de côté", lambda r: missed(r["held"]))
    row("Ratés, les mêmes + bruit et écho ajoutés", lambda r: f"{r['noisy'][0]}/{r['noisy'][1]}")
    row("Score médian, prises mises de côté", lambda r: _fr(float(np.median(list(r["held"].values())))))
    row("Faux réveils, français (MLS test)", lambda r: fa(r, "fr"))
    row("Faux réveils, anglais et musique", lambda r: fa(r, "en"))
    row("Ratés, voix de synthèse jamais vues", lambda r: f"{r['synth'][0]}/{r['synth'][1]}")
    row("Réveils sur mots proches", lambda r: f"{r['near'][0]}/{r['near'][1]}")
    row("Toutes les prises (dont celles d'entraînement)", lambda r: missed(r["all"]))
    lines += ["", "## Scores des prises mises de côté", "",
              "| Prise | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for take in first["held"]:
        row(take, lambda r: _fr(r["held"][take]))
    lines += ["", "## Courbe ratés / faux réveils par heure (français ; anglais et musique)", "",
              "| Seuil | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for i, point in enumerate(first["curve"]):
        row(_fr(point["threshold"]), lambda r: (
            f"{r['curve'][i]['missed']}/{held} ratés ; {_fr(r['curve'][i]['fa_fr'] / r['hours']['fr'])}"
            f" ; {_fr(r['curve'][i]['fa_en'] / r['hours']['en'])}"))
    return "\n".join(lines) + "\n"
