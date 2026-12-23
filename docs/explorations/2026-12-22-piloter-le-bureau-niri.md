# Piloter les applications du bureau à la voix sur niri — exploration

*22/12/2026 — carte 47b6d54d. Aucun code dans l'application. « Essayé » = lancé ce jour dans un niri de test ;
« lu » = documentation ou code source, pas vérifié.*

## Réponse courte

**Réutiliser le moteur, écrire le plugin, sans attendre.** Cua Driver (MIT) a un adaptateur niri dédié et il marche sur
niri 26.04, la version de l'opérateur : lire une fenêtre, cliquer, taper (AZERTY, accents, symboles), capturer.
Mais il ne faut pas le déclarer tel quel comme serveur MCP : son interface par défaut échoue sur les fenêtres en
tuiles (corrigé par le prochain niri, essayé), et notre règle « un oui parlé par action » demanderait un oui à chaque clic. Il faut un plugin mince
dans Loquivox, avec 5 ou 6 outils, qui tient la liste d'applications, la confirmation et l'arrêt.

Ce qu'on peut en attendre aujourd'hui : une consigne simple (« nouvel onglet et écris… ») en **2 à 20 s** pour
**moins de 0,1 centime par action**. Les enchaînements de plusieurs écrans ne sont **pas** fiables (0 réussite
sur 5). On est loin de la fluidité annoncée pour Skydive.

## Comment c'est essayé

Un niri 26.04 (`8ed0da4`, le binaire installé), puis niri `main`, dans un `cage` sans écran, avec son propre bus D-Bus, son bus
AT-SPI, un HOME vierge et un clavier français. Rien ne s'est affiché ni n'a été tapé sur le vrai bureau. Aucun paquet
installé : `cage` et `wlroots` sont extraits dans un dossier temporaire. Cua Driver 0.84.1, télémétrie coupée.

**Limite des mesures :** la machine était très chargée par d'autres travaux (charge 40 à 120 pour 16 cœurs, mémoire
presque pleine). Les temps du pilote sont donc pessimistes, et il y a 1 à 3 essais par cas, pas une statistique.

## 1. Cua Driver sur niri

| Action | Fenêtre en tuile (le cas normal) | Fenêtre flottante |
|---|---|---|
| Lister, donner le focus | ✅ essayé | ✅ essayé |
| Lire les contrôles (AT-SPI) | ✅ 0,5 à 1 s | ✅ 0,6 à 1 s |
| Cliquer un contrôle lu | ✅ ~1,2 s, sans la passer devant | ✅ |
| Taper dans un champ GTK4 | ✅ ~0,6 s, **en arrière-plan**, focus inchangé | non essayé |
| Taper au clavier virtuel, raccourcis | ✅ 0,1 à 0,3 s, prend le focus | ✅ |
| Cliquer un point de la fenêtre | ❌ refusé | ✅ ~0,4 s |
| Capturer la fenêtre | ❌ refusé | ✅ ~0,2 s |
| Cliquer un point de l'écran entier | ✅ ~0,9 s (contournement) | ✅ |
| Interface MCP par défaut (`apps`, `computer`) | ❌ « no unique frame » | ✅ 1,2 à 1,6 s |

