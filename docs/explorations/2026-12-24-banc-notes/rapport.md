# Notes de réunion — modèle local contre modèle d'agent (24/12/2026)

## Recommandation pour le choix B

**Garder « local par défaut », avec Qwen3-14B au minimum, et l'envoi au modèle
d'agent possible réunion par réunion, d'un geste explicite.**

- **Qualité (30 min)** : Qwen3-14B trouve 8 décisions sur 8 et 13 actions sur 13,
  avec les bons responsables, sans rien inventer. Cela suffit pour un brouillon à
  relire.
- **60 min : non mesuré pour le 14B.** Tant que ce passage n'est pas fait, la
  recommandation ne vaut que pour 30 min.
- **Délai** : 7 et 11 min sur processeur pour 30 min de réunion, contre moins de
  10 s pour le modèle d'agent. Les notes doivent donc se rédiger en tâche de fond,
  avec un avis à la fin.
- **Mémoire** : le 14B demande une dizaine de Go. Sur la machine occupée, il n'y
  en a pas toujours autant. Il faut vérifier avant de le charger, sinon reporter
  et garder la transcription.
- **Qwen2.5-Coder-7B ne suffit pas** : une plaisanterie prise pour une décision
  (« la machine à café est un risque projet majeur »), 9 éléments manqués et des
  actions recopiées dans les décisions. C'est un modèle de code : il ne dit rien
  des bons 7B généralistes, non essayés.
- Dans les notes, garder « inconnu » quand le responsable ne se déduit pas, et
  faire relire les prénoms.

## Résultats

| Modèle | Réunion | Passage | Décisions | Actions | Inventées | Pièges | Mal attrib. | Sans resp. | Mal rangées / doublons | Délai | Coût |
|---|---|---|---|---|---|---|---|---|---|---|---|
| claude-sonnet-5-6 | appli | 1 | 4/4 | 7/7 | 0 | 1 | 0 | 0 | 0 / 0 | 7 s | 0.034 $ |
| claude-sonnet-5-6 | appli | 2 | 4/4 | 7/7 | 0 | 1 | 0 | 0 | 0 / 0 | 6 s | 0.033 $ |
| claude-sonnet-5-6 | seminaire | 1 | 4/4 | 6/6 | 0 | 1 | 0 | 0 | 0 / 0 | 6 s | 0.037 $ |
| claude-sonnet-5-6 | seminaire | 2 | 4/4 | 6/6 | 0 | 1 | 0 | 0 | 1 / 0 | 5 s | 0.036 $ |
| claude-sonnet-5-6 | erp | 1 | 6/6 | 10/10 | 0 | 0 | 2 | 0 | 0 / 0 | 9 s | 0.064 $ |
| claude-sonnet-5-6 | erp | 2 | 6/6 | 10/10 | 0 | 0 | 2 | 0 | 0 / 0 | 9 s | 0.064 $ |
| Qwen2.5-Coder-7B (CPU) | appli | 1 | 4/4 | 6/7 | 0 | 0 | 1 | 0 | 0 / 0 | 3.5 min | 0.000 $ |
| Qwen2.5-Coder-7B (CPU) | seminaire | 1 | 4/4 | 5/6 | 0 | 0 | 0 | 0 | 5 / 0 | 5.5 min | 0.000 $ |
| Qwen2.5-Coder-7B (CPU) | erp | 1 | 3/6 | 6/10 | 1 | 0 | 2 | 0 | 1 / 0 | 11.8 min | 0.000 $ |
| Qwen3-14B (CPU) | appli | 1 | 4/4 | 7/7 | 0 | 1 | 0 | 0 | 0 / 0 | 7.1 min | 0.000 $ |
| Qwen3-14B (CPU) | seminaire | 1 | 4/4 | 6/6 | 0 | 0 | 0 | 0 | 0 / 0 | 11.1 min | 0.000 $ |

