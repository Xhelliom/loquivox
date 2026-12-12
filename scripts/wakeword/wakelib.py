"""
The pure half of ``train_wakeword.py``: phrases, voice split, detection
counting and the report. Standard library and numpy only, so it is tested
without torch (``tests/test_wakeword_training.py``).
"""
from __future__ import annotations

import hashlib
import math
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
