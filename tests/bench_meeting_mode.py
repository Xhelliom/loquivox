"""
Meeting mode as a person sees it: the real panel, bubble and capture code in a
private niri, recorders that write zeros, a picture of each step.

    python tests/bench_meeting_mode.py --out DIR [--tools DIR]

It clicks the panel's own buttons (their « clicked » signal) and checks on the
pictures that the red dot is there while recorders run and at no other moment,
also above a full-screen window and after the panel's window was destroyed.
Then the notes: the message that they are ready, and the window of past meetings
(read, send, delete), on the invented meeting of docs/explorations/2026-12-24-banc-notes
whose notes a real local model drafted (``NOTES``); no model runs here.
No microphone, no sound server: the sandbox has neither.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import niri_session as ns  # noqa: E402


def red(path: Path) -> int:
    """Pixels of the witness's dot, at the top of the screen."""
    import cairo
    import numpy as np
    image = cairo.ImageSurface.create_from_png(str(path))
    a = np.ndarray((image.get_height(), image.get_width(), 4), np.uint8, image.get_data(),
                   strides=(image.get_stride(), 4, 1))[:90, 600:1320].astype(int)
    return int(((a[..., 2] > 230) & (abs(a[..., 1] - 77) < 25) & (abs(a[..., 0] - 79) < 25)).sum())


BENCH = ROOT / "docs/explorations/2026-12-24-banc-notes"
NOTES = BENCH / "whisper-small-qwen14-appli.json"


def notes_steps(s, out: Path, on_gtk, mode, panel) -> bool:
    """What the user sees of the notes; True if sending and deleting ask first."""
    import shutil
    from gi.repository import Gtk
    from loquivox.services import meeting_notes as mn, meeting_transcribe as mt
    from loquivox.ui.meetings_window import MeetingsWindow

    def shot(name: str) -> None:
        time.sleep(0.8)
        s.screenshot(out / f"{name}.png")

    def press(root, text: str) -> None:
        def walk(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label() == text:
                widget.clicked()
                return True
            return isinstance(widget, Gtk.Container) and any(walk(c) for c in widget.get_children())
        assert on_gtk(lambda: walk(root())), text

    for folder in mt.meetings_dir().iterdir():
        shutil.rmtree(folder)
    folders = [mt.meetings_dir() / name for name in ("2026-12-22_14-30-00", "2026-12-28_10-00-00")]
    for folder in folders:
        folder.mkdir()
        (folder / "transcript.md").write_text((BENCH / "whisper-small/appli.md").read_text())
    sent: list = []
    mn.local_model = lambda: Path("Qwen3-14B-Q4_K_M.gguf")
    mn.needed_gb = lambda _model: 0.0
    mn.draft_local = lambda *_a: (lambda r: (r["text"], r["left_out"]))(json.loads(NOTES.read_text())[0])
    mn.draft_agent = lambda request: sent.append(request) or mn.draft_local()
    mn.agent_name = lambda: ("anthropic", "claude-sonnet-5-6")
    mode.notes.write(folders[1])
    shot("9-notes-pretes")
    press(lambda: panel._note, "Ouvrir")
    shot("10-les-notes")
    window = lambda: MeetingsWindow._instance
    press(window, "Transcription")
    shot("11-la-transcription")
    press(window, "Notes")
    press(window, "Envoyer pour de meilleures notes…")
    shot("12-envoyer-demande-d-abord")
    asked = not sent
    press(window, "Annuler")
    press(window, "Supprimer…")
    shot("13-supprimer-demande-d-abord")
    asked = asked and folders[1].exists()
    press(window, "Supprimer cette réunion")
    shot("14-supprimee")

    def settings() -> None:
        from loquivox.ui.settings_dialog import SettingsDialog
        SettingsDialog.show()
        tabs = SettingsDialog._instance.get_child().get_children()[0]
        tabs.set_current_page(3)
        tabs.get_nth_page(3).set_current_page(6)
    on_gtk(lambda: (window().destroy(), settings()))
    shot("15-reglages")
    return asked and not sent and not folders[1].exists() and folders[0].exists()


def scenario(s, out: Path, report: dict) -> None:
    import test_meeting_mode as t
    from gi.repository import GLib, Gtk
    from loquivox.handlers import companion as comp, meeting as mm
    from loquivox.state import STATE
    from loquivox.ui.companion_bubble import CompanionBubble
    from loquivox.ui.meeting_panel import MeetingPanel

    def on_gtk(fn):
        box, there = [], threading.Event()
        GLib.idle_add(lambda: (box.append(fn()), there.set())[0] and False)
        assert there.wait(5)
        return box[0]

    def step(name: str) -> None:
        time.sleep(0.8)
        s.screenshot(out / f"{name}.png")
        report[name] = dict(red=red(out / f"{name}.png"), recorders=t.running(), state=STATE.meeting)

    def press(text: str) -> None:
        def walk(widget):
            if isinstance(widget, Gtk.Button) and widget.get_label() == text:
                widget.clicked()
                return True
            return isinstance(widget, Gtk.Container) and any(walk(c) for c in widget.get_children())
        assert on_gtk(lambda: walk(panel._win)), text
        time.sleep(0.2)
        mode.settle()

    _m, c, _ = t.make()
    c.bubble = on_gtk(CompanionBubble)
    panel = MeetingPanel(lambda: mode.confirm(), lambda: mode.stop(), lambda: mode.resume())
    mode = mm._mode = mm.MeetingMode(panel, watch=False)
    mode.toggle()
    mode.settle()
    step("1-prevenir")
    press("Copier la phrase")
    press("Ils sont prévenus : enregistrer")
    step("2-enregistrement")
    full = on_gtk(lambda: Gtk.Window(title="visio"))
    on_gtk(lambda: (full.fullscreen(), full.show_all()))
    step("3-plein-ecran")
    on_gtk(lambda: (full.destroy(), panel._win.destroy()))
    time.sleep(1.2)
    step("4-fenetre-detruite-puis-remise")
    c.toggle_silence()
    step("5-touche-silence-refusee")
    mode.away("lock", True)
    mode.settle()
    step("6-pause-verrouillage")
    press("Reprendre")
    step("7-reprise")
    press("Terminer")
    step("8-terminee")
    want = {"2": 1, "3": 1, "4": 1, "5": 1, "7": 1}
    report["ok"] = all((v["red"] > 20) == (v["recorders"] == 2) == (k[0] in want)
                       and v["recorders"] in (0, 2) for k, v in report.items())
    report["notes_ok"] = notes_steps(s, out, on_gtk, mode, panel)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    opts = ap.parse_args()
    out, tools = opts.out.resolve(), (opts.tools or ns.DEFAULT_TOOLS).resolve()
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        read_only = [ROOT] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                              if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out)], tools, read_only, [out])
    report: dict = {}
    with ns.NiriSession(Path("/tmp/s0")) as s:
        os.environ.update(s.env)
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk
        Gtk.init([])
        from loquivox.i18n import set_language
        set_language("fr")

        def work() -> None:
            try:
                scenario(s, out, report)
            except BaseException:
                import traceback
                traceback.print_exc()
            finally:
                GLib.idle_add(Gtk.main_quit)
        threading.Thread(target=work, daemon=True).start()
        Gtk.main()
    print(json.dumps(report, indent=1))
    return 0 if report.get("ok") and report.get("notes_ok") else 1


if __name__ == "__main__":
    sys.exit(main())
