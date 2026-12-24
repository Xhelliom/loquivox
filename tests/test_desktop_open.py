"""
``desktop_open`` offline: real .desktop files, a fake niri and driver, the real agent loop.

    PYTHONPATH=src python tests/test_desktop_open.py

The launch in a real niri is the « deux applications » order of tests/bench_desktop.py.
"""
from __future__ import annotations

import _hermetic  # noqa: F401

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import loquivox.config as config_module  # noqa: E402
from gi.repository import Gio  # noqa: E402
from loquivox.services import desktop, interrupt, plugins  # noqa: E402
from loquivox.services.ai import AIService  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="loquivox-test-desktop-open-"))
BASE = config_module.CFG
ASSISTANT = "io.music_assistant.Companion"


def cfg(**changes):
    config_module.CFG = replace(BASE, **{"DESKTOP": True, "DESKTOP_MODE": "except", **changes})


def entry(app_id: str, name: str, more: str = "", command: str = "true %U"):
    path = TMP / f"{app_id}.desktop"
    path.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec={command}\n{more}")
    return Gio.DesktopAppInfo.new_from_filename(str(path))


ENTRIES = [
    entry(ASSISTANT, "Music Assistant"),
    entry("org.gnome.Music", "Musique"),
    entry("org.blender.Blender", "Blender", command="env blender %f"),
    entry("org.gnome.TextEditor", "Éditeur de texte"),
    entry("org.example.Images", "Éditeur d'images"),
    entry("Alacritty", "Alacritty"),
    entry("org.keepassxc.KeePassXC", "KeePassXC"),
    entry("code", "Visual Studio Code"),
    entry("org.example.Htop", "Htop", "Terminal=true\n"),
    entry("org.example.Shell", "Moniteur", command="env alacritty -e htop"),
    entry("org.example.Tagged", "Console système", "Categories=System;TerminalEmulator;\n"),
    entry("loquivox", "Loquivox"),
    entry("org.example.Bus_App", "Agenda", "DBusActivatable=true\n"),
]
desktop.installed_entries = lambda: ENTRIES

# -- a fake niri: a launch maps a window, as ``appears`` says --------------------------
windows, spawned, appears = [], [], {}


def fake_niri(*args):
    if args[0] == "windows":
        return [dict(w) for w in windows]
    if args[0] == "focused-window":
        return next((dict(w) for w in windows if w["is_focused"]), None)
    if args[:2] == ("action", "focus-window"):
        for w in windows:
            w["is_focused"] = str(w["id"]) == args[-1]
        return None
    if args[:2] == ("action", "spawn"):
        spawned.append(list(args[3:]))
        app = appears.get(Path(args[-1]).name) or next((v for k, v in appears.items() if k in args), None)
        if app:
            for w in windows:
                w["is_focused"] = False
            windows.append({"id": 100 + len(spawned), "pid": 100 + len(spawned), "app_id": app, "title": app,
                            "is_focused": True, "workspace_id": 1, "layout": {"window_size": [900, 600]}})
        return None
    return [] if args[0] in ("layers", "workspaces") else {}


FAKE = TMP / "cua-driver"
TYPED = TMP / "typed"
FAKE.write_text(f'''#!{sys.executable}
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if m["method"] == "tools/call" and m["params"]["name"] == "type_text":
        with open({str(TYPED)!r}, "a") as f:
            f.write(json.dumps(m["params"]["arguments"]) + "\\n")
    text = "snapshot_id=s1\\n- [1] button \\"Lecture\\" [actions=[click]]"
    print(json.dumps({{"jsonrpc": "2.0", "id": m["id"],
                      "result": {{"content": [{{"type": "text", "text": text}}]}}}}), flush=True)
''')
FAKE.chmod(0o755)
os.environ["LOQUIVOX_CUA_DRIVER"], os.environ["NIRI_SOCKET"] = str(FAKE), "/nowhere"
desktop.BINARY_SHA256 = hashlib.sha256(FAKE.read_bytes()).hexdigest()
desktop.niri = fake_niri
desktop.probe = lambda pid: [["button", "Lecture", 90, 0, 34, 34]]
desktop.input_devices = lambda: [b.Hands()]
desktop.make_ear = lambda: None
desktop.OPEN_SEC, desktop.SETTLE = 0.5, 0.01
cfg()


def fresh():
    desktop.PILOT.end()
    interrupt.spoke()
    with contextlib.redirect_stdout(io.StringIO()):
        interrupt.user_turn("encore")
    windows.clear(), spawned.clear(), appears.clear()


def tool(which, **args):
    with contextlib.redirect_stdout(io.StringIO()):
        return desktop.perform(which, args)


# -- an approximate name, then a gesture in that window, in the same request -------------
def request(say, *calls, reply="C'est fait."):
    """The real agent loop, a model that makes ``calls`` then says ``reply``."""
    script, results = list(calls), []

    def complete(messages, *a, **k):
        if messages[0]["content"].startswith(desktop._JUDGE[:40]):
            return "OK"
        results.extend(m["content"] for m in messages[len(results) and len(messages):] if m.get("role") == "tool")
        seen = [m["content"] for m in messages if m.get("role") == "tool"]
        results[:] = seen
        if script:
            name, args = script.pop(0)
            k["tool_calls_out"].append({"id": f"c{len(script)}", "name": name, "arguments": json.dumps(args)})
            return ""
        return reply
    real, AIService.complete = AIService.complete, staticmethod(complete)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            b.offer()
            STATE.talk_session = session = TalkSession(write=False)
            said = session.reply(say).text
            session.desks.close()
    finally:
        AIService.complete = staticmethod(real)
        STATE.talk_session = None
    return said, results


