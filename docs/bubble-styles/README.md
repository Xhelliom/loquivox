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

## GIF (5 états chacun)

- `reacteur.gif`
- `radar.gif`
- `plasma.gif`
- `gallery.gif` — les quatre styles côte à côte
