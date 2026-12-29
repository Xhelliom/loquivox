"""
Files without driving the file manager: create a folder, rename, move, copy,
open, put in the trash. Done by the code in milliseconds, and said done only
when the disk shows it: no picture, no second model.

The bounds, checked before the question and again just before the act:

* inside the personal folder only, every path resolved (symbolic links too);
* nothing hidden (keys, configuration), neither as named nor where a link leads;
* never an overwrite, and no deletion at all: « delete » is the desktop's trash;
* opening never runs anything (executable, script, .desktop…), and the program
  that shows the file obeys ``services/desktop``'s refusals;
* consent (``consent.guarded``, under ``[desktop] confirm``) and halts
  (``services/interrupt``) as for desktop control, whose switch it needs.

The model gives names as spoken, never a command. Several candidates are a
question, never a pick; a place not said is the personal folder, and is said.
Contents of files are not read.

    python -m loquivox.services.files     # self-check
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import contextlib
import os
import shutil
import stat
import time
import unicodedata
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import loquivox.config as config_module
from loquivox.i18n import _
from loquivox.services import consent, interrupt, progress, request_timing
from loquivox.services.consent import FAILED, Notice
from loquivox.services.plugins import Plugin, register

#: how long a window is waited for after a file is opened
OPEN_SEC = 10.0
#: candidates listed in a question
MANY = 6
CHUNK = 1 << 20

#: what a spoken place may name; the folder itself comes from the user's XDG dirs
_PLACES = {
    "DOCUMENTS": ("documents", "document"),
    "DOWNLOAD": ("téléchargements", "telechargements", "downloads", "download"),
    "PICTURES": ("images", "pictures", "photos"),
    "MUSIC": ("musique", "music"),
    "VIDEOS": ("vidéos", "videos"),
    "DESKTOP": ("bureau", "desktop"),
}
_HOME_WORDS = ("", "~", "home", "dossier personnel", "dossier perso", "personal folder",
               "home folder", "accueil", "maison")

#: never opened, whatever its mode says: opening it may run it
_RUNS = frozenset(
    "desktop sh bash zsh fish py pyw pl rb lua js jar run bin exe msi bat cmd com scr "
    "ps1 vbs appimage flatpakref flatpakrepo deb rpm pkg apk".split())
_MAGIC = (b"#!", b"\x7fELF", b"MZ")


class Refused(ValueError):
    """A bound of this module: the sentence says which."""


class Ask(ValueError):
    """Several things fit, or the thing is elsewhere: a question, not a failure."""


class Stopped(ValueError):
    """The user halted."""


# -- halt ---------------------------------------------------------------------
_halted, _said = "", False


def _on_interrupt(kind: str, why: str) -> None:
    # the same rule as desktop control: only words said after the halt lift it
    global _halted, _said
    if kind == "stop":
        _halted, _said = why, False
    elif kind == "spoke":
        _said = True
    elif kind == "turn" and _said:
        _halted = ""


interrupt.subscribe(_on_interrupt)


def _guard() -> None:
    if _halted:
        raise Stopped(_("STOPPED by the user. Do not act until they ask again."))


# -- the bounds ---------------------------------------------------------------
def home() -> Path:
    return Path(os.path.realpath(os.path.expanduser("~")))


def shown(path: Path) -> str:
    """A path for the ear and the bubble: from the personal folder, never absolute."""
    if path == home():
        return _("your personal folder")
    return str(path.relative_to(home()))


def inside(path: Path) -> Path:
    """
    ``path`` with the links of its folders resolved, or ``Refused``. The last
    part stays as named (a link is renamed or trashed, not its target), but
    where it leads must be inside and not hidden either.
    """
    root = home()
    path = Path(os.path.normpath(path))
    entry = Path(os.path.realpath(path.parent)) / path.name if path != root else root
    for one in (entry, Path(os.path.realpath(entry))):
        if one != root and root not in one.parents:
            raise Refused(_("that is outside your personal folder: I do not touch it."))
        if any(part.startswith(".") for part in one.relative_to(root).parts):
            raise Refused(_("that is a hidden file or folder: I do not touch it."))
    return entry


def _plain(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).split())


def user_dir(key: str) -> Path:
    """The user's XDG folder ``key`` (``user-dirs.dirs``), English name without one."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    with contextlib.suppress(OSError, UnicodeDecodeError):
        for line in (config / "user-dirs.dirs").read_text(encoding="utf-8").splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and name == f"XDG_{key}_DIR":
                value = value.strip('"').replace("$HOME", str(Path.home()))
                return Path(value)
    return Path.home() / {"DOWNLOAD": "Downloads"}.get(key, key.capitalize())


