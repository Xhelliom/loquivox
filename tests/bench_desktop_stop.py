"""
Desktop bench, the halt and the cursor: the real plugin and the real Cua Driver
in a private niri, with a GTK loop so the companion's cursor is shown.

    python tests/bench_desktop_stop.py --tools DIR --out DIR

No model and no token. It measures, during real typing into the text editor, how
long after each way of saying stop the last character lands, then records what
the user sees of a click and of typing (frames in ``--out``). The sandbox has no
input device: the key and the mouse are events handed to the plugin's watcher as
evdev would hand them; a real keyboard and mouse remain to be tried by hand.
Recognising « stop » is not counted: the clock starts when the word is known.

Exit code: 0 every halt under 100 ms, 1 not, 3 something is missing.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Callable, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import niri_session as ns  # noqa: E402

LIMIT_MS = 100.0
#: prints "monotonic length" each time the editor's longest text changes
_FOLLOW = """
import sys, time, gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
Atspi.init()
def texts(n, d=0):
    if n is None or d > 40: return
    try:
        if n.is_text() and n.get_role_name() == "text": yield n
        for i in range(n.get_child_count()): yield from texts(n.get_child_at_index(i), d + 1)
    except Exception: return
apps = [Atspi.get_desktop(0).get_child_at_index(i) for i in range(Atspi.get_desktop(0).get_child_count())]
nodes = [n for a in apps if a and "text-editor" in a.get_name() for n in texts(a)]
last = -1
while True:
    size = max(Atspi.Text.get_character_count(n) for n in nodes)
    if size != last:
        print(time.monotonic(), size, flush=True)
        last = size
    time.sleep(0.002)
