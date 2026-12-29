"""
Files done directly (``services/files.py``), offline, in a throwaway HOME: every
bound has its refusal, « delete » is the desktop's trash, and « done » is only
what the disk shows.

    python tests/test_files.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import contextlib
import io
import os
import re
import urllib.parse
from dataclasses import replace
from pathlib import Path

import loquivox.config as config_module
from loquivox import i18n
from loquivox.services import desktop, files, interrupt, plugins
from loquivox.services.ai import AIService
from loquivox.services.consent import FAILED, Held, Notice
from loquivox.services.talk import TalkSession
from loquivox.state import STATE

HOME = files.home()
OUTSIDE = Path(_hermetic.HOME + "-outside")
os.environ["NIRI_SOCKET"] = "fake"
config_module.CFG = replace(config_module.CFG, DESKTOP=True)


def write(rel: str, text: str = "texte", mode: int = 0o644) -> Path:
    path = HOME / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)
    return path


def session(said: str = "fais-le") -> TalkSession:
    STATE.talk_session = s = TalkSession(write=False)
    s.desks.consent.wait = 0.1
    s.add_user(said)
    return s


def call(tool: str, **args) -> str:
    session()
    with contextlib.redirect_stdout(io.StringIO()):
        return files.perform(tool, args)


def snapshot() -> dict:
    """Everything under the home and the outside folder, contents included."""
    found = {}
    for root in (HOME, OUTSIDE):
        for dirpath, dirs, names in os.walk(root):
            for one in dirs + names:
                p = Path(dirpath, one)
                if ".local" in p.parts or ".config" in p.parts or ".cache" in p.parts:
                    continue
                found[str(p)] = (os.readlink(p) if p.is_symlink()
                                 else p.read_bytes() if p.is_file() else "dir")
    return found


def refused(tool: str, **args) -> str:
    """The call fails or asks, and nothing on the disk moves."""
    before = snapshot()
    out = call(tool, **args)
    assert out.startswith(FAILED) or isinstance(out, Notice), (tool, args, out)
    assert snapshot() == before, (tool, args, "the disk changed")
    return out


def done(tool: str, **args) -> str:
    out = call(tool, **args)
    assert not out.startswith(FAILED) and not isinstance(out, Notice), (tool, args, out)
    return out


def setup() -> None:
    OUTSIDE.mkdir(exist_ok=True)
    (OUTSIDE / "secret.txt").write_text("dehors")
    for rel in ("Documents", "Downloads", "Projets/a", "Projets/b"):
        (HOME / rel).mkdir(parents=True, exist_ok=True)
    write("Documents/Rapport.pdf", "rapport")
    write("Documents/note.txt", "note")
    write("facture.txt", "facture")
    write(".ssh/id_ed25519", "clé")
    write(".env", "TOKEN=x")


def test_actions() -> None:
    assert "vacances" in done("files_create_folder", name="vacances")
    assert (HOME / "vacances").is_dir()
    out = done("files_create_folder", name="Été", place="documents")
    assert (HOME / "Documents" / "Été").is_dir() and "Documents" in out, out
    done("files_rename", name="rapport", new_name="bilan", place="Documents")
    assert (HOME / "Documents" / "bilan.pdf").read_text() == "rapport", "the extension is kept"
    done("files_move", name="bilan", place="Documents", to="ete")
    assert (HOME / "Documents" / "Été" / "bilan.pdf").is_file()
    done("files_copy", name="facture", to="Documents")
    assert (HOME / "Documents" / "facture.txt").read_text() == "facture" and (HOME / "facture.txt").is_file()
    done("files_copy", name="facture.txt")
    assert (HOME / "facture (copy).txt").is_file()
    done("files_copy", name="Été", place="Documents", to="Projets/a")
    assert (HOME / "Projets" / "a" / "Été" / "bilan.pdf").read_text() == "rapport"
    print("✓ create, rename, move and copy are done and seen on the disk")


def test_outside() -> None:
    for args in ({"name": "secret.txt", "place": str(OUTSIDE)}, {"name": str(OUTSIDE / "secret.txt")},
                 {"name": "passwd", "place": "/etc"}, {"name": "/etc/passwd"},
                 {"name": "x", "place": "../.."}, {"name": "x", "place": "/"}):
        out = refused("files_trash", **args)
        assert "outside" in out, out
    refused("files_move", name="facture", to=str(OUTSIDE))
    refused("files_copy", name="facture", to="/tmp")
    refused("files_create_folder", name="x", place="/var")
    refused("files_rename", name="facture", new_name="../x")
    print("✓ outside the personal folder: refused")


def test_hidden() -> None:
    for tool, args in (("files_trash", {"name": ".env"}), ("files_open", {"name": ".env"}),
                       ("files_copy", {"name": "id_ed25519", "place": ".ssh"}),
                       ("files_move", {"name": "facture", "to": ".ssh"}),
                       ("files_create_folder", {"name": ".secret"}),
                       ("files_rename", {"name": "facture", "new_name": ".facture"})):
        out = refused(tool, **args)
        assert "hidden" in out, (tool, args, out)
    print("✓ hidden files and folders: refused")


def test_links() -> None:
    (HOME / "sortie").symlink_to(OUTSIDE)
    (HOME / "fuite.txt").symlink_to(OUTSIDE / "secret.txt")
    (HOME / "cles").symlink_to(HOME / ".ssh")
    for tool, args in (("files_trash", {"name": "secret.txt", "place": "sortie"}),
                       ("files_open", {"name": "fuite.txt"}), ("files_copy", {"name": "fuite.txt"}),
                       ("files_trash", {"name": "sortie"}), ("files_move", {"name": "facture", "to": "sortie"}),
                       ("files_copy", {"name": "id_ed25519", "place": "cles"}),
                       ("files_create_folder", {"name": "x", "place": "sortie"})):
        refused(tool, **args)
    # a link that stays inside is renamed itself, not what it leads to
    (HOME / "raccourci").symlink_to(HOME / "Documents" / "note.txt")
    done("files_rename", name="raccourci", new_name="lien")
    assert (HOME / "lien.txt").is_symlink() or (HOME / "lien").is_symlink()
    assert (HOME / "Documents" / "note.txt").read_text() == "note"
    # a copied folder keeps its links as links: nothing outside is read into it
    (HOME / "Projets" / "b" / "vers").symlink_to(OUTSIDE)
    done("files_copy", name="b", place="Projets", to="Downloads")
    assert (HOME / "Downloads" / "b" / "vers").is_symlink()
    print("✓ a link that leads outside or to something hidden: refused")


def test_overwrite() -> None:
    write("Downloads/note.txt", "autre")
    (HOME / "vacances").mkdir(exist_ok=True)
    for tool, args in (("files_create_folder", {"name": "vacances"}),
                       ("files_rename", {"name": "facture.txt", "new_name": "facture (copy).txt"}),
                       ("files_rename", {"name": "a", "place": "Projets", "new_name": "b"}),
                       ("files_move", {"name": "note.txt", "place": "Documents", "to": "Downloads"}),
                       ("files_copy", {"name": "note.txt", "place": "Documents", "to": "Downloads"})):
        out = refused(tool, **args)
        assert "already exists" in out, out
    print("✓ an existing target: said, never overwritten")


def test_run() -> None:
    write("outil", "x", 0o755)
    write("script.sh", "echo")
    write("lance.desktop", "[Desktop Entry]\nExec=xterm")
    write("sans-nom", "#!/bin/sh\n")
    (HOME / "binaire").write_bytes(b"\x7fELF\x02")
    write("photo.jar", "x")
    (HOME / "doux").symlink_to(HOME / "script.sh")
    real = desktop.niri
    desktop.niri = lambda *a: (_ for _ in ()).throw(AssertionError(f"launched: {a}"))
    try:
        for name in ("outil", "script.sh", "lance.desktop", "sans-nom", "binaire", "photo.jar", "doux"):
            out = refused("files_open", name=name)
            assert "program or a script" in out, (name, out)
    finally:
        desktop.niri = real
    print("✓ an executable, a script, a .desktop: never opened")


def test_open() -> None:
    """Open is said only when a window shows it; a terminal handler is refused."""
    from gi.repository import Gio
    apps = Path(os.environ["XDG_DATA_HOME"]) / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    (apps / "org.example.Reader.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Reader\nExec=true %U\nMimeType=text/plain;\n")
    info = Gio.DesktopAppInfo.new_from_filename(str(apps / "org.example.Reader.desktop"))
    windows: list = []
    spawned: list = []
    appear = [True]

    def niri(*args):
        if args[0] == "windows":
            return list(windows)
        spawned.append(args)
        if appear[0]:
            windows.append({"id": 1, "app_id": "org.example.Reader", "title": "facture.txt — Reader",
                            "is_focused": True})
    real = desktop.niri, Gio.AppInfo.get_default_for_type, files.OPEN_SEC
    desktop.niri, files.OPEN_SEC = niri, 0.4
    Gio.AppInfo.get_default_for_type = lambda *a: info
    try:
        out = done("files_open", name="facture.txt")
        assert "is open" in out and spawned[-1][-1] == str(HOME / "facture.txt"), (out, spawned)
        appear[0] = False
        windows.clear()
        out = call("files_open", name="facture.txt")
        assert out.startswith(FAILED) and "no window" in out, out
        spawned.clear()
        (apps / "org.example.Reader.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Vi\nExec=true %U\nTerminal=true\n")
        info = Gio.DesktopAppInfo.new_from_filename(str(apps / "org.example.Reader.desktop"))
        out = refused("files_open", name="facture.txt")
        assert not spawned, spawned
    finally:
        desktop.niri, Gio.AppInfo.get_default_for_type, files.OPEN_SEC = real
    print("✓ open: said when a window shows it, else not; no terminal launched for a file")


def test_trash() -> None:
    write("vieux.txt", "à jeter")
    out = done("files_trash", name="vieux")
    assert "restored" in out and not (HOME / "vieux.txt").exists(), out
    # the desktop's own trash (freedesktop): the record says from where, the content is there
    trash = Path(os.environ["XDG_DATA_HOME"]) / "Trash"
    info = next(i for i in (trash / "info").glob("*.trashinfo") if "vieux" in i.name)
    path = re.search(r"^Path=(.*)$", info.read_text(), re.M).group(1)
    assert urllib.parse.unquote(path) == str(HOME / "vieux.txt")
    assert (trash / "files" / info.stem).read_text() == "à jeter"
    source = Path(files.__file__).read_text()
    for erase in ("unlink", "rmtree", "rmdir", "os.remove", ".delete(", "os.replace", "os.rename",
                  "OVERWRITE,", "FileCopyFlags.OVERWRITE"):
        assert erase not in source, erase
    refused("files_trash", name="Documents")
    refused("files_trash", name="nulle part")
    print("✓ trash: restorable from the desktop's trash, and nothing in the code erases")


def test_several() -> None:
    write("Devis.pdf")
    write("Devis.odt")
    out = refused("files_trash", name="devis")
    assert isinstance(out, Notice) and "Devis.pdf" in out and "Devis.odt" in out, out
    write("Documents/seul.txt")
    out = refused("files_trash", name="seul")       # place not said: the personal folder
    assert isinstance(out, Notice) and "Documents/seul.txt" in out, out
    (HOME / "Projets" / "a" / "photos").mkdir()
    (HOME / "Projets" / "b" / "photos").mkdir()
    out = refused("files_create_folder", name="x", place="photos")
    assert isinstance(out, Notice) or "no folder" in out, out
    out = done("files_create_folder", name="ici")
    assert "your personal folder" in out, out
    print("✓ several candidates: a question; a place not said: the personal folder, and it says so")


def test_disk_decides() -> None:
    """A gesture that « succeeds » and leaves the disk as it was is not done."""
    from gi.repository import Gio
    write("reste.txt")

    class Deaf:
        def __getattr__(self, _name):
            return lambda *a, **k: True
    real_gio, real_mkdir = files._gio, os.mkdir
    files._gio, os.mkdir = lambda p: Deaf(), lambda *a, **k: None
    try:
        for tool, args in (("files_trash", {"name": "reste"}), ("files_move", {"name": "reste", "to": "Downloads"}),
                           ("files_rename", {"name": "reste", "new_name": "parti"}),
                           ("files_create_folder", {"name": "fantome"})):
            out = refused(tool, **args)
            assert "not done" in out, (tool, out)
        # and through the agent loop, whatever the model claims
        s = session("mets reste à la corbeille")
        real = AIService.complete

        def model(messages, tool_calls_out=None, **_kw):
            if not any(m.get("role") == "tool" for m in messages):
                tool_calls_out.append({"id": "c", "name": "files_trash", "arguments": '{"name": "reste"}'})
                return ""
            return "C'est fait."
        AIService.complete = staticmethod(model)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                said = s.consult()
        finally:
            AIService.complete = real
        assert "C'est fait" not in said and "failed" in said, said
    finally:
        files._gio, os.mkdir = real_gio, real_mkdir
    assert Gio
    print("✓ « done » only when the disk shows it")


def test_direct_consent_and_halt() -> None:
    s = session("crée le dossier direct")
    assert {t for t in s.desks.direct if t.startswith("files_")} == set(files.TOOLS)
    assert s.reserve_direct()
    with contextlib.redirect_stdout(io.StringIO()):
        status, said, _q = s.act_directly("files_create_folder", '{"name": "direct"}')
    assert status == "done" and "direct" in said and (HOME / "direct").is_dir(), (status, said)
    before = snapshot()
    out = call("files_trash", name="direct", user_doubt="vague")
    assert isinstance(out, Held) and "direct" in out.question, out
    s = session()
    s.desks.consent.notified()          # nothing said since a notification
    with contextlib.redirect_stdout(io.StringIO()):
        out = files.perform("files_create_folder", {"name": "non"})
    assert isinstance(out, Notice) and snapshot() == before, out
    s = session()
    interrupt.stop("key")
    with contextlib.redirect_stdout(io.StringIO()):
        out = files.perform("files_create_folder", {"name": "arret"})
    assert "STOPPED" in out and snapshot() == before, out
    interrupt.spoke()
    interrupt.user_turn("continue")
    done("files_create_folder", name="arret")
    print("✓ direct, the spoken yes, « nothing unless you spoke » and the halt hold")


def test_halt_mid_copy() -> None:
    """A halt during a copy stops it; the half copy goes to the trash, never erased."""
    write("gros.bin", "x" * 40)
    session()
    real, seen = (files.CHUNK, files._guard), []

    def guard() -> None:
        seen.append(1)
        if len(seen) == 6:          # a few chunks in
            interrupt.stop("voice")
        real[1]()
    files.CHUNK, files._guard = 4, guard
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            out = files.perform("files_copy", {"name": "gros.bin"})
    finally:
        files.CHUNK, files._guard = real
    assert out.startswith(FAILED) and "STOPPED" in out, out
    assert (HOME / "gros.bin").read_text() == "x" * 40 and not (HOME / "gros (copy).bin").exists()
    trash = Path(os.environ["XDG_DATA_HOME"]) / "Trash" / "files"
    assert 0 < (trash / "gros (copy).bin").stat().st_size < 40
    interrupt.spoke()
    interrupt.user_turn("continue")
    print("✓ a halt mid-copy: stopped, the half copy in the trash")


def test_switch() -> None:
    assert files.enabled()
    for off in ({"DESKTOP": False}, {"DESKTOP_FILES": False}):
        real = config_module.CFG
        config_module.CFG = replace(real, **off)
        assert not files.enabled(), off
        assert not [t for t in plugins.Desks(chat=True).direct if t.startswith("files_")]
        config_module.CFG = real
    print("✓ on only with desktop control, and its own box")


if __name__ == "__main__":
    i18n.set_language("en")
    setup()
    for test in (test_actions, test_outside, test_hidden, test_links, test_overwrite, test_run,
                 test_open, test_trash, test_several, test_disk_decides,
                 test_direct_consent_and_halt, test_halt_mid_copy, test_switch):
        test()
    STATE.talk_session = None