- La cause des refus : niri 26.04 ne dit pas où se trouve une fenêtre en tuile. C'est corrigé dans niri
  (#4711 et #4599, fusionnés les 5 et 6/11/2026) mais **pas encore publié**.
- **Essayé avec niri `main` (`e94de14`, compilé pour l'occasion) : les refus disparaissent.** Sur une tuile, capture de
  la fenêtre en 92 ms, clic sur un point en 0,3 s (il doit passer la fenêtre devant), interface par défaut
  `apps` + `computer` en 1,4 s. Rien à changer côté Cua Driver.
- Le contournement (capture et clic sur l'écran entier) demande **un seul écran actif** (lu). C'est le cas
  aujourd'hui : la dalle du portable est éteinte. Avec deux écrans, il ne marchera pas avant le prochain niri.
- `--legacy-mcp` est donc obligatoire en attendant : 63 outils, 205 000 caractères de schémas. À ne jamais donner
  au modèle.
- Ni uinput, ni root : tout passe par les protocoles Wayland de niri. Aucun périphérique n'apparaît dans `/dev/input`
  (essayé), ce qui compte pour la reprise de la souris (§ 4).
- Projet très mouvant : dix versions en quatre jours, toutes en « pre-release ». **Figer une version.**
- Télémétrie active par défaut (lu) : la couper à l'installation.

## 2. Couverture des applications

| Application | Contrôles lisibles | Remarque |
|---|---|---|
| Fichiers, Éditeur de texte (GTK4) | ✅ essayé | Sans réglage, même avec l'accessibilité désactivée comme sur son bureau |
| GTK Widget Factory (GTK4) | ✅ 72 contrôles, dont 39 nommés | Les autres n'ont pas de nom : il faut l'image |
| LibreOffice Calc | ✅ ~100 contrôles | Lecture tronquée à 2 s |
| Obsidian (Electron) | ⚠️ seulement si lancé avec `ACCESSIBILITY_ENABLED=1` **et** `--force-renderer-accessibility` | Aucun des deux ne suffit seul |
| Bitwarden (Electron) | ❌ sans les options ; avec elles, **non vérifié** (il s'enregistre, mais mon relevé a échoué avant de le lire) | À bloquer de toute façon |
| Alacritty | ❌ rien | La saisie marche ; à bloquer par défaut |
| Discord, Claude Desktop, Cursor, OrcaSlicer, herdr-app | non essayé | |

Deux trous trouvés en essayant :

- **Des contrôles GTK4 sont lisibles mais pas cliquables.** La barre latérale de Fichiers n'offre aucune action.
- **Les positions annoncées par GTK4 sont fausses de 6 à 14 px.** Cliquer par l'action du contrôle, jamais par ses
  coordonnées.
- En arrière-plan, Electron refuse la saisie : la fenêtre doit passer devant. Et l'arbre d'Obsidian ne montre pas le
  texte saisi : seule l'image permet de vérifier.

Il faut donc **les deux voies** : l'arbre d'abord, l'image quand il ne suffit pas.

### Et un plugin maison sans Cua Driver ?

Faisable : `niri msg` pour les fenêtres, libatspi pour l'arbre (essayé : 0,4 à 1,6 s, comparable), `wtype` et `grim`
déjà installés. Il manquerait le clic, donc un client du protocole de pointeur virtuel à écrire, plus tout ce que
Cua fait déjà : vérifier le focus avant chaque touche, le clavier AZERTY, relire après avoir agi. Son
adaptateur niri fait à lui seul 5 500 lignes. Aucun gain qui justifie de les réécrire.

## 3. Clic par capture : précision, latence, coût

14 cibles (icônes de 34 px, boutons, champs, entrées de menu), une seule requête par cible, position vraie relevée
sur l'image. « 4K » = la même interface dans une image 3840×2160, le reste étant gris.

| Modèle | 1080p | 4K | Fenêtre seule | Temps médian | Coût par clic (1080p / 4K / fenêtre) |
|---|---|---|---|---|---|
| **gpt-6-luna** | 14/14 | 14/14 | 14/14 | 1,4 à 2,2 s | 0,0003 / 0,0010 / 0,0001 $ |
| gpt-6.1-terra | 14/14 | 14/14 | 14/14 | 2,2 à 2,8 s | 0,0027 / 0,010 / 0,0012 $ |
| gemini-3.8-flash | 14/14 | 13/14 | 14/14 | 2,9 à 4,1 s | 0,0016 / 0,0026 / 0,0015 $ |
| qwen3.8-27b (Groq, notre modèle de vision) | **0/14** | **0/14** | 5/14 | 0,6 à 1 s | 0,0007 / 0,0007 / 0,0013 $ |

Écart médian de 0 à 6 px pour les trois premiers. Qwen est inutilisable pour pointer, en coordonnées
normalisées comme en pixels (vérifié pour écarter une erreur du banc) : **le clic visuel demande son propre
réglage de modèle**, distinct de `MODEL_VISION`.

### Une consigne complète

Prototype : consigne écrite en français → boucle d'agent (fenêtres, lire, cliquer, taper, raccourci, clic visuel par
gpt-6-luna) → état final vérifié par programme. La voix n'est pas dans la boucle : ajouter environ 1 à 2 s.

| Consigne | Modèle | Résultat | Total | Coût total |
|---|---|---|---|---|
| Nouvel onglet dans l'éditeur, et écris… (2 actions) | gpt-oss-120b (Groq, notre défaut) | ✅ 3/3 | 2,2 / 2,5 / 18,4 s | 0,0007 à 0,0031 $ |
| idem | gpt-6-luna | ✅ 2/2 | 9,8 / 11,9 s | 0,0003 à 0,0005 $ |
| Va dans la corbeille (demande l'image ou une astuce clavier) | gpt-oss-120b | 1/3 | 7 à 13 s | ~0,001 à 0,003 $ |
| idem | gpt-6-luna | ✅ 2/2 | 17,1 / 22,0 s | 0,0005 à 0,0007 $ |
| idem | gpt-6.1-terra | ✅ 1/1 | 17,9 s | 0,0055 $ |
| Changer de dossier puis en ouvrir ou réafficher un autre | les deux premiers | ❌ 0/5 | 8 à 33 s | ~0,001 à 0,003 $ |

Soit, **par action : environ 1 à 6 s et 0,0002 à 0,002 $**. Le prototype a évolué pendant les essais (clic visuel et
double-clic ajoutés en route) : ces lignes donnent un ordre de grandeur, pas un classement des modèles.

**Le résultat le plus important : `gpt-oss-120b` a annoncé une réussite dans ses 6 échecs sur 6** (« J'ai ouvert la
corbeille »). Le plugin ne doit donc jamais laisser le modèle dire « c'est fait » sans une vérification de l'état.
Groq a aussi renvoyé des refus de débit (429) et des appels d'outils illisibles, qu'il faut relancer.

## 4. Garde-fous

**Arrêt immédiat.** Essayé en pleine frappe d'un long texte (témoin sans arrêt : 96 caractères de plus en 2 s) :

- annulation MCP (`notifications/cancelled`) : 0 ou 1 caractère de plus, en 5 ms au pire ;
- processus tué net : 0 caractère de plus, aucune touche restée enfoncée.

À câbler : Échap, le clic sur la bulle et « stop » à la voix envoient l'annulation, puis tuent le processus s'il ne
répond pas. La souris physique aussi : les gestes de Cua ne passent pas par `/dev/input`, donc **tout mouvement lu
dans evdev vient d'une main humaine**, sans ambiguïté possible. C'est déduit, la lecture d'une vraie souris n'a
pas été essayée. Même chose pour le clavier. Avec uinput, il aurait fallu trier.

**Applications autorisées.** Liste blanche par `app_id`, vide au départ ; l'opérateur ajoute ses applications.
Toujours bloqués : gestionnaire de mots de passe, terminaux (y taper, c'est exécuter), navigateur (l'autre plugin),
demandes d'authentification. Le blocage couvre aussi **la capture**, puisque l'image part chez un fournisseur.

- Le mode `bounded` de Cua applique une telle liste dans le pilote (essayé : Fichiers et Alacritty refusés,
  l'éditeur accepté).
- Mais il interdit alors l'écran entier (essayé), donc le contournement des tuiles. **D'ici au prochain niri, la liste
  doit être tenue par notre plugin**, qui vérifie la fenêtre au premier plan juste avant chaque clic. Et la capture
  montre tout l'écran : ne pas en prendre si une fenêtre bloquée est visible.
- Cua refuse aussi de répondre aux demandes de mot de passe système, mais pas à celles dessinées par le shell (lu) :
  à considérer comme non couvert avec Noctalia.

**Confirmation.** Un oui par clic est invivable. Proposition :

1. un oui parlé **par tâche**, sur une phrase construite par le plugin (« Dans Fichiers, vider la corbeille ? »),
   valable pour cette application et cette tâche seulement ;
2. un **second oui**, juste avant, pour ce qui ne se défait pas : envoyer, supprimer, payer, publier, fermer sans
   enregistrer. Repéré par les mots du contrôle, pas par le seul jugement du modèle ;
3. rien à confirmer pour lire ou changer de fenêtre.

**Le reste.** Le texte des fenêtres est une donnée, jamais une consigne (cadre `RESULT_FRAME`). Bornes : 12 actions et
60 s par tâche. Pour voir où il agit : § 6.

## 5. Réutiliser, écrire ou attendre ?

| Piste | Verdict |
|---|---|
| **Cua Driver + plugin mince** | **Recommandé.** Seul moteur vu ici marcher sur son niri. |
| Cua déclaré dans `[mcp.servers]`, sans code | Non : tuiles en échec par défaut, un oui par clic, aucune liste d'applications. |
| Plugin entièrement maison | Non : on réécrirait l'adaptateur niri de Cua. |
| OpenDive (elreco) | Non : sur niri, quatre commandes locales, clavier et clic désactivés (lu). |
| BOT-HARI-01/opendive, open-skydive | Non : validés sous GNOME et Hyprland (lu). |
| Freefall, skydive-niri-and-not-niri, skydive-linux-niri-dms | À surveiller. Absents de la carte, ils disent marcher sur niri (lu). Mais ce sont des clients **non officiels** du service d'OpenAI : compte avec accès Skydive requis (un article le dit réservé hors d'Europe), protocole non documenté, écran entier diffusé. |
| Attendre le prochain niri | Pas pour commencer. Mais il simplifie tout le clic visuel (cartes 6 et 8), qui peut l'attendre. |

Une réserve : si l'usage visé est « fais tout ça à ma place », c'est trop tôt. Si c'est « appuie là, écris ça, ouvre
ça », la première version vaut la peine.

## 6. Voir le compagnon agir : un curseur à lui

*Ajout du 22/12/2026, carte 076ec163. Images et vidéo publiées sur la carte.*

**Recommandation : notre propre calque, sur les deux versions de niri, et le curseur de Cua coupé (`--no-overlay`).**

| | Curseur de Cua | Calque maison | Repli |
|---|---|---|---|
| **niri 26.04** | ❌ Faux sur une tuile : il montre un autre endroit que celui du clic | ✅ **À prendre.** La position de la tuile se retrouve dans une capture | Position introuvable : pas de curseur, l'action écrite près de la bulle ; niri encadre déjà la fenêtre active |
| **niri `main`** | ✅ Juste partout. Acceptable, mais il arrive après le clic | ✅ **À prendre.** niri donne la position, plus besoin d'image | Le même, rarement utile |

Un curseur faux est pire que pas de curseur : l'opérateur croirait que le compagnon clique ailleurs.

### Essayé

Même session isolée que plus haut (niri 26.04 et `main` `e94de14`), fenêtres GTK4 de test qui notent les clics reçus.
L'image « vue par l'humain » est prise à l'extérieur de niri. Machine toujours très chargée (charge 30 à 40).

**Le curseur de Cua.** Il s'affiche sur les deux versions et glisse en 0,6 s environ.

| Clic sur un contrôle | niri 26.04 | niri `main` |
|---|---|---|
| Tuile | Clic bon, **curseur faux** : toujours en (218, 30), le même point pour deux tuiles différentes | Clic et curseur bons |
| Flottante | Clic et curseur bons | Clic et curseur bons |

- L'hypothèse de la carte est donc à moitié vraie. Cua refuse bien de viser un *point* d'une tuile sur 26.04. Mais pour
  un *contrôle*, il ne refuse pas : il dessine le curseur au mauvais endroit, sans prévenir.
- Sur un contrôle, le clic part **avant** l'arrivée du curseur : on voit le bouton s'enfoncer, puis le curseur venir.
- Donner soi-même un point de l'écran (`move_cursor` sans cible) marche sur les deux versions.
- Un clic sur un *point* déplace aussi la vraie souris. Un clic sur un contrôle n'y touche pas.

**Retrouver une tuile sur 26.04.** niri donne la taille de la fenêtre active, pas sa place. On cherche dans une
capture le filet que niri dessine autour (`focus-ring`), à cette taille. Comparé à la position donnée par `main` :
**10 cas sur 10 à 2 px près** (échelles 1 et 1,25 ; colonnes à 50, 60 et 70 % ; fenêtre flottante par-dessus), et les
mêmes positions trouvées sur 26.04. Essayé avec le dégradé et les coins arrondis de la configuration de l'opérateur,
sans avoir à connaître la couleur. Coût : 0,25 à 0,75 s, capture comprise. L'image reste sur la machine.

**Le calque maison** (prototype GTK3 + `gtk-layer-shell`, comme nos autres fenêtres) :

- curseur, onde au clic, cadre de la fenêtre et texte de l'action s'affichent sur les deux versions, tuile et flottante ;
- le curseur arrive d'abord, le clic part ensuite ; le bon bouton est pressé dans les 6 cas ;
- un clic de souris passe à travers, et la fenêtre active ne change pas ;
- échelles 1, 1,25 et 1,5 : pointe à 0 à 2 px physiques de la cible ;
- **petite surface déplacée plutôt que plein écran** : 4 à 6 % d'un cœur pendant le mouvement contre 36 à 41 %, et moins
  de 1 % au repos dans les deux cas.

**Le calque dans les captures envoyées au modèle :**

| Capture | Sans précaution | Règle niri `block-out-from` | Calque effacé juste avant |
|---|---|---|---|
| Fenêtre seule (`screenshot-window`, celle de Loquivox) | ✅ absent | ✅ absent | — |
| Écran entier, calque plein écran | ❌ visible | ❌ **image toute noire** | ✅ absent |
| Écran entier, petite surface | ❌ visible | ❌ carré noir sur la cible | ✅ absent |

- La variante `kind="hide"` de cette règle, qui l'enlève proprement, marche sur `main` et est **refusée par 26.04**.
- Effacer le calque avant de capturer a marché 16 fois sur 16, même sans attente. C'est la solution : rien à changer
  dans la configuration de l'opérateur.
- Le curseur de Cua, lui, reste dans les captures d'écran entier que Cua prend ; il le signale lui-même.

**Plusieurs écrans.** Essayé sur niri `main` seulement, avec deux écrans virtuels (échelle 1, et 1,25 décalé de 120 px, comme
le portable de l'opérateur). Les deux curseurs tombent juste sur chaque écran, et rien ne s'affiche sur l'autre. Il
faut une surface par écran, et ajouter la position de l'écran à celle de la tuile. Il a fallu modifier niri pour ce banc : la
fluidité entre deux écrans n'y est pas mesurable. Cua y a aussi capturé et cliqué l'écran entier : sur `main`, la
limite à un seul écran du § 1 ne s'applique plus.

### Déduit, pas essayé

- **Deux écrans sur 26.04** : même protocole de calque, donc même résultat attendu. La recherche par image se fera sur le
  seul écran de la fenêtre active.
- **4K et vraies applications** : la recherche de la tuile n'a vu que des fenêtres de test en 1920×1080. Risques :
  thème où le filet se confond avec le fond, fenêtre transparente, tuile en partie hors de l'écran, filet désactivé.
  Un score trop bas doit mener au repli, jamais à un curseur approximatif.
- La position trouvée vaut pour cet instant : si l'opérateur fait défiler ses colonnes, il faut chercher de nouveau.
- Le cadre passe par-dessus une fenêtre flottante posée sur la tuile. Avec de petites surfaces, il faudra quatre bandes
  fines. Comme niri encadre déjà la fenêtre active, **le cadre est facultatif** : à laisser pour plus tard.
- La vraie bulle n'a pas été utilisée : un rond dessiné tenait sa place.
- Avec 26.04 et un clic par l'image (§ 3), la position est déjà connue puisque la capture couvre l'écran : aucune
  recherche à faire.
- L'écran réel (pilote DRM) n'a pas été vu : la fluidité est à juger par l'opérateur.

### Ce que cela change au plan

Une carte de plus, **« Curseur du compagnon »**, après les cartes 1 et 2 :

- une petite surface par élément (curseur, texte près de la bulle), à sa propre couleur, sans clavier ni clic ;
- ordre fixe : trouver la position, glisser (~0,5 s), cliquer ; effacer le calque avant toute capture d'écran entier ;
- position : niri si elle est donnée, sinon l'image, sinon le repli. Au prochain niri, la recherche par image s'en va ;
- *fini quand :* sur le banc, le curseur est à moins de 5 px de chaque contrôle cliqué, ou absent.

Le glissement ajoute environ 0,5 s par action, et la recherche 0,25 à 0,75 s sur 26.04. Un réglage pour l'éteindre suffit.

## Plan en cartes

1. **Plugin `desktop`, arbre seul.** `services/desktop.py`, `chat_only`, éteint par défaut. Lance un `cua-driver` figé
   (`mcp --legacy-mcp`, télémétrie coupée). Outils : lister, lire, cliquer, taper, raccourci. Liste blanche vide.
   *Fini quand :* « nouvel onglet et écris… » marche dans l'éditeur, et une application absente de la liste est refusée.
   **Fait** : `services/desktop.py`, avec le curseur du § 6.
2. **Arrêt et reprise en main.** Échap, « stop », clic sur la bulle, souris ou clavier physiques.
   *Fini quand :* une frappe en cours s'arrête en moins de 100 ms, mesuré. **À livrer avec la carte 1, pas après.**
   **Fait** : `tests/bench_desktop_stop.py` (clavier et souris simulés, à essayer en vrai).
3. **Confirmation par tâche et second oui.** *Fini quand :* aucun « supprimer » ni « envoyer » ne part sans son oui, même
   si le modèle prétend l'avoir.
   **Remplacé** par la décision de l'opérateur (22/12) : ni liste de mots ni oui par tâche, le modèle juge
   (`consent.py`) ; ce qui est demandé part sans question. Le critère « même si le modèle prétend l'avoir » ne
   tient donc plus : une étape non demandée dépend du jugement du modèle, mesuré par `bench_desktop.py --judge`.
4. **Vérification avant de dire « fait ».** Relire l'état ; sinon « je n'ai pas pu vérifier ». *Fini quand :* zéro
   fausse réussite annoncée sur le banc.
   **Fait** dans la boucle d'agent (`Plugin.checker`) : `gpt-oss-120b` passe de 4 fausses réussites sur 22 à 0.
5. **Banc de bureau de test.** La session niri isolée de cette exploration, dans `tests/`, avec une dizaine de consignes.
   À faire tôt : il sert aux cartes 1 à 4.
   **Fait** : `tests/bench_desktop.py`, 11 consignes (mode d'emploi dans `CLAUDE.md`).
6. **Clic visuel.** Réglage de modèle dédié (gpt-6-luna par défaut). Dépend de 1 à 5.
7. **Réglages et Electron.** Page dans Outils : applications autorisées, modèle, et l'explication des deux options à
   ajouter aux applications Electron.
   **Fait**, sans le réglage de modèle (pas de clic visuel à régler) : Réglages › Outils › Bureau.
8. **Au prochain niri publié :** refaire le tableau du § 1, passer au mode `bounded` et à la capture par fenêtre.

## Décisions à prendre par l'opérateur

- Quelles applications autoriser en premier ? Cela décide si les cartes 6 et 7 sont urgentes.
- D'accord pour qu'une image de l'écran entier parte chez OpenAI à chaque clic visuel, d'ici au prochain niri ?
- D'accord pour installer un binaire tiers (Cua Driver) en version figée ?

## Sources

- Cua Driver : dépôt `trycua/cua` lu le 22/12/2026 — `libs/cua-driver/README.md`, `rust/Skills/cua-driver/LINUX.md`,
  `rust/crates/platform-linux/src/wayland/niri/`, `docs/…/platform-support.mdx`, `permissions.mdx`, `realtime-agent.mdx`,
  `scripts/ci/linux/run-rust-e2e-wayland.sh` (la recette du niri sans écran).
- niri : [#4711](https://github.com/niri-wm/niri/pull/4711), [#4599](https://github.com/niri-wm/niri/pull/4599).
- [elreco/opendive](https://github.com/elreco/opendive), [BOT-HARI-01/opendive](https://github.com/BOT-HARI-01/opendive),
  [open-skydive](https://github.com/Rikinshah787/open-skydive), [freefall](https://github.com/colonelpanic8/freefall),
  [skydive-niri-and-not-niri](https://github.com/nakasyou/skydive-niri-and-not-niri),
  [skydive-linux-niri-dms](https://github.com/lihaoze123/skydive-linux-niri-dms).
- Skydive : [TechRadar](https://techradar.com/ai-platforms-assistants/openais-skydive-is-so-much-more-than-voice-control-for-your-mac-and-its-demo-nearly-brought-me-to-tears),
  [Fast Company](https://fastcompany.com/91658001/openai-skydive-ai-model-release) (résultats de recherche, pages non ouvertes).
- Prix du 22/12/2026 : pages de tarifs d'OpenAI et de Google, fiches des modèles sur `console.groq.com`.

## 7. Des images quand le texte ne suffit pas — mesures avec Claude

*Ajout du 23/12/2026, carte 4bf80496. `claude-sonnet-5-6`, par le client de l'application (API compatible OpenAI
d'Anthropic), mesuré avant d'écrire le plugin. Captures de Fichiers et de l'Éditeur de texte dans la session niri
isolée.*

### Pointer : 14 cibles, une requête par cible

La méthode du § 3, avec des cibles relevées à nouveau sur l'image (celles du § 3 ne sont pas dans le dépôt : les
écarts avec les autres modèles sont donc indicatifs).

| Image envoyée | Réussites | Écart médian | Temps médian | Coût par clic |
|---|---|---|---|---|
| Cadre 480×360 (cible décentrée au hasard) | 14/14 | 0 px | 0,6 s | 0,0007 $ |
| Fenêtre seule (976×1088) | 14/14 | 0 px | 0,8 s | 0,0029 $ |
| Écran 1080p | 14/14 | 1 px | 0,8 s | 0,0057 $ |
| 4K (réduite à la taille lue par le modèle) | 13/14 | 2 px | 0,8 s | 0,0099 $ |

Face au § 3 : plus précis que Qwen, au niveau de gpt-6-luna et terra, **deux fois plus rapide**, mais 10 à 30 fois
plus cher que luna. Claude suffit : aucun autre fournisseur n'est proposé.

### Vérifier : 12 affirmations (dont 5 fausses), images avant et après

| Images | Justes | Faux « oui » | Temps médian | Coût |
|---|---|---|---|---|
| Cadre 400×300 | 12/12 (dont 1 « ailleurs », à raison) | 0 | 0,7 s | 0,0014 $ |
| Fenêtre | 12/12 | 0 | 0,6 s | 0,0058 $ |

L'effort de réflexion (`low` ou défaut) ne change rien. D'où : petit cadre d'abord, fenêtre quand il ne tranche pas.

### Capturer une seule fenêtre sur niri 26.04

- `grim -T` : refusé, le protocole n'existe pas dans cette version.
- `Mutter.ScreenCast` / `RecordWindow` : rendrait la fenêtre sans presse-papiers, mais le niri imbriqué du banc n'a pas
  de device GBM. **Non essayé** sur un vrai écran.
- `niri msg action screenshot-window --path` : **retenu**. La fenêtre seule (essayé : une fenêtre posée dessus n'y
  est pas), menus compris, rien sur disque : niri écrit dans un fichier anonyme en mémoire (`memfd`), et l'image n'est
  **jamais** lue dans le presse-papiers (un gestionnaire qui y remet une ancienne capture la ferait partir à sa place,
  essayé avec un faux dans la session isolée). niri la copie **toujours** dans le presse-papiers et notifie « capture
  d'écran » ; un historique du presse-papiers (celui de Noctalia) en garde une copie. D'où le réglage éteint par défaut.
- Cliquer un point d'une tuile : par l'écran entier (§ 1), après avoir vérifié localement que l'écran autour du point
  est identique à l'image de la fenêtre (rien ne la recouvre, la position est juste).

### Le banc du bureau, avec et sans images

`tests/bench_desktop.py --runs 2`, avec et sans `--images` : les 11 consignes, plus 3 dans une application aux
boutons seulement dessinés. `claude-sonnet-5-6`, session isolée.

| 28 consignes | Sans images | Avec images |
|---|---|---|
| Réussites | 16 | **26** |
| Fausses réussites | 0 | 0 |
| Temps total | 259 s | 337 s |
| Coût total | 1,66 $ | 2,05 $ |
| Images envoyées | 0 | 22 |

Gains : les 3 consignes dessinées (0/6 → 6/6), `jeter un fichier` et `ouvrir un dossier` (0/4 → 4/4). `renommer`
échoue toujours (0/2) : la boucle d'agent atteint ses 8 tours. Les consignes que le texte suffit à vérifier n'envoient
aucune image ; elles coûtent un peu plus (un outil de plus est décrit au modèle). Les chiffres « avec » des trois
consignes de Fichiers viennent d'un second passage, après correction d'un garde-fou.
