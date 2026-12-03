# Styles de la bulle du compagnon — maquettes

Rendu par défaut inchangé (`goutte`). Se choisit dans Réglages → Compagnon (ou `[companion] bubble_style` de config.toml) ; en démo :

```
python -m loquivox.ui.companion_bubble --demo --style <nom> [--state <état>]
python -m loquivox.ui.companion_bubble --gallery
```

## Coût CPU en veille

Mesure en état `idle`, 15 s, en % d'un cœur, commande
`python -m loquivox.ui.companion_bubble --demo --style <nom> --state idle`.

| Style        | CPU (idle) |
|--------------|-----------:|
| `goutte`     | ~6 %       |
| `reacteur`   | ~4 %       |
| `radar`      | ~3 %       |
| `plasma`     | ~2 %       |

`signal` n'est pas dans ce tableau (non mesuré) : sa veille redessine à 4 images
par seconde au lieu de 15, et ignore le micro.

## `signal`

Pastille sombre, un pictogramme par état (point, trois points, barres, onde,
croissant), anneau fin et bleu en local, épais et corail en session ; onglet
rangé propre au style. Un thème suivant se déclare par un `Theme` (dessin,
onglet et sa longueur, cadences par état, durée du fondu).

## `orbe`

Perle de lumière pleine et ombrée : la matière dérive en veille, tourne vite à
l'ouverture d'une session et en réflexion (avec une comète sur le bord), se
ramasse en un cœur qui s'éclaire pendant que des anneaux rentrent (écoute),
pousse vers le bord pendant que des anneaux sortent (parole), mate et barrée en
silence. Veille à 15 images par seconde, comme la goutte, sans écouter le micro.
Rangée, son halo laisse 26 px de fenêtre à l'écran (`Theme.reach`) ; seuls les
10 px du bord prennent le clic.

Coût de dessin d'une image (fenêtre à l'échelle 2, hors écran, 03/12/2026) :
0,5 ms en silence, 0,9 à 1,1 ms dans les autres états, 0,1 à 0,2 ms rangée
(`goutte` : 0,4 à 0,5 ms). CPU de la fenêtre vivante non mesuré.

## `regard`

Un personnage à deux yeux : il cligne et regarde autour en veille, lève les yeux
et cherche à l'ouverture d'une session et en réflexion, les ouvre grand à
l'écoute, parle avec une bouche qui suit sa voix, dort en silence. Le visage
reste bleu (ardoise en silence) : le coût cloud est un anneau corail sur le bord,
brisé en un arc qui tourne en réflexion. Veille à 15 images par seconde, sans
écouter le micro. Rangé, il dépasse de 14 px du bord et regarde d'un œil ; ces
14 px prennent le clic (`Theme.hit`).

## GIF (5 états chacun)

- `reacteur.gif`
- `radar.gif`
- `plasma.gif`
- `gallery.gif` — les quatre styles côte à côte
