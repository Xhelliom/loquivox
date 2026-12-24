# Notes de réunion — cadrage (24/12/2026)

**Question** : en mode réunion, Loquivox écoute et rend à la fin des notes
(décisions, actions), sans trahir les personnes qu'il entend. Comment, et qu'est-ce
qui reste à trancher ?

Marques : **[M]** mesuré ici (son synthétique ou libre, nœuds virtuels, jamais le
micro réel) · **[L]** lu, avec la source · **[S]** supposé ou extrapolé.

## En deux minutes

- **C'est faisable sur cette machine.** PipeWire donne « moi » (micro) et « les
  autres » (sortie son) en deux pistes, sans toucher à l'appel **[M]**.
- **Transcription locale** : `small` se trompe sur 11 % des mots (français lu),
  `base` sur 24 %. 30 min de parole ≈ 11 à 13 min de calcul processeur, machine
  déjà chargée **[M, extrapolé]**. En transcrivant au fil de l'eau, les notes
  sont prêtes peu après la fin **[S]**.
- **Rien n'est à réutiliser les yeux fermés** : la dictée part aujourd'hui chez
  OpenAI, la capture actuelle baisse le son de l'appel, et le moteur local perd
  plus de la moitié d'un fichier long **[M]**.
- **La carte graphique ne compte pas pour la v1** : inutilisable aujourd'hui, et
  le `whisper-cli` livré ne sait pas s'en servir.
- **La loi** : enregistrer des collègues sans les prévenir n'est pas permis par
  le RGPD, même si le son ne sort pas et même effacé aussitôt **[L + avis à
  prendre]**.

Recommandation : démarrage et arrêt **à la main**, deux pistes, transcription
locale au fil de l'eau, son effacé, pas de séparation des autres entre eux,
rappel « prévenez-les » obligatoire. Cinq choix à la fin.

## 1. Sources du son

Banc : `python tests/bench_meeting_audio.py` (PipeWire 1.6.12 et WirePlumber
0.5.21 dans une bulle sans carte son ; un « navigateur » factice, de la musique,
un micro virtuel).

