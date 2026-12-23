"""
An application whose controls cannot be read, for ``bench_desktop.py``: its
buttons are only painted. It writes in ``~/dessin.log`` what was really clicked.
Run inside the private niri only.
"""
from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

APP_ID = "org.loquivox.bench.Dessin"
LOG = Path.home() / "dessin.log"
#: name → (x, y, width, height, fill, painted text)
BUTTONS = {
    "lancer": (40, 60, 150, 48, (0.85, 0.85, 0.88), "Lancer"),
    "pause": (210, 60, 150, 48, (0.85, 0.85, 0.88), "Pause"),
    "arreter": (380, 60, 150, 48, (0.85, 0.85, 0.88), "Arrêter"),
    "rouge": (40, 160, 44, 44, (0.80, 0.15, 0.15), ""),
    "vert": (100, 160, 44, 44, (0.15, 0.65, 0.25), ""),
    "bleu": (160, 160, 44, 44, (0.15, 0.35, 0.85), ""),
    "son": (40, 260, 26, 26, (1.0, 1.0, 1.0), ""),
}
SAID = {"lancer": "Lancement en cours…", "pause": "En pause.", "arreter": "Arrêté.",
        "rouge": "Voyant : rouge", "vert": "Voyant : vert", "bleu": "Voyant : bleu", "son": "Son activé."}


def build(app: Gtk.Application) -> None:
    state = {"status": "Prêt.", "on": set()}
    area = Gtk.DrawingArea(hexpand=True, vexpand=True)

    def text(cr, x: float, y: float, words: str) -> None:
        cr.set_source_rgb(0.1, 0.1, 0.1)
        cr.move_to(x, y)
        cr.show_text(words)

    def draw(_area, cr, width, height) -> None:
        cr.set_source_rgb(0.97, 0.97, 0.97)
        cr.paint()
        cr.set_font_size(18)
        for name, (x, y, w, h, fill, words) in BUTTONS.items():
            cr.set_source_rgb(*fill)
            cr.rectangle(x, y, w, h)
            cr.fill_preserve()
            cr.set_source_rgb(0.35, 0.35, 0.4)
            cr.stroke()
            if words:
                text(cr, x + 40, y + 31, words)
        if "son" in state["on"]:
            text(cr, 45, 280, "✓")
        text(cr, 78, 280, "Son")
        text(cr, 40, 360, state["status"])

    def pressed(_gesture, _n, px: float, py: float) -> None:
        for name, (x, y, w, h, _fill, _words) in BUTTONS.items():
            if x <= px <= x + w and y <= py <= y + h:
                with LOG.open("a") as f:
                    f.write(name + "\n")
                state["on"].add(name)
                state["status"] = SAID[name]
                area.queue_draw()

    click = Gtk.GestureClick()
    click.connect("pressed", pressed)
    area.add_controller(click)
    area.set_draw_func(draw)
    window = Gtk.ApplicationWindow(application=app, title="Dessin")
    window.set_child(area)
    window.present()


if __name__ == "__main__":
    app = Gtk.Application(application_id=APP_ID)
    app.connect("activate", build)
    app.run([])