def _special() -> List[Path]:
    return [Path(os.path.realpath(user_dir(k))) for k in _PLACES]


def _matches(folder: Path, name: str) -> List[Path]:
    """
    The entries of ``folder`` that ``name`` means: the exact name, else the same
    without case and accents, else the same without its extension. Hidden ones
    are not candidates.
    """
    exact = folder / name
    if not name.startswith(".") and os.path.lexists(exact):
        return [exact]
    try:
        entries = [p for p in folder.iterdir() if not p.name.startswith(".")]
    except OSError:
        return []
    wanted = _plain(name)
    return sorted([p for p in entries if _plain(p.name) == wanted]
                  or [p for p in entries if _plain(p.stem) == wanted])


def _one(found: List[Path], name: str) -> Path:
    if len(found) > 1:
        raise Ask("NOTHING WAS DONE: several fit, ask the user which one: "
                  + ", ".join(shown(p) for p in found[:MANY]))
    return found[0]


def folder(place: Any) -> Path:
    """The existing folder ``place`` means: unsaid = the personal folder."""
    said = str(place or "").strip().rstrip("/") or str(place or "").strip()
    root = home()
    if _plain(said) in _HOME_WORDS:
        return root
    if said.startswith(("/", "~")):
        path = inside(Path(os.path.expanduser(said)))
        if not path.is_dir():
            raise ValueError(_("there is no folder “{name}”.").format(name=said[:80]))
        return path
    at = root
    for i, part in enumerate(said.split("/")):
        if part == "..":
            raise Refused(_("that is outside your personal folder: I do not touch it."))
        if part.startswith("."):
            raise Refused(_("that is a hidden file or folder: I do not touch it."))
        found = [p for p in _matches(at, part) if p.is_dir()]
        if not found and i == 0:            # « Téléchargements », or a folder one level down
            key = next((k for k, words in _PLACES.items() if _plain(part) in map(_plain, words)), "")
            if key and user_dir(key).is_dir():
                found = [user_dir(key)]
            else:
                found = [p for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")
                         for p in _matches(d, part) if p.is_dir()]
        if not found:
            raise ValueError(_("there is no folder “{name}”.").format(name=said[:80]))
        at = inside(_one(found, part))
    return at


def target(name: Any, place: Any) -> Path:
    """The existing entry ``name`` of ``place``, or a question, or a refusal."""
    name = str(name or "").strip().rstrip("/")
    if not name:
        raise ValueError(_("which file or folder?"))
    if "/" in name or name.startswith("~"):         # a path: its folder is the place
        head, sep, name = name.rpartition("/")
        head = head or sep                          # "/etc" is under the root
        absolute = head.startswith(("/", "~"))
        place = f"{place}/{head}" if place and head and not absolute else head or place
    if name.startswith("."):
        raise Refused(_("that is a hidden file or folder: I do not touch it."))
    where = folder(place)
    found = _matches(where, name)
    if not found:
        said = _("there is no “{name}” in {place}.").format(name=name[:80], place=shown(where))
        other = [p for d in dict.fromkeys([*_special(), home()]) if d != where and d.is_dir() for p in _matches(d, name)]
        if other:
            raise Ask("NOTHING WAS DONE: " + said + " One is elsewhere, ask the user whether they "
                      "mean it: " + ", ".join(shown(p) for p in other[:MANY]))
        raise ValueError(said)
    return inside(_one(found, name))