fresh()
appears[f"{ASSISTANT}.desktop"] = ASSISTANT
_said, got = request("Ouvre musique assistant et écris jazz",
                     ("desktop_open", {"name": "musique assistant"}),
                     ("desktop_type", {"app": ASSISTANT, "text": "jazz"}))
assert spawned == [["gio", "launch", str(TMP / f"{ASSISTANT}.desktop")]], spawned
assert ASSISTANT in got[0] and "Lecture" in got[0], got
assert json.loads(TYPED.read_text())["text"] == "jazz", got
print("✓ opened by an approximate name, read, then typed into, in one request")

# -- refused before anything is launched -----------------------------------------------
for name, why in (("alacritty", "terminal"), ("keepassxc", "password manager"), ("htop", "terminal"),
                  ("moniteur", "terminal"), ("console système", "terminal"), ("loquivox", "Loquivox itself"),
                  ("visual studio code", "holds a terminal")):
    fresh()
    got = tool("desktop_open", name=name)
    assert got.startswith(plugins.FAILED) and why in got and not spawned, (name, got)
for changes, why in (({"DESKTOP_EXCLUDED": ("org.blender.Blender",)}, "excluded"),
                     ({"DESKTOP_MODE": "only", "DESKTOP_APPS": (ASSISTANT,)}, "you allowed")):
    fresh()
    cfg(**changes)
    got = tool("desktop_open", name="blender")
    assert got.startswith(plugins.FAILED) and why in got and not spawned, got
cfg()
fresh()
said, _got = request("Ouvre le terminal", ("desktop_open", {"name": "alacritty"}), reply="Voilà.")
assert "Alacritty" in said and "Voilà" not in said and not spawned, said
print("✓ terminal, password manager, excluded, not ticked, Terminal=true: refused before any launch")

# -- already open; a window that never comes; several that fit -------------------------
fresh()
windows.append({"id": 1, "pid": 11, "app_id": "org.blender.Blender", "title": "scene", "is_focused": False,
                "workspace_id": 1, "layout": {}})
got = tool("desktop_open", name="Blender")
assert "already open" in got and "Lecture" in got and not spawned and windows[0]["is_focused"], got
appears["org.blender.Blender.desktop"] = "org.blender.Blender"
got = tool("desktop_open", name="Blender", another=True)
assert len(spawned) == 1 and len(windows) == 2 and "is open" in got, got
print("✓ already open: brought to the front; a second one only when asked")
fresh()
got = tool("desktop_open", name="Blender")
assert got.startswith(plugins.FAILED) and "no window of it appeared" in got and len(spawned) == 1, got
fresh()
said, _got = request("Ouvre Blender", ("desktop_open", {"name": "Blender"}), reply="Blender est ouvert.")
assert "no window" in said and "est ouvert" not in said, said
print("✓ a window that does not come is said, never claimed")
fresh()
said, got = request("Ouvre l'éditeur", ("desktop_open", {"name": "éditeur"}), reply="Lequel des deux ?")
assert said == "Lequel des deux ?" and not spawned and "Éditeur d'images" in got[0], (said, got)
assert "no application called" in tool("desktop_open", name="Photoshop") and not spawned
print("✓ several fit: a question; none: said")

# -- nothing of the model's reaches the launch -----------------------------------------
BLENDER = ["gio", "launch", str(TMP / "org.blender.Blender.desktop")]
for name in ("blender --python /tmp/x.py", "blender; rm -rf ~", "/usr/bin/blender", "https://example.org",
             "$(id)", str(TMP / "org.blender.Blender.desktop")):
    fresh()
    tool("desktop_open", name=name)
    assert spawned in ([], [BLENDER]), (name, spawned)
fresh()
appears["org.blender.Blender.desktop"] = "org.blender.Blender"
assert tool("desktop_open", name="blender", args=["--python", "x"]).startswith(plugins.FAILED) and not spawned
_said, _got = request("Ouvre Blender", ("desktop_open", {
    "name": "blender", "args": ["--python", "x"], "command": "rm -rf ~", "url": "https://example.org"}))
assert spawned == [BLENDER], spawned
print("✓ no argument nor command of the model reaches the launch: the .desktop file alone")

# -- an application D-Bus starts is activated by gdbus, which waits for the message to leave ----
fresh()
appears["org.example.Bus_App"] = "org.example.Bus_App"
tool("desktop_open", name="Agenda")
assert spawned == [["gdbus", "call", "--session", "--dest", "org.example.Bus_App", "--object-path",
                    "/org/example/Bus_App", "--method", "org.freedesktop.Application.Activate", "{}"]], spawned

# -- halted, or asked first --------------------------------------------------------------
fresh()
with contextlib.redirect_stdout(io.StringIO()):
    desktop.PILOT.stop("key")
assert "STOPPED" in tool("desktop_open", name="blender") and not spawned
fresh()
cfg(DESKTOP_CONFIRM="always")
said, _got = request("Ouvre Blender", ("desktop_open", {"name": "blender"}))
assert "Blender" in said and "?" in said and not spawned, said
cfg()
desktop.PILOT.end()
print("✓ a halt prevents the launch; confirm = always asks first")
