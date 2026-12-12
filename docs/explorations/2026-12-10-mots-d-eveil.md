# Mots d'éveil « Hé <nom> » — mesures

**Nature de l'audio.** Les ratés et les mots proches sont mesurés sur de la **synthèse** (voix jamais vues à l'entraînement) : ce n'est pas une mesure avec une vraie voix, un vrai micro ni une vraie pièce. Les faux réveils sont mesurés sur de l'audio **réel** enregistré (livres lus en français, MLS ; mélange anglais et musique d'openWakeWord), pas sur un bureau. Seuil de Loquivox : 0,5.

| Phrase | Voix d'entraînement (clips) | Ratés, calme | Ratés, bruit et écho | Faux réveils/h, français | Faux réveils/h, anglais et musique | Réveils sur mots proches |
|---|---|---|---|---|---|---|
| Hé Orion | gemini 106, openai 144, piper 750 | 7,3 % (7/96) | 20,8 % (20/96) | 0,10 (1 en 9,9 h) | 0,19 (2 en 10,7 h) | 0/300 |
| Hé Alyx | gemini 75, openai 144, piper 750 | 10,3 % (8/78) | 29,5 % (23/78) | 0,40 (4 en 9,9 h) | 0,65 (7 en 10,7 h) | 3/277 |
| Hé Zéphyr | openai 142, piper 750 | 16,2 % (13/80) | 27,5 % (22/80) | 0,00 (0 en 9,9 h) | 0,19 (2 en 10,7 h) | 1/273 |
| Hé Véga | openai 140, piper 750 | 12,5 % (10/80) | 23,8 % (19/80) | 0,10 (1 en 9,9 h) | 0,09 (1 en 10,7 h) | 2/434 |
| Hé Loqui | openai 144, piper 750 | 10,3 % (8/78) | 30,8 % (24/78) | 0,00 (0 en 9,9 h) | 0,09 (1 en 10,7 h) | 3/421 |
| Hé Loquivox | gemini 3, openai 139, piper 750 | 0,0 % (0/78) | 6,4 % (5/78) | 0,40 (4 en 9,9 h) | 0,37 (4 en 10,7 h) | 4/413 |

Ratés en calme, par type de voix (voix jamais vues à l'entraînement) :

| Phrase | piper | openai | gemini | elevenlabs |
|---|---|---|---|---|
| Hé Orion | 50 % (4/8) | 5 % (3/64) | 0 % (0/24) | — |
| Hé Alyx | 36 % (5/14) | 5 % (3/64) | — | — |
| Hé Zéphyr | 81 % (13/16) | 0 % (0/64) | — | — |
| Hé Véga | 62 % (10/16) | 0 % (0/64) | — | — |
| Hé Loqui | 53 % (8/15) | 0 % (0/63) | — | — |
| Hé Loquivox | 0 % (0/16) | 0 % (0/62) | — | — |

## Face à la cible

Cible de l'exploration du 27/10 : ≤ 0,5 faux réveil/h et ≤ 10 % de ratés. Hors cible :

- Hé Orion : ratés en bruit 20,8 %
- Hé Alyx : ratés en calme 10,3 %, ratés en bruit 29,5 %, faux réveils anglais et musique 0,65/h
- Hé Zéphyr : ratés en calme 16,2 %, ratés en bruit 27,5 %
- Hé Véga : ratés en calme 12,5 %, ratés en bruit 23,8 %
- Hé Loqui : ratés en calme 10,3 %, ratés en bruit 30,8 %

Aucune : Hé Loquivox.

## Coût des voix cloud

- OpenAI : 43.0 min d'audio, environ 0.646 $ (0,015 $/min annoncé, estimé)
- Gemini : 916 jetons en entrée, 4663 en sortie (gemini-3.8-flash-lite-tts), environ 0.028 $ (tarif Cloud 2026 relevé, 0,50 et 6 $/M)
- ElevenLabs : 0 (aucun clip produit)
- Piper : 0 (local)

## Réserves

- elevenlabs, Hé Alyx, Hé Orion, Hé Zéphyr : aucun clip (HTTP 401 : la clé n'a pas la permission text_to_speech)
- elevenlabs, Hé Loqui : 0 clips sur 96, 4 appels en échec, arrêté (HTTP 401 : The API key you used is missing the permission text_to_speech to execute this operation.)
- elevenlabs, Hé Loquivox : 0 clips sur 96, 4 appels en échec, arrêté (HTTP 401 : The API key you used is missing the permission text_to_speech to execute this operation.)
- elevenlabs, Hé Véga : 0 clips sur 96, 4 appels en échec, arrêté (HTTP 401 : The API key you used is missing the permission text_to_speech to execute this operation.)
- gemini, Hé Alyx, Hé Orion, Hé Zéphyr : voix incomplètes, quota dépassé (HTTP 429) et délais réseau dépassés
- gemini, Hé Loqui : 0 clips sur 240, 8 appels en échec, arrêté (HTTP 429 : quota dépassé)
- gemini, Hé Loquivox : 3 clips sur 240, 8 appels en échec, arrêté (<urlopen error _ssl.c:999: The handshake operation timed out>)
- gemini, Hé Véga : 0 clips sur 240, 8 appels en échec, arrêté (HTTP 429 : quota dépassé)
- piper, tous les noms : seules tom et gilles sont mises de côté (deux voix, 16 clips au plus) ; la colonne « piper » des ratés est donc peu fiable
- coût : les quelques appels d'essai faits hors du script, et ceux d'une passe interrompue en cours de nom, ne sont pas comptés

## Licences, avant tout partage

Rien n'est publié ; les modèles restent sur cette machine.

| Source | Licence | Ce que ça implique |
|---|---|---|
| Piper — siwis (voix) | CC-BY 4.0 | attribution |
| Piper — upmc (voix) | CC-BY-SA 4.0 | attribution, partage à l'identique |
| Piper — tom (voix) | AGPLv3 | licence du jeu de données ; effet sur un modèle entraîné non tranché |
| Piper — gilles (voix) | CC0 | libre |
| OpenAI TTS (gpt-4o-mini-tts) | conditions d'utilisation OpenAI | les sorties nous appartiennent ; interdit de développer un modèle concurrent d'OpenAI ; voix de synthèse à signaler |
| Google Gemini TTS | conditions de l'API Gemini | interdit de développer un modèle concurrent ; audio marqué SynthID |
| ElevenLabs | conditions ElevenLabs | selon la formule du compte : à relire avant tout partage |
| openWakeWord, traits ACAV100M et validation (négatifs) | CC-BY-NC-SA 4.0 | **non commercial**, partage à l'identique : vaut pour les modèles obtenus |
| MLS français, OpenSLR 94 (parole réelle : négatifs et faux réveils) | CC-BY 4.0 | attribution |
| openWakeWord (code et extracteur de traits Google speech_embedding) | Apache 2.0 | attribution |

Ces modèles n'ont utilisé aucun audio ElevenLabs.
