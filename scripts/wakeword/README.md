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

## Mesurer avec ta voix

Un fichier `.wav` par prise, une fois « Hé <nom> » dans chacun :

```bash
uv run scripts/wakeword/train_wakeword.py Orion --real ~/prises/orion
```

## Un nom mal prononcé

`--say "Hé Alix"` donne aux voix une autre orthographe que le nom du fichier.

## Partager un modèle

Pas avant d'avoir lu la table des licences du rapport : les négatifs openWakeWord sont
en CC-BY-NC-SA (non commercial).