| Total par modèle | Décisions | Actions | Inventées | Pièges | Mal attrib. | Sans resp. | Mal rangées + doublons | Coût |
|---|---|---|---|---|---|---|---|---|
| claude-sonnet-5-6 | 28/28 (100%) | 46/46 (100%) | 0 | 4 | 4 | 0 | 1 | 0.267 $ |
| Qwen2.5-Coder-7B (CPU) | 11/14 (79%) | 17/23 (74%) | 1 | 0 | 3 | 0 | 6 | 0.000 $ |
| Qwen3-14B (CPU) | 8/8 (100%) | 13/13 (100%) | 0 | 1 | 0 | 0 | 0 | 0.000 $ |

« Pièges » : les 5 relevés sont des phrases **vraies** (« pas de mode sombre »,
« en train, pas en minibus ») listées comme décisions. Du bruit, pas une invention.
Les 4 « mal attribuées » du modèle d'agent sont toutes « Laurence » pour
« Laurent » : une erreur de transcription ajoutée par le banc, recopiée telle
quelle. Une liste des participants la corrigerait peut-être (non essayé).

## Le passage qui manque : Qwen3-14B sur la réunion de 60 min

Deux essais, aucun résultat :
1. coupé par le garde-fou du banc (moins de 3 Go de mémoire disponibles) ;
2. relancé une fois, puis **arrêté à la demande de l'opérateur**, qui avait besoin
   de la mémoire.

À refaire plus tard, depuis la racine du dépôt (au moins 13 Go disponibles) :

```bash
python tests/bench_meeting_notes.py \
  --local ~/git/CrewDesign/.geo-ml-data/models/Qwen3-14B-Q4_K_M.gguf \
  --only erp --ctx 24576 --threads 6 --min-free 3 \
  --out docs/explorations/2026-12-24-banc-notes/qwen14-erp.json
python tests/bench_meeting_notes.py -v --rescore docs/explorations/2026-12-24-banc-notes/*.json
```

Délai attendu, **extrapolé** des deux passages de 30 min : de l'ordre de 15 à
20 min sur machine chargée. La mémoire nécessaire sera un peu plus élevée.

## Conditions

- Trois réunions **fictives** (`tests/meeting_cases/`) : 30, 30 et 60 min, 17
  personnes-actions et 14 décisions fixées d'avance (`attendu.toml`), avec des
  pièges. Environ 3 600, 3 700 et 7 300 mots, soit un débit d'environ 120 mots
  par minute.
- Erreurs de transcription ajoutées par le banc (graine fixe, 10 % des mots).
- Modèle d'agent : `claude-sonnet-5-6`, 2 passages par réunion, 0,27 $ au total.
  Entrée : 11 000 à 13 500 jetons pour 30 min, 24 000 pour 60 min, plus que
  l'estimation du cadrage (9 000 et 18 000).
- Local : `llama-server`, **processeur seul**, 1 passage par réunion, réflexion
  coupée. 7B sur 6 fils, charge de 8 à 16 ; 14B sur 6 fils, charge de 6 à 11.
  Le 14B lit environ 29 jetons/s et écrit 1 à 2 jetons/s.
- **Carte graphique non mesurée** : `nvidia-smi` répond toujours `Unknown Error`
  et la machine n'a pas été redémarrée (consigne). Quand elle reviendra :
  ajouter `--gpu`.

## Limites

- Les réunions ont été rédigées par des agents Claude : le modèle d'agent est
  peut-être avantagé.
- Les décisions y sont clairement actées. Une vraie réunion (sous-entendus, voix
  superposées, son de visio) fera moins bien.
- Les erreurs de transcription sont simulées, pas sorties de whisper.
- Peu de cas, et un seul passage en local : un écart d'un ou deux éléments ne
  veut rien dire.
- La note automatique repose sur des expressions régulières. Les réponses ont été
  relues à la main pour les décisions et actions manquées ; deux défauts du banc
  ont été corrigés (décisions rendues en texte simple, deux décisions sur une
  ligne). `--rescore` recalcule tout sans rappeler de modèle.