def _movable(path: Path) -> Path:
    if path == home() or path in _special():
        raise Refused(_("that is one of your main folders: I leave it where it is."))
    return path


def _new_name(name: Any) -> str:
    name = str(name or "").strip()
    if not name or "/" in name or "\0" in name or len(name.encode()) > 255:
        raise ValueError(_("that is not a name a file can have."))
    if name.startswith("."):
        raise Refused(_("that is a hidden file or folder: I do not touch it."))
    return name


def _free(path: Path) -> Path:
    path = inside(path)
    if os.path.lexists(path):
        raise Refused(_("{what} already exists: nothing is overwritten.").format(what=shown(path)))
    return path


def runnable(path: Path) -> bool:
    """Whether opening this file could run something."""
    real = Path(os.path.realpath(path))
    if real.is_dir():
        return False
    if not stat.S_ISREG(real.stat().st_mode):       # a pipe, a socket: never read
        return True
    if real.stat().st_mode & 0o111 or any(
            p.suffix.lower().lstrip(".") in _RUNS for p in (path, real)):
        return True
    with real.open("rb") as f:
        return f.read(4).startswith(_MAGIC)


# -- the six actions: each plans (and refuses), then does, then looks ---------
def _gio(path: Path) -> Any:
    from gi.repository import Gio
    return Gio.File.new_for_path(str(path))


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError(_("the disk does not show it: it is not done."))


def _again(source: Path, dest: Optional[Path] = None) -> None:
    """The world may have moved since the plan (a question in between)."""
    _guard()
    if inside(source) != source or not os.path.lexists(source):
        raise ValueError(_("{what} is no longer there.").format(what=shown(source)))
    if dest is not None:
        _free(dest)


Plan = Tuple[str, Callable[[], str]]       # (what it is, for the question; the act)


def plan_create(args: Dict[str, Any]) -> Plan:
    where = folder(args.get("place"))
    dest = _free(where / _new_name(args.get("name")))

    def act() -> str:
        _guard()
        os.mkdir(_free(dest))
        _check(dest.is_dir())
        return _("Folder “{name}” created in {place}.").format(name=dest.name, place=shown(where))
    return _("create the folder “{name}” in {place}").format(name=dest.name, place=shown(where)), act


def _move(source: Path, dest: Path, said: str) -> Callable[[], str]:
    def act() -> str:
        from gi.repository import Gio
        _again(source, dest)
        # no OVERWRITE flag: an existing target is an error, never replaced
        _gio(source).move(_gio(dest), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS
                          | Gio.FileCopyFlags.NO_FALLBACK_FOR_MOVE, None, None, None)
        _check(os.path.lexists(dest) and not os.path.lexists(source))
        return said
    return act


def plan_rename(args: Dict[str, Any]) -> Plan:
    source = _movable(target(args.get("name"), args.get("place")))
    new = _new_name(args.get("new_name"))
    if not source.is_dir() and not Path(new).suffix:
        new += source.suffix            # « renomme-le en bilan » keeps the .pdf
    dest = _free(source.with_name(new))
    said = _("“{old}” renamed to “{new}” in {place}.").format(
        old=source.name, new=dest.name, place=shown(source.parent))
    return _("rename “{old}” to “{new}” in {place}").format(
        old=source.name, new=dest.name, place=shown(source.parent)), _move(source, dest, said)


def _into(args: Dict[str, Any]) -> Tuple[Path, Path]:
    source = target(args.get("name"), args.get("place"))
    if not str(args.get("to") or "").strip():
        raise ValueError(_("to which folder?"))
    where = folder(args.get("to"))
    if where == source or source in where.parents:
        raise Refused(_("a folder cannot go into itself."))
    return source, _free(where / source.name)