| Capture | Moi | Autres | Musique |
|---|---|---|---|
| Micro | oui | non | non |
| Moniteur de la sortie (tout ce qu'on entend) | non | oui | **oui** |
| Flux du navigateur seul | non | oui | non |

- Les captures ne changent ni les flux, ni les volumes, ni le micro de l'appel **[M]**.
- **Piège** : quand le navigateur ferme son flux, la capture « de ce flux » bascule
  **sur le micro** sans rien dire. Avec `node.dont-fallback`, elle s'arrête au lieu
  de basculer ; il faut alors la relancer **[M]**.
- La capture de la sortie survit à la disparition puis au retour de la sortie
  (changement de profil d'un casque, simulé) et suit un changement de sortie par
  défaut **[M]**.
- Le volume de la sortie peut atténuer le moniteur (30 % → son 40 fois plus
  faible sur une sortie virtuelle PulseAudio), ou non
  (`monitor.channel-volumes=false`, le réglage habituel d'une vraie carte)
  **[M / S pour le matériel]**.
- **Casque Bluetooth** : lire le moniteur n'ouvre aucun micro, donc ne force pas le
  profil HFP — WirePlumber ne bascule que pour un flux d'enregistrement branché sur
  le micro du casque **[L** `/usr/share/wireplumber/scripts/device/autoswitch-bluetooth-profile.lua`**]**.
  Lire le micro du casque alors que l'appel ne l'a pas ouvert basculerait en HFP
  (son dégradé). Non essayé sur un vrai casque.
- **Haut-parleurs** : le micro entend aussi les autres, ils seraient transcrits
  deux fois. Casque conseillé, ou annulation d'écho **[S]**.
- Non essayé : un vrai appel dans Zen ou Chrome (combien de flux, à quel moment
  ils disparaissent).

**`media.mic_busy`** rend le nom du premier programme qui enregistre autre que
Loquivox, ou rien **[M]**. Il répond aussi pour une simple capture de la sortie,
ou un onglet qui garde le micro ouvert (déjà vu : Herdwise dans Zen). Il peut
*proposer* le mode réunion, pas le déclencher.

## 2. Transcription locale

Banc : français lu par plusieurs personnes (MLS = LibriVox, CC BY 4.0), 69 s,
`whisper-cli` 1.8.4 sur processeur, 4 fils, Core Ultra 7 (16 cœurs), **charge
16 à 21** (d'autres travaux tournaient : les temps sont pessimistes).

```bash
uv run tests/bench_meeting_transcribe.py \
  --parquet ~/.local/share/loquivox-wakeword/mls-dev.parquet \
  --cli <venv>/lib/loquivox/whisper-cli \
  --model ~/.local/share/loquivox/models/ggml-base.bin --model ggml-small.bin
# ggml-small.bin (465 Mio) : huggingface.co/ggerganov/whisper.cpp
# le .parquet : huggingface.co/datasets/facebook/multilingual_librispeech (french, dev)
```

| Modèle, mode | Temps | Calcul (s CPU / s de son) | Mémoire | Mots faux |
|---|---|---|---|---|
| base, d'un bloc **comme aujourd'hui** (`-nt`) | 8 s | 0,30 | 330 Mo | **68 %** |
| base, d'un bloc avec horodatage | 12 s | 0,43 | 380 Mo | 24 % |
| base, phrase par phrase | 15 s | 0,54 | 290 Mo | 29 % |
| small, d'un bloc **comme aujourd'hui** | 24 s | 0,99 | 840 Mo | **38 %** |
| small, d'un bloc avec horodatage | 29 s | 1,21 | 850 Mo | **11 %** |
| small, phrase par phrase | 26 s | 1,19 | 750 Mo | 13 % |

**[M]**. Extrapolé **[S]** à 30 min de parole avec `small` : 11 à 13 min de calcul,
soit à la fin une attente de cet ordre, soit au fil de l'eau environ 1,2 cœur
occupé en moyenne (8 % de la machine). 60 min : le double.

- `WhisperCppBackend` passait `-nt` : sur 69 s il rendait **91 mots sur 202** (vérifié
  avec la classe elle-même). La dictée longue hors ligne était touchée aussi.
  **Corrigé le 24/12** : au-delà de 30 s, plus de `-nt` ; la classe rend 212 mots,
  24,8 % de mots faux au lieu de 67,8 % (`base`). Les « comme aujourd'hui » du
  tableau désignent l'état d'avant (`tests/test_whispercpp_long.py`).
- Limites : lecture à voix haute, 5 extraits, un son propre. Une vraie réunion
  (hésitations, voix superposées, noms propres, son d'une visio) fera moins bien
  **[S]**. Sur les silences whisper invente : découper par détection de voix avant.
- **Carte graphique** (RTX PRO 2000) : « No devices were found » aujourd'hui, le
  journal du noyau montre un échec à la mise en veille (`GSP unload failed at
  suspend`) ; un redémarrage devrait la rendre **[S]**. Le `whisper-cli` livré est
  compilé sans CUDA **[L** `.github/workflows/build-whisper-engine.yml`**]**. Avec
  un moteur CUDA : sans doute plusieurs fois plus rapide, et `large-v3-turbo`
  (> 500 Mo, non téléchargé) deviendrait réaliste **[S]**.

## 3. Qui parle

« Moi / les autres » vient des deux pistes : gratuit et sûr avec un casque.

Séparer les autres entre eux (« locuteur 1, 2, 3 ») :

| Option | Licence, accès | Poids | Remarque |
|---|---|---|---|
| **sherpa-onnx** + pyannote segmentation 3.0 + WeSpeaker | Apache-2.0 / MIT / CC-BY-4.0, sans compte | ~40 Mo | sans PyTorch, roue Python 3.14 |
| pyannote community-1 | MIT / CC-BY-4.0, compte Hugging Face | 33 Mo + PyTorch (~550 Mo) | meilleur que 3.1 (DER 17 sur AMI) |
| Nemotron-3-Diarization | OpenMDW-1.1 | 107 Mo | 8 voix max, meilleurs chiffres publiés, binaire à construire |
| Sortformer | CC-BY-NC (v1) / NVIDIA (v2.1) | ~500 Mo | 4 voix max |
| whisper tinydiarize | MIT | — | anglais seulement |

**[L]** [sherpa-onnx](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html),
[pyannote community-1](https://huggingface.co/pyannote/speaker-diarization-community-1),
[Nemotron](https://huggingface.co/nvidia/Nemotron-3-Diarization),
[Sortformer](https://huggingface.co/nvidia/diar_sortformer_4spk-v1),
[whisper.cpp](https://github.com/ggml-org/whisper.cpp). Aucune ne publie de
chiffre en français.

Essai de la première (`uv run tests/bench_meeting_speakers.py`, 102 s de lecteurs
français à tour de rôle, sans chevauchement) **[M]** :

| Voix | Nombre donné | Voix trouvées | Parole donnée à la mauvaise personne |
|---|---|---|---|
| 2 | oui / non | 2 / 3 | 21 % / 25 % |
| 4 | oui / non | 4 / 5 | 11 % / 13 % |

Plus 12 à 14 % non attribués (pauses comprises, donc surestimé). Environ un quart
du temps réel sous charge. C'est un cas *facile* : une visio fera pire **[S]**.
Des actions attribuées à la mauvaise personne sont pires que « les autres ».

## 4. Des notes à partir du texte

Taille **[S]** (≈ 150 mots/min ; 1,5 jeton par mot mesuré avec le tokenizer Qwen,
pas celui de Claude) : ≈ 9 000 jetons pour 30 min, 18 000 pour 60 min, balises
comprises.

| | Modèle de l'agent (ici `claude-sonnet-5-6`) | Modèle local (`llama-server`) |
|---|---|---|
| Ce qui sort | **tout le texte de la réunion**, paroles des autres comprises | rien |
| Coût 30 / 60 min | ≈ 0,04 $ / 0,07 $ (2 $ / 10 $ par million de jetons, hors réflexion) **[L + S]** | 0 |
| Chez le fournisseur | Anthropic supprime sous 30 jours en général ([source](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data)) **[L]** | — |
| Qualité | bonne **[S]** | **non mesurée** ; Qwen3-14B est déjà sur le disque |
| Délai sans carte graphique | moins d'une minute **[S]** | un 7B a lu 26 jetons/s et écrit 1,4 jeton/s, charge ≈ 35 : inutilisable ainsi ; au calme, quelques minutes **[M / S]** |

L'audio ne sort dans aucun cas.

**Mesuré ensuite (24/12)** — [rapport du banc](2026-12-24-banc-notes/rapport.md) :
sur 30 min fictives, Qwen3-14B local trouve 8 décisions sur 8 et 13 actions sur
13, en 7 à 11 min de processeur ; 60 min reste à mesurer pour lui.

## 5. Conserver et effacer

- Volume : 115 Mo par heure et par piste (16 kHz, 16 bits) ; le texte, moins de
  100 Ko **[S, calcul]**.
- Proposition : un dossier par réunion,
  `~/.local/share/loquivox/meetings/<date>/` (droits 600) : `notes.md`,
  `transcript.md`, son le temps du traitement. Effacer = supprimer le dossier,
  depuis l'application.
- Son de travail en RAM (`/tmp` est un tmpfs ; `whisper-cli` y écrit déjà son
  `.wav`). La mémoire peut partir sur le `/swapfile` du disque : un effacement
  n'est pas une garantie forensique.
- Ne jamais écrire le texte dans le journal (`loquivox.log` recopie tout ce qui
  est affiché), ni le donner à la mémoire de fin de session (`memory.py`), ni à
  la synchronisation d'un dossier.

## 6. Prévenir les autres

Établi (sources lues ou extraits ; Légifrance refuse la lecture automatique :
**les articles et arrêts français ne sont connus que par extraits de recherche**) :

- [RGPD](http://publications.europa.eu/resource/celex/32016R0679) : l'exemption
  « domestique » ne couvre pas une activité professionnelle (art. 2). Enregistrer
  est un traitement (art. 4) : finalité, durée limitée (art. 5), base légale
  (art. 6), **information des personnes** (art. 13/14) ; analyse d'impact si
  risque élevé (art. 35). **[L]**
- Voix utilisée pour **identifier** quelqu'un = donnée biométrique, en pratique
  consentement explicite ([CEPD 02/2021](https://www.edpb.europa.eu/system/files/documents/2022-02/edpb_guidelines_202102_on_vva_v2.0_adopted_fr.pdf), §81-82). **[L]**
- [Code pénal 226-1](https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000049312755/2026-08-23) :
  capter des paroles privées ou confidentielles sans consentement est un délit ;
  le consentement est présumé si c'est fait au vu et au su de tous sans
  opposition. **[L, extrait]** La Cour de cassation ne l'applique pas à un
  entretien purement professionnel (12/04/2023, 22-83.581), ce qui ne dit rien du
  RGPD.
- Dispositif mis en place par un **employeur** : salariés prévenus
  (C. trav. L1222-4), CSE consulté (L2312-38). **[L, extrait]**
- [Règlement IA](http://publications.europa.eu/resource/celex/32024R1689) :
  déduire les émotions au travail est interdit (art. 5) — ne jamais le faire. **[L]**
- La CNIL annonce pour 2026 des travaux sur les outils de transcription
  ([programme](https://www.cnil.fr/fr/accompagnement-des-professionnels-le-programme-de-travail-de-la-cnil-pour-2026)) ; aucune fiche trouvée. **[L]**

**À faire confirmer par un juriste** (ce document n'est pas un avis) : qui est
responsable du traitement, vous ou votre employeur (son accord est probablement
nécessaire) ; la base légale et le cas d'un refus ; la portée d'une annonce orale
quand quelqu'un arrive en retard ; si séparer des voix anonymes relève des données
biométriques ; l'envoi du texte à un modèle hors UE.

## 7. Ce qui se réutilise

| Existe | Usage | Attention |
|---|---|---|
| `Companion.set_away(raison, on)` | silence total « réunion », mode d'avant rétabli | F7/mot d'éveil ne doivent pas le lever par accident ; ferme la session en cours |
| Notifications retenues + `Desks._digest` | résumé à la sortie, déjà écrit | rien si l'on était déjà en silence avant |
| `vad.py`, `turn_detector.py` | découper en phrases | calibrage pensé pour un tour, pas 30 min |
| `WhisperCppBackend` | transcription | retirer `-nt` pour l'audio long ; **jamais** le dispatcher (principal : `openai_realtime`) |
| `AIService` (réglage « agent ») | rédiger les notes | pas `TalkSession` (mémoire, outils) |
| `media.mic_busy` | proposer le mode | pas un déclencheur |
| `media.mic_opened`, `AudioService` | **à ne pas utiliser** : baisse le son des autres applis, donc de l'appel ; un seul tampon global | capture neuve, deux `pw-record` |
| Bulle | point rouge tant qu'on enregistre | toujours visible |

## Choix à trancher

**A. Que garde-t-on du son ?**
1. Rien : chaque phrase est effacée dès qu'elle est transcrite. Le plus sûr ;
   impossible de corriger une transcription ou de la refaire.
2. Jusqu'à la remise des notes, puis effacé. Permet de refaire avec un meilleur
   modèle ; quelques centaines de Mo en RAM pendant une heure.
3. Gardé N jours. Permet de réécouter ; c'est un enregistrement de vos
   collègues, avec les obligations qui vont avec.

*Recommandation : 1.* La transcription écrite suffit à la démo.

**B. Qui rédige les notes ?**
1. Toujours le modèle local. Rien ne sort ; qualité à prouver, plus lent.
2. Toujours votre modèle d'agent (Anthropic). Meilleures notes, quelques
   centimes ; le texte complet de la réunion sort de la machine.
3. Local par défaut, envoi possible réunion par réunion, d'un geste explicite.

*Recommandation : 3*, après avoir mesuré la qualité locale. Si elle est
insuffisante, ce choix revient sur la table : la carte s'appelle « sans rien
envoyer hors de la machine ».

**C. Qu'écoute-t-on des autres ?**
1. Tout ce qui sort du haut-parleur. Robuste ; une vidéo ou une musique lancée à
   côté est transcrite aussi.
2. Seulement l'application d'appel. Plus propre ; il faut la choisir, la suivre
   quand son flux disparaît, et un raté fait perdre les autres sans bruit.

*Recommandation : 1* pour la v1, avec casque. **Tranché par l'opérateur le 24/12 : 1.**

**D. Comment prévient-on les autres ?**
1. Rien dans le logiciel : à vous d'y penser.
2. Au démarrage, une phrase prête à coller dans le chat de la visio (« Je prends
   des notes avec un outil local, dites-le si vous refusez ») et un bouton « ils
   sont prévenus » sans lequel rien ne s'enregistre.
3. Loquivox l'annonce à voix haute dans l'appel : il faudrait lui brancher un
   micro virtuel dans la visio. Beaucoup plus de travail, et intrusif.

*Recommandation : 2.*

**E. Séparer « les autres » entre eux ?**
1. Non : « moi » et « les autres » ; les noms cités dans la conversation restent
   dans le texte.
2. Oui, après la réunion (sherpa-onnx) : « intervenant 1, 2 » ; 1 à 2 phrases sur
   10 mal attribuées au mieux ; question biométrique à faire trancher.

*Recommandation : 1.*

## Découpage proposé

1. Corriger la perte de texte sur un audio long (`-nt`) — utile tout de suite.
2. Capture de réunion : deux pistes, sans rien baisser, testée dans la bulle isolée.
3. Transcription au fil de l'eau, locale seulement, en un fichier horodaté.
4. Banc « notes » : réunion synthétique, modèle local contre modèle d'agent (éclaire B).
5. Mode réunion dans le compagnon : démarrer, arrêter, silence, témoin, prévenir.
6. Notes à la sortie, dossier de réunion, effacement.
7. Essai réel de 30 min, casque Bluetooth et vraie visio, par vous.

Les étapes 1 à 6 sont des cartes au backlog (la 1, puis « Réunion 1/5 » à « 5/5 »),
aucune lancée. Plus tard, seulement si besoin : séparation des voix, moteur sur
carte graphique.
