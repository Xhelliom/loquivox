"""
An application whose main loop is busy drawing, ``BUSY`` ms of every 16: what a
loaded desktop makes of any application for whoever reads it through AT-SPI,
since it answers the bus between two frames only. For ``bench_desktop_slow.py``.

    python tests/bench_desktop_busy.py [BUSY]
"""
from __future__ import annotations

import sys
import time

APP_ID, BUSY, CONTROLS = "org.loquivox.bench.Busy", 14, 350


def main() -> None:
    import gi                       # in here: the bench imports this file with GTK 3
    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    busy = int(sys.argv[1]) if len(sys.argv) > 1 else BUSY

    def work() -> bool:
        end = time.monotonic() + busy / 1000
        while time.monotonic() < end:
            pass
        return True

    def activate(app) -> None:
        window = Gtk.ApplicationWindow(application=app, title="occupée")
        scroll = Gtk.ScrolledWindow()
        grid = Gtk.FlowBox(max_children_per_line=10)
        for i in range(CONTROLS):
            grid.append(Gtk.Button(label=f"bouton {i}"))
        entry = Gtk.Entry()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(entry)
        scroll.set_child(grid)
        scroll.set_vexpand(True)
        box.append(scroll)
        window.set_child(box)
        window.present()
        entry.grab_focus()
        if busy:
            GLib.timeout_add(16, work, priority=GLib.PRIORITY_HIGH)

    application = Gtk.Application(application_id=APP_ID)
    application.connect("activate", activate)
    application.run([])


if __name__ == "__main__":
    main()
