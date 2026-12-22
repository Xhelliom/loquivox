# Entraîner un mot d'éveil « Hé <nom> »

Un nom en entrée, un modèle openWakeWord `.onnx` en sortie, avec ses mesures.

```bash
uv run scripts/wakeword/train_wakeword.py Orion
uv run scripts/wakeword/train_wakeword.py Alyx Orion Zéphyr Véga Loqui Loquivox \
    --report docs/explorations/mots-d-eveil.md
```

Puis, dans `config.toml` (ou Réglages › Compagnon › « Custom model… ») :

```toml
[companion]
wake_word = "/home/<toi>/.local/share/loquivox/wake/he_orion.onnx"
```

## Ce qu'il faut

- `uv` (il crée son propre Python 3.11 : rien n'est installé dans le venv de Loquivox).
- Un GPU CUDA de préférence (sinon l'entraînement tourne sur le processeur).
- ~10 Go libres dans `--work` (`~/.local/share/loquivox-wakeword`) ; premier lancement :
  plusieurs Go à télécharger. Tout est repris où on s'était arrêté.
- Les clés `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ELEVENLABS_API_KEY` dans
  l'environnement. Elles ne sont ni affichées ni écrites. Seule la phrase à dire est
  envoyée. Clé absente ou refusée : le fournisseur est sauté et le rapport le dit.
  ElevenLabs demande la permission `text_to_speech`.
  `--no-cloud` : voix Piper seules, rien n'est envoyé.

## Comment ça marche

1. **Positifs** : voix Piper françaises (siwis, upmc, tom, gilles — `mls` et `mls_1840`
   sont écartées : sur une phrase aussi courte elles débitent du charabia) et voix cloud,
   un quart des voix de chaque fournisseur étant mises de côté pour mesurer.
2. **Négatifs** : traits ACAV100M d'openWakeWord, parole française réelle (MLS), et des
   mots proches dits par Piper (`wakelib.confusables`).
3. Vitesse, écho de pièce (synthétique) et bruit, puis traits d'openWakeWord et un petit
   réseau (le même gabarit qu'openWakeWord).
4. Le seuil de Loquivox est fixe (0,5) : la sortie du modèle est décalée pour viser
   0,2 faux réveil/h sur la parole française de réglage (MLS « dev »).
5. **Mesures** sur les voix mises de côté (ratés) et sur MLS « test » et le jeu de
   validation d'openWakeWord (faux réveils). Rien de tout ça n'est ton bureau.

## Avec ta voix

Ta voix reste sur la machine : les prises et le modèle qu'elles donnent restent hors
de git, aucun appel n'est fait dessus.

**1. Enregistrer** 60 prises, une fois « Hé <nom> » après chaque bip, par blocs de 10 :
normalement, plus loin du micro, vite, doucement, fort, tête tournée.

```bash
uv run scripts/wakeword/enregistre.py vega 60
```

Elles vont dans `~/.local/share/loquivox-wakeword/real/vega/` (16 kHz mono, 2,4 s).

**2. Entraîner** avec elles (au moins 30) :

```bash
uv run scripts/wakeword/train_wakeword.py Véga --no-cloud \
    --voice ~/.local/share/loquivox-wakeword/real/vega --soften 0.75
```

- Un quart des prises est mis de côté **avant** toute augmentation, réparti sur les
  blocs de 10 dans l'ordre des noms de fichier ; il ne sert jamais à l'entraînement.
- Les autres sont déclinées (vitesse, écho, bruit, niveau ; `--voice-copies`, 200) et
  font la moitié des positifs de chaque lot, l'autre moitié restant la synthèse.
- Le modèle s'écrit à côté, `he_vega_voix.onnx` : `he_vega.onnx` n'est pas touché.
- Les deux sont comparés sur les mêmes prises mises de côté, avec les faux réveils par
  heure et la courbe ratés / faux réveils :
  `~/.local/share/loquivox-wakeword/he_vega_voix.md`.
- `--fa-target` (0,2) : les faux réveils par heure visés au calage du seuil.
- Le calage (sur la parole française MLS « dev ») peut être trop strict : si la courbe
  du rapport laisse de la marge sous 0,5 faux réveil/h, `--soften 0.75` rend au modèle
  autant de logit (il réveille plus facilement).

Pour l'essayer : Réglages › Compagnon › « Custom model… », puis le fichier
`he_vega_voix.onnx` (ou `[companion] wake_word` dans `config.toml`).

## Seulement mesurer

Un fichier `.wav` par prise, une fois « Hé <nom> » dans chacun :

```bash
uv run scripts/wakeword/train_wakeword.py Orion --real ~/prises/orion
```

## Un nom mal prononcé

`--say "Hé Alix"` donne aux voix une autre orthographe que le nom du fichier.

## Partager un modèle

Pas avant d'avoir lu la table des licences du rapport : les négatifs openWakeWord sont
en CC-BY-NC-SA (non commercial).