def plan_move(args: Dict[str, Any]) -> Plan:
    source, dest = _into(args)
    _movable(source)
    said = _("“{name}” moved from {old} to {new}.").format(
        name=source.name, old=shown(source.parent), new=shown(dest.parent))
    return _("move “{name}” to {place}").format(name=source.name, place=shown(dest.parent)), \
        _move(source, dest, said)


def _copy_one(source: str, dest: str) -> None:
    mode = os.lstat(source).st_mode
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(source), dest)       # the link, never what it leads to
        return
    if not stat.S_ISREG(mode):
        raise ValueError(_("it holds something that is not a file (a pipe, a socket)."))
    with open(source, "rb") as src, open(dest, "xb") as out:        # x: never over another
        while chunk := src.read(CHUNK):
            _guard()
            out.write(chunk)
    shutil.copystat(source, dest)


def _copy_tree(source: str, dest: str) -> None:
    _guard()
    if os.path.islink(source) or not os.path.isdir(source):
        _copy_one(source, dest)
        return
    os.mkdir(dest)
    for name in os.listdir(source):
        _copy_tree(os.path.join(source, name), os.path.join(dest, name))
    shutil.copystat(source, dest)


def plan_copy(args: Dict[str, Any]) -> Plan:
    if not str(args.get("to") or "").strip():           # « duplique-le »
        source = target(args.get("name"), args.get("place"))
        copy = _("{name} (copy)").format(name=source.stem if source.is_file() else source.name)
        dest = _free(source.with_name(copy + (source.suffix if source.is_file() else "")))
    else:
        source, dest = _into(args)

    def act() -> str:
        _again(source, dest)
        progress.step(lambda: _("I am copying."))
        try:
            _copy_tree(str(source), str(dest))
        except FileExistsError:
            raise
        except (OSError, ValueError):
            if os.path.lexists(dest):       # half a copy is ours: to the trash, never erased
                _gio(dest).trash(None)
            raise
        _check(os.path.lexists(dest) and os.path.lexists(source)
               and (source.is_dir() or os.lstat(dest).st_size == os.lstat(source).st_size))
        return _("“{name}” copied to {place}, as “{new}”.").format(
            name=source.name, place=shown(dest.parent), new=dest.name)
    return _("copy “{name}” to {place}").format(name=source.name, place=shown(dest.parent)), act