"""


class Follow:
    def __init__(self, s) -> None:
        self.seen: List[Tuple[float, int]] = []
        self.proc = s.spawn(sys.executable, "-c", _FOLLOW, stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._read, daemon=True).start()
        if not ns.wait_for(lambda: self.seen, 20):
            raise ns.SessionError("the editor's text cannot be followed")

    def _read(self) -> None:
        for line in self.proc.stdout:
            stamp, size = line.split()
            self.seen.append((float(stamp), int(size)))

    @property
    def size(self) -> int:
        return self.seen[-1][1]


def measure(s, follow: Follow, name: str, halt: Callable[[], None], board=None, engine="") -> dict:
    """Type a long text, halt once it flows, and see what still arrives."""
    from loquivox.services import desktop, interrupt
    interrupt.spoke()
    interrupt.user_turn("écris")                     # a new request
    b.run_tool("desktop_keys", {"app": b.EDITOR, "keys": ["ctrl", "a"]})
    b.run_tool("desktop_keys", {"app": b.EDITOR, "keys": ["delete"]})
    if not ns.wait_for(lambda: follow.size == 0, 10, 0.02):
        raise ns.SessionError(f"the editor did not empty: {follow.size}")
    text = ("le renard brun saute par dessus le chien. " * 47)[:1990]
    result: List[str] = []

    def call() -> str:
        return desktop.perform("desktop_type", {"app": b.EDITOR, "text": text})

    def caught() -> int:
        if not ns.wait_for(lambda: 20 < follow.size < len(text), 30, 0.002):
            raise ns.SessionError(f"typing was never caught in flight: {follow.size} characters, {result}")
        return follow.size

    if engine:          # from inside a real talk loop, which ends on the Escape it gets
        with b.conversation(board, call, engine) as talk:
            talk["go"].set()
            result = talk["results"]
            before = caught()
            began = time.monotonic()
            halt()
        returned = (time.monotonic() - began) * 1000
        heard = talk["dropped"] is True             # the loop got its Escape too
    else:
        typing = threading.Thread(target=lambda: result.append(call()))
        typing.start()
        before = caught()
        began = time.monotonic()
        halt()
        typing.join(10)
        returned = (time.monotonic() - began) * 1000
    time.sleep(1.5)
    after = [t for t, _n in follow.seen if t > began]
    last = (max(after) - began) * 1000 if after else 0.0
    row = {"means": name, "last_character_ms": round(last, 1), "call_returned_ms": round(returned, 1),
           "typed": follow.size, "typed_at_halt": before, "of": len(text),
           "ok": last < LIMIT_MS and follow.size < len(text) and result[0].startswith("ÉCHEC")}
    if engine:          # its conversation is over: the next call would belong to another
        row["ok"] = row["ok"] and heard
    else:
        refused = desktop.perform("desktop_keys", {"app": b.EDITOR, "keys": ["ctrl", "a"]})
        row["ok"] = row["ok"] and "STOPPED" in refused   # nothing more until the user asks again
    print(f"{'✓' if row['ok'] else '✗'} {name:28} last character {last:6.1f} ms after the halt, "
          f"{follow.size}/{len(text)} typed")
    return row


class Recorder:
    """What a person in front of the private screen sees, frame by frame."""
    AREA = ("-s", "0.5")

    def __init__(self, s, out: Path) -> None:
        self.s, self.out, self.over = s, out, threading.Event()
        out.mkdir(parents=True, exist_ok=True)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        stamps = []
        while not self.over.is_set():
            path = self.out / f"f{len(stamps):04}.png"
            stamps.append(time.monotonic())
            subprocess.run(["grim", "-l", "1", *self.AREA, str(path)], env=self.s.outer_env,
                           capture_output=True, timeout=30)
        (self.out / "frames.txt").write_text("".join(
            f"file f{i:04}.png\nduration {(stamps[i + 1] if i + 1 < len(stamps) else t + 0.5) - t:.3f}\n"
            for i, t in enumerate(stamps)))

    def close(self) -> None:
        self.over.set()
        self.thread.join()


def scenario(s, out: Path, hands: List[b.Hands], quit_loop: Callable[[], None], report: dict) -> None:
    from evdev import ecodes

    from loquivox.handlers.companion import Companion
    from loquivox.handlers.mode import ModeHandler
    from loquivox.services import desktop, interrupt
    try:
        follow = Follow(s)
        desktop.make_cursor, real = lambda: None, desktop.make_cursor   # the halt first, bare

        means = [
            ("Échap", lambda: hands[-1].push(ecodes.EV_KEY, ecodes.KEY_ESC)),
            ("another key", lambda: hands[-1].push(ecodes.EV_KEY, ecodes.KEY_A)),
            ("mouse movement", lambda: hands[-1].push(ecodes.EV_REL, ecodes.REL_X, 300)),
            ("mouse click", lambda: hands[-1].push(ecodes.EV_KEY, ecodes.BTN_LEFT)),
            ("mouse wheel", lambda: hands[-1].push(ecodes.EV_REL, ecodes.REL_WHEEL, 1)),
            ("« stop » heard", lambda: interrupt.partial("stop")),
            ("click on the bubble", lambda: Companion.click(NS(set_mode=lambda m: None))),
            ("button of the talk bubble", lambda: ModeHandler.talk_click("finish")),
        ]
        report["halts"] = [measure(s, follow, *m) for m in means]
        mouse, desktop.input_devices = desktop.input_devices, lambda: hands.append(b.Pad()) or [hands[-1]]
        report["halts"].append(measure(s, follow, "touchpad glide", lambda: hands[-1].glide()))
        desktop.input_devices = mouse
        # a keyboard with the kernel's grab, and the real loops reading it
        board, bare = b.Keyboard(), desktop.input_devices
        desktop.input_devices = lambda: [board.open()]
        for name, engine in (("Échap, cascade talk loop", "cascade"), ("Échap, grabbed server loop", "server")):
            report["halts"].append(measure(s, follow, name, lambda: board.press(ecodes.KEY_ESC), board, engine))
        desktop.input_devices = bare

        # after all those kills: no key left down, a new request types straight
        interrupt.spoke()
        interrupt.user_turn("écris")
        b.run_tool("desktop_keys", {"app": b.EDITOR, "keys": ["ctrl", "a"]})
        b.run_tool("desktop_type", {"app": b.EDITOR, "text": "après l'arrêt, tout va : AbC 123"})
        report["clean_after"] = bool(ns.wait_for(
            lambda: any(t.strip() == "après l'arrêt, tout va : AbC 123"
                        for t in s.texts("gnome-text-editor")), 5, 0.3))

        # what the user sees
        desktop.make_cursor = real
        interrupt.spoke()
        interrupt.user_turn("ouvre un onglet")
        points: list = []
        cursor = desktop.make_cursor()
        act = cursor.act
        cursor.act = lambda point, gesture, text, **kw: points.append(
            (gesture, point, text)) or act(point, gesture, text, **kw)
        rec = Recorder(s, out / "frames")
        time.sleep(0.5)
        tree = b.run_tool("desktop_read", {"app": b.EDITOR})
        row = next(int(line[1:line.index("]")]) for line in tree.splitlines() if 'button "Nouvel onglet"' in line)
        b.run_tool("desktop_click", {"app": b.EDITOR, "row": row})
        time.sleep(0.8)
        b.run_tool("desktop_type", {"app": b.EDITOR, "text": "rendez-vous Noël à 14 h"})
        time.sleep(1.0)
        b.run_tool("desktop_keys", {"app": b.EDITOR, "keys": ["ctrl", "a"]})
        time.sleep(1.0)
        s.niri("action", "toggle-window-floating")      # niri gives this one's place itself
        time.sleep(0.8)
        b.run_tool("desktop_read", {"app": b.EDITOR})
        b.run_tool("desktop_keys", {"app": b.EDITOR, "keys": ["right"]})
        time.sleep(1.0)
        rec.close()
        report["cursor"] = points
        print("cursor:", json.dumps(points, ensure_ascii=False))
    except BaseException as e:
        report["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        desktop.shutdown()
        quit_loop()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path, default=ns.DEFAULT_TOOLS)
    ap.add_argument("--out", type=Path, required=True)
    opts = ap.parse_args(argv)
    out, tools = opts.out.resolve(), opts.tools.resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix} if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out)], tools, read_only, [out])
    report: dict = {"load": os.getloadavg()}
    with ns.NiriSession(Path("/tmp/s0")) as s:
        b.set_the_scene(s, b.TASKS[0])
        b.CURSOR = True                     # drawn for real, below
        b.configure(s, (b.EDITOR,))
        from loquivox.services import desktop
        from loquivox.ui.companion_cursor import CompanionCursor
        hands: List[b.Hands] = []
        desktop.input_devices = lambda: hands.append(b.Hands()) or [hands[-1]]
        desktop.make_cursor = lambda cursor=CompanionCursor(): cursor
        import loquivox.state
        loquivox.state.STATE.talk_session = None
        from gi.repository import GLib, Gtk
        worker = threading.Thread(target=scenario, daemon=True,
                                  args=(s, out, hands, lambda: GLib.idle_add(Gtk.main_quit), report))
        worker.start()
        Gtk.main()
        worker.join()
    (out / "stop.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    ok = "error" not in report and report.get("clean_after") and all(r["ok"] for r in report.get("halts", [None]))
    print("load average:", report["load"], "— clean after the halts:", report.get("clean_after"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
