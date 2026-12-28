"""
What a real desktop puts around the windows, for the desktop benches: a
wallpaper, a top bar that reserves its room, and a dock that does not — it lies
OVER the bottom of the tiled windows. Run inside the private niri only.

    python tests/bench_desktop_shell.py [--wallpaper FILE] [--dock WIDTH]

Without a picture, the wallpaper is drawn: a blue sky fading into rocks, blues
near the colour of a focus ring.
"""
from __future__ import annotations

import argparse

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gtk, GtkLayerShell  # noqa: E402

BAR, DOCK = 40, 44


def surface(layer, edges, size, draw, exclusive: int = 0) -> None:
    win = Gtk.Window()
    GtkLayerShell.init_for_window(win)
    GtkLayerShell.set_layer(win, layer)
    for edge in edges:
        GtkLayerShell.set_anchor(win, edge, True)
    GtkLayerShell.set_exclusive_zone(win, exclusive)
    win.set_size_request(*size)
    win.set_app_paintable(True)
    win.connect("draw", lambda w, cr: draw(cr, w.get_allocated_width(), w.get_allocated_height()))
    win.show_all()
    win.input_shape_combine_region(cairo.Region())


def sky(cr: cairo.Context, w: int, h: int) -> None:
    fade = cairo.LinearGradient(0, 0, 0, h)
    for at, colour in ((0, (52, 101, 170)), (0.45, (150, 186, 222)), (0.55, (40, 70, 105)),
                       (0.8, (36, 98, 148)), (1, (225, 232, 240))):
        fade.add_color_stop_rgb(at, *(c / 255 for c in colour))
    cr.set_source(fade)
    cr.paint()


def plain(colour):
    def draw(cr, w, h):
        cr.set_source_rgb(*(c / 255 for c in colour))
        cr.paint()
    return draw


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--wallpaper", help="a picture, scaled to fill the screen")
    ap.add_argument("--dock", type=int, default=900, help="width of the dock, 0 for none")
    opts = ap.parse_args()
    screen = Gdk.Display.get_default().get_monitor(0).get_geometry()
    wall = sky
    if opts.wallpaper:
        pix = GdkPixbuf.Pixbuf.new_from_file(opts.wallpaper)
        scale = max(screen.width / pix.get_width(), screen.height / pix.get_height())
        pix = pix.scale_simple(round(pix.get_width() * scale), round(pix.get_height() * scale),
                               GdkPixbuf.InterpType.BILINEAR)

        def wall(cr, w, h):
            Gdk.cairo_set_source_pixbuf(cr, pix, (w - pix.get_width()) / 2, (h - pix.get_height()) / 2)
            cr.paint()
    L, E = GtkLayerShell.Layer, GtkLayerShell.Edge
    surface(L.BACKGROUND, (E.LEFT, E.RIGHT, E.TOP, E.BOTTOM), (-1, -1), wall, -1)
    surface(L.TOP, (E.LEFT, E.RIGHT, E.TOP), (-1, BAR), plain((24, 24, 32)), BAR)
    if opts.dock:
        surface(L.TOP, (E.BOTTOM,), (opts.dock, DOCK), plain((30, 30, 40)))
    Gtk.main()


if __name__ == "__main__":
    main()