def trashed(path: Path) -> List[Path]:
    """The ``.trashinfo`` records of the desktop's trash that name ``path``."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    top = path.parent
    while not os.path.ismount(top):
        top = top.parent
    found = []
    for trash, base in ((data / "Trash", None), (top / f".Trash-{os.getuid()}", top),
                        (top / ".Trash" / str(os.getuid()), top)):
        wanted = str(path.relative_to(base)) if base else str(path)
        for info in (trash / "info").glob("*.trashinfo"):
            with contextlib.suppress(OSError):
                for line in info.read_text(errors="replace").splitlines():
                    if line.startswith("Path=") and urllib.parse.unquote(
                            line[5:], errors="surrogateescape") == wanted \
                            and os.path.lexists(trash / "files" / info.stem):
                        found.append(info)
    return found


def plan_trash(args: Dict[str, Any]) -> Plan:
    source = _movable(target(args.get("name"), args.get("place")))

    def act() -> str:
        _again(source)
        before = set(trashed(source))
        _gio(source).trash(None)        # no trash here: it fails, nothing is erased
        _check(not os.path.lexists(source) and bool(set(trashed(source)) - before))
        return _("“{name}” from {place} is in the trash: it can be restored from there.").format(
            name=source.name, place=shown(source.parent))
    return _("put “{name}” from {place} in the trash").format(
        name=source.name, place=shown(source.parent)), act


def open_command(info: Any, path: Path) -> List[str]:
    """As ``desktop.launch_command``, with the file: ``gio launch`` leaves before a D-Bus ``Open``."""
    from gi.repository import Gio, GLib
    app_id = info.get_id().removesuffix(".desktop")
    if not (info.get_boolean("DBusActivatable") and Gio.dbus_is_name(app_id)):
        return ["gio", "launch", info.get_filename(), str(path)]
    return ["gdbus", "call", "--session", "--dest", app_id,
            "--object-path", "/" + app_id.replace(".", "/").replace("-", "_"),
            "--method", "org.freedesktop.Application.Open",
            GLib.Variant("as", [_gio(path).get_uri()]).print_(False), "{}"]


def _show(path: Path) -> None:
    """
    Open ``path`` in its default application and wait for its window: « open »
    is said only when a window of it is there, and in front or named after it.
    """
    from gi.repository import Gio

    from loquivox.services import desktop       # its refusals, its niri
    kind = "inode/directory" if path.is_dir() else Gio.content_type_guess(path.name, None)[0]
    if not path.is_dir():
        with contextlib.suppress(Exception):
            kind = _gio(path).query_info("standard::content-type", 0, None).get_content_type() or kind
    info = Gio.AppInfo.get_default_for_type(kind, False)
    if not isinstance(info, Gio.DesktopAppInfo):
        raise ValueError(_("no application is set to open it."))
    why = desktop.launch_refusal(info)
    if why:
        raise Refused(desktop._not_opened(info.get_display_name(), why))
    names = desktop.window_names(info)

    def mine() -> List[Dict[str, Any]]:
        return [w for w in desktop.niri("windows") or []
                if desktop.same_application(w.get("app_id") or "", names)]

    def state(windows: List[Dict[str, Any]]) -> set:
        return {(w["id"], w.get("title"), bool(w.get("is_focused"))) for w in windows}

    before = state(mine())
    _guard()
    # made of the handler's entry and the checked path: nothing the model wrote
    desktop.niri("action", "spawn", "--", *open_command(info, path))
    request_timing.sent()
    end = time.monotonic() + OPEN_SEC
    while True:
        windows = mine()
        now = state(windows)
        if now - before and any(w.get("is_focused") or path.stem in (w.get("title") or "")
                                for w in windows):
            return
        # already in front and showing it: nothing changes, and it is there
        if any(w.get("is_focused") and path.name in (w.get("title") or "") for w in windows):
            return
        _guard()
        if time.monotonic() > end:
            raise ValueError(_("it was launched, but no window showing it appeared."))
        time.sleep(0.1)


def plan_open(args: Dict[str, Any]) -> Plan:
    source = target(args.get("name"), args.get("place")) if str(args.get("name") or "").strip() \
        else folder(args.get("place"))

    def refuse() -> None:
        if runnable(source):
            raise Refused(_("that file is a program or a script: I never run one."))
    refuse()

    def act() -> str:
        _again(source)
        refuse()
        _show(source)
        return _("“{name}” is open.").format(name=source.name if source != home() else shown(source))
    return _("open {what}").format(what=shown(source)), act


# -- the tools ----------------------------------------------------------------
def enabled() -> bool:
    cfg = config_module.CFG
    return bool(cfg.DESKTOP and cfg.DESKTOP_FILES and os.environ.get("NIRI_SOCKET"))


def _sentence(e: BaseException) -> str:
    if isinstance(e, (OSError,)):
        return str(e.strerror or e)
    return getattr(e, "message", None) or str(e)      # GLib.Error has .message


def _attempt(act: Callable[[], str]) -> str:
    from gi.repository import GLib
    try:
        return act()
    except Ask as e:
        return Notice(str(e))
    except (ValueError, OSError, GLib.Error) as e:
        return f"{FAILED}{_sentence(e)}"


def perform(tool: str, args: Dict[str, Any]) -> str:
    """One call, with consent. What is returned is what the code saw on the disk."""
    planner = TOOLS[tool][0]
    args = dict(args)
    plan: Optional[Plan] = None

    def make() -> str:
        nonlocal plan
        _guard()
        plan = planner(args)        # every refusal comes before any question
        return ""
    refused = _attempt(make)
    if refused:
        return refused
    describe, act = plan
    print(f"🗂️  Files: {tool}")     # never a name: the journal quotes no content
    return consent.guarded(
        tool, args, lambda _a: _attempt(act), tool=tool, describe=describe,
        key=f"{tool}:{describe}", group="desktop",
        policy=consent.policy_of(config_module.CFG.DESKTOP_CONFIRM))


_NAME = {"name": {"type": "string", "description": "the file or folder, as the user names it"}}
_PLACE = {"place": {"type": "string", "description":
                    "the folder it is in, as said (« Documents », « Téléchargements », « Documents/"
                    "Projets »); leave empty when the user names none: the personal folder"}}
_TO = {"to": {"type": "string", "description": "the destination folder, as said"}}

_COMMON = ("Done directly on the disk: use it rather than the file manager. Names only, never a "
           "command. Say where it was done, as the result says it.")

#: tool → (planner, description, direct description, properties, required)
TOOLS: Dict[str, Tuple[Callable[[Dict[str, Any]], Plan], str, str, Dict[str, Any], List[str]]] = {
    "files_create_folder": (
        plan_create, "Create a folder in the user's files.",
        "Create a folder (« crée le dossier vacances »). place only if the user names one.",
        {**_NAME, **_PLACE}, ["name"]),
    "files_rename": (
        plan_rename, "Rename one of the user's files or folders.",
        "Rename a file or a folder.",
        {**_NAME, "new_name": {"type": "string"}, **_PLACE}, ["name", "new_name"]),
    "files_move": (
        plan_move, "Move one of the user's files or folders into another folder.",
        "Move a file or a folder into another folder.",
        {**_NAME, **_TO, **_PLACE}, ["name", "to"]),
    "files_copy": (
        plan_copy, "Copy one of the user's files or folders; without `to`, beside itself.",
        "Copy or duplicate a file or a folder.",
        {**_NAME, **_TO, **_PLACE}, ["name"]),
    "files_open": (
        plan_open, "Open one of the user's files or folders in its usual application. Never runs a "
                   "program or a script.",
        "Open a file or a folder by its name (a document, a picture, « le dossier vacances »). Not "
        "for opening an application.",
        {**_NAME, **_PLACE}, []),
    "files_trash": (
        plan_trash, "Put one of the user's files or folders in the trash (restorable). There is no "
                    "permanent deletion: « delete » means this.",
        "Put a file or a folder in the trash, for « supprime », « efface », « jette ».",
        {**_NAME, **_PLACE}, ["name"]),
}


def _plugin(tool: str) -> Plugin:
    _planner, description, direct, properties, required = TOOLS[tool]

    def message(_args: Dict[str, Any], result: str) -> Dict[str, str]:
        content = str(result)
        if not isinstance(result, Notice) and not content.startswith(FAILED):
            content = f"Done and seen on the disk: {content}"
        return {"role": "system", "content": content}

    return Plugin(
        name=tool, description=f"{description} {_COMMON} {consent.ACTS}",
        parameters=consent.with_params(
            {"type": "object", "properties": properties, "required": required}),
        run=lambda args: perform(tool, args), message=message, enabled=enabled, chat_only=True,
        direct=f"{direct} {consent.ACTS}", brief=str,
        started="Working on the user's files; the result follows. Do not say it is done.")


for _tool in TOOLS:
    register(_plugin(_tool))


if __name__ == "__main__":
    root = home()
    (root / "Documents").mkdir(parents=True, exist_ok=True)
    assert folder("") == root and folder("documents") == root / "Documents"
    assert "vacances" in plan_create({"name": "vacances"})[1]() and (root / "vacances").is_dir()
    for bad in ("../x", "/etc", ".ssh"):
        try:
            folder(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    print("✓ files OK")
