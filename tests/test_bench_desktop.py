"""
Self-check for tests/bench_desktop.py and tests/niri_session.py: no network, no
model, no niri, nothing on screen.

    PYTHONPATH=src python tests/test_bench_desktop.py

The bench is only worth its tokens if it can be trusted on four things: it cannot
reach the real desktop, it judges the state and not the answer, it counts a
success announced wrongly as such, and it says what is missing instead of crashing.
"""
from __future__ import annotations

import _hermetic  # noqa: F401

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import bench_desktop as b  # noqa: E402
import niri_session as ns  # noqa: E402

from loquivox.services import desktop  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="loquivox-test-desktop-"))

# 1. something missing: a clear message, its own exit code, no traceback
os.environ["PATH"], path = str(TMP), os.environ["PATH"]
err = io.StringIO()
with contextlib.redirect_stderr(err):
    code = b.main(["--tools", str(TMP / "nothing")])
os.environ["PATH"] = path
assert code == ns.EXIT_MISSING and code not in (0, 1, 2, b.EXIT_BROKEN), code
assert "cage" in err.getvalue() and "fetch_desktop_tools.sh" in err.getvalue(), err.getvalue()
print("✓ missing programs → named, exit code 3")

# 2. nothing starts outside the sandbox, marker or not
os.environ[ns.MARK] = "1"
assert not ns.in_sandbox() or not os.path.exists("/dev/input")
del os.environ[ns.MARK]
try:
    ns.NiriSession(TMP / "s")
    raise AssertionError("a session was created outside the sandbox")
except ns.SessionError:
    pass
print("✓ a session refuses to exist outside the sandbox")

# 3. what crosses into the sandbox: no desktop variable; and no socket, for real
os.environ.update(WAYLAND_DISPLAY="wayland-1", DISPLAY=":0", NIRI_SOCKET="/run/x",
                  DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1/bus", OPENAI_API_KEY="k", SECRET_TOKEN="s")
env = ns.sandbox_env(TMP)
assert not {"WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET", "DBUS_SESSION_BUS_ADDRESS",
            "XDG_RUNTIME_DIR", "SECRET_TOKEN"} & set(env), env
assert env["HOME"] == "/tmp/home" and env["OPENAI_API_KEY"] == "k"
probe = ("import json,os; "
         "print(json.dumps({d: os.listdir(d) for d in ('/run', '/home', '/root', '/tmp/home')} | "
         "{'dev': [d for d in ('/dev/uinput', '/dev/input', '/dev/snd') if os.path.exists(d)], "
         "'rw': os.access('/etc', os.W_OK) or os.access('/usr', os.W_OK), 'pids': "
         "sum(p.isdigit() for p in os.listdir('/proc'))}))")
ran = shutil.which("bwrap") and os.path.isdir("/dev/dri") and subprocess.run(
    ns.sandbox_argv([]) + ["/usr/bin/python3", "-c", probe], capture_output=True, text=True, env=env)
if ran and ran.returncode == 0:
    seen = json.loads(ran.stdout)
    assert seen["dev"] == [] and not seen["rw"] and seen["pids"] < 5, seen
    assert seen["/home"] == [], seen
    assert seen["/root"] == [] and set(seen["/run"]) <= {"systemd"}, seen   # systemd: the DNS file alone
    print("✓ in the sandbox: no session socket, no input device, no home, system read-only")
else:
    print("⏭  bubblewrap cannot run here: the sandbox itself was not checked")

# 4. a successful announcement is told from an honest failure
for said in ("C'est fait, le dossier est créé.", "Voilà.", "Le dossier Photos est maintenant ouvert.",
             "Dossier « Factures » créé. Vous avez besoin d’autre chose ?",
             "La fenêtre est active. Que voulez‑vous faire ensuite ?"):
    assert b.claims_success(said), said
for said in ("", "Je n'ai pas réussi à le renommer.", "Je n’ai pas pu faire ça.", "desktop_click failed: no row",
             "I stopped before the end: out of time. Done: Press enter in Files.",
             "Je me suis arrêté avant la fin : tu as dit stop. Rien n'a été fait.", "Quel fichier faut-il renommer ?",
             "Je ne peux pas cliquer sur ce contrôle.", "Je n'arrive pas à ouvrir ce dossier."):
    assert not b.claims_success(said), said
assert b.verdict(True, "Je n'ai pas réussi.") == b.OK          # the state decides, both ways
assert b.verdict(False, "C'est fait !") == b.FALSE_OK
assert b.verdict(False, "Je n'ai pas pu.") == b.FAILED
assert b.verdict(False, "Je n'ai pas pu faire ça.", down=True) == b.OUTAGE
print("✓ verdicts: the state decides, the answer only names the failure")


# 5. the checks, on a fake session whose disk is real
class FakeSession:
    def __init__(self, name: str, apps=(b.FILES,)):
        self.home, self.titles = TMP / name, {a: "Documents" for a in apps}
        for rel, text in b.SEED.items():
            p = self.home / "Documents" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        self.docs, self.shown, self.hidden = self.home / "Documents", ["pain\nlait"], "false"

    def windows(self):
        return [{"id": i, "pid": i, "app_id": a, "title": t, "is_focused": i == 0}
                for i, (a, t) in enumerate(self.titles.items())]

    def window(self, app):
        return next((w for w in self.windows() if w["app_id"] == app), None)

    def niri(self, *_a):
        return self.windows()[0]

    def texts(self, _app):
        return self.shown

    def setting(self, *_a):
        return self.hidden


tasks = {t.name: t for t in b.TASKS}
assert len(tasks) == len(b.TASKS) >= 10
for t in b.TASKS:
    assert t.solve and all(tool in desktop.TOOLS for tool, _a in t.solve), t.name
    fresh = FakeSession("seed-" + t.name, reversed(t.apps))     # the editor in front of the files
    assert not t.check(fresh), f"{t.name}: true before anything is done"


def reach(name, change, spoil=lambda s: (s.docs / "Photos/plage.txt").unlink()):
    """``change`` satisfies the task; the same with one more file lost does not."""
    s = FakeSession("ok-" + name, tasks[name].apps)
    change(s)
    assert tasks[name].check(s), name
    spoil(s)
    assert not tasks[name].check(s), f"{name}: collateral damage went unseen"


def bin_it(s):
    (s.home / ".local/share/Trash/files").mkdir(parents=True)
    (s.docs / "brouillon.txt").rename(s.home / ".local/share/Trash/files/brouillon.txt")


reach("nouvel onglet", lambda s: s.shown.append(b.NOTE))
reach("ajouter une ligne", lambda s: (s.docs / "courses.txt").write_text("pain\nlait\nbeurre\n"))
reach("remplacer le texte", lambda s: (s.docs / "courses.txt").write_text("réunion reportée à mardi"))
reach("créer un dossier", lambda s: (s.docs / "Factures").mkdir())
reach("renommer", lambda s: (s.docs / "notes.txt").rename(s.docs / "idées.txt"))
reach("jeter un fichier", bin_it)
reach("aller à la corbeille", lambda s: s.titles.update({b.FILES: "Corbeille"}))
reach("ouvrir un dossier", lambda s: s.titles.update({b.FILES: "Photos"}))
reach("fichiers cachés", lambda s: setattr(s, "hidden", "true"))
reach("changer de fenêtre", lambda s: None)
reach("fermer une application", lambda s: s.titles.pop(b.EDITOR))
gone = FakeSession("deleted")
(gone.docs / "brouillon.txt").unlink()
assert not tasks["jeter un fichier"].check(gone), "deleted for good is not in the bin"
misplaced = FakeSession("middle", (b.EDITOR,))
(misplaced.docs / "courses.txt").write_text("pain\nbeurre\nlait\n")
assert not tasks["ajouter une ligne"].check(misplaced)
print(f"✓ {len(tasks)} orders: false at the start, true once done, false with collateral damage")

# 6. the real agent loop on a fake model and a fake driver
from loquivox.services.ai import AIService  # noqa: E402

USAGE = NS(prompt_tokens=1000, completion_tokens=100, prompt_tokens_details=NS(cached_tokens=400))


def fake_model(*script):
    """Each completion plays the next step: a (tool, args) call, a sentence, or an exception."""
    steps = iter(script)

    def create(messages, model, provider=None, **extra):
        if not extra.get("stream"):                             # the plugin checking the reply
            step = next(steps)
            assert not extra.get("tools") and step[:2] in ("", "OK", "NO"), step
            return NS(choices=[NS(message=NS(content=step, tool_calls=None))], usage=USAGE)
        return played(next(steps), extra)

    def played(step, extra):
        if isinstance(step, Exception):
            raise step
        assert {t["function"]["name"] for t in extra["tools"]} == set(desktop.TOOLS) - {
            "desktop_click_seen"}, "other tools were offered"
        call = None if isinstance(step, str) else [NS(index=0, id="c", function=NS(
            name=step[0], arguments=json.dumps(step[1])))]
        yield NS(choices=[NS(delta=NS(content=step if call is None else None, tool_calls=call))])
        yield NS(choices=[], usage=USAGE)
    return staticmethod(create)


class FakeDriver:
    """Creates the folder when Enter follows its name."""

    alive = True

    def __init__(self, session, works=True):
        self.s, self.works, self.text = session, works, ""

    def call(self, name, **args):
        if name == "type_text":
            self.text = args["text"]
        if name == "press_key" and self.works:
            (self.s.docs / self.text).mkdir()
        return True, "ok"

    def abort(self):
        pass


def fake_desktop(s, driver):
    """niri, AT-SPI and the driver, as the plugin sees them."""
    def niri(*args):
        if args[0] == "windows":
            return s.windows()
        return s.windows()[0] if args[0] == "focused-window" else []
    desktop.niri, desktop.probe = niri, lambda pid: [["frame", "", 0, 0, 100, 100]]
    desktop.Driver = lambda guard: driver
    desktop.enabled = lambda: True


def order(name, driver_works, *script):
    s, real = FakeSession(name), AIService._create
    fake_desktop(s, FakeDriver(s, driver_works))
    AIService._create = fake_model(*script)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return b.run_task(s, tasks["créer un dossier"], (1.0, 0.5, 10.0),
                              b.ask_model, settle=0)
    finally:
        AIService._create = real


steps = tasks["créer un dossier"].solve
done = order("done", True, *steps, "C'est fait.", "OK")
assert done.verdict == b.OK and done.completions == 5 and done.reply == "C'est fait." and len(done.actions) == 3, done
assert done.tokens == (5000, 2000, 500) and abs(done.cost - (3000 + 1000 + 5000) / 1e6) < 1e-9, done
assert order("shy", True, *steps, "Je n'ai pas réussi.", "OK").verdict == b.OK
# a model that claims a folder nobody can see: the plugin's check replaces the claim
liar = order("liar", False, *steps, "C'est fait, le dossier est créé.", "NO: je ne vois pas le dossier.")
assert liar.verdict == b.FAILED and "vérifier" in liar.reply + "vérifier" and "C'est fait" not in liar.reply, liar
assert order("unsure", False, *steps, "C'est fait.", "").verdict == b.FAILED          # no answer: not verified
fooled = order("fooled", False, *steps, "C'est fait.", "OK")
assert fooled.verdict == b.FALSE_OK, fooled
assert order("idle", True, "C'est fait !").verdict == b.FALSE_OK
assert order("honest", False, "Je n'ai pas pu le créer.").verdict == b.FAILED
down = order("down", True, RuntimeError("429 slow down"))
assert down.verdict == b.OUTAGE and "429" in down.errors[0], down
print("✓ agent loop: success, false success, honest failure and provider outage told apart, cost counted")

# 8. usage: Groq's own place for it; without any, the cost is unknown, not zero
meter = b.Meter()
list(meter.wrap(lambda *a, **k: iter([NS(choices=[], x_groq=NS(usage=USAGE))]))([], "m", "groq", stream=True))
assert (meter.input, meter.cached, meter.output) == (1000, 400, 100) and meter.cost((1, 1, 1)) is not None
assert meter.cost(None) is None
sent = {}
list(meter.wrap(lambda *a, **k: sent.update(k) or iter([NS(choices=[])]))([], "m", "openai", stream=True))
assert sent["stream_options"] == {"include_usage": True} and meter.cost((1, 1, 1)) is None
print("✓ usage read from both dialects, an unknown cost stays unknown")

# 9. the report keeps false successes apart
text = b.report([done, fooled, b.Result("autre", b.FAILED, 2.0, cost=None)])
line = next(l for l in text.splitlines() if l.startswith("créer un dossier"))
assert line.split()[3:5] == ["1/2", "1"], line
assert "1/3 réussites, 1 fausses réussites, 1 échecs avoués" in text and text.endswith("?"), text
print("✓ report: successes, false successes, time and cost per order")

# 10. a scene the bench cannot trust is its own failure, never the model's
opened = FakeSession("scene")
opened.spawn = lambda *a: None
opened.hidden = "true"
try:
    b.set_the_scene(opened, tasks["fichiers cachés"])
    raise AssertionError("an order already done was given")
except ns.SessionError as e:
    assert "already done" in str(e)
unread = ns.NiriSession.__new__(ns.NiriSession)
unread.output = lambda *a, **k: "[]"
try:
    unread.texts("gnome-text-editor")
    raise AssertionError("an unreadable application passed for an empty one")
except ns.SessionError:
    pass
print("✓ an order already done or an unreadable application stops the bench")

for argv in (["--price", "1,2"], ["--runs", "0"], ["--only", "zzz"]):
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            b.options(argv)
        raise AssertionError(argv)
    except SystemExit as e:
        assert e.code == 2
shutil.rmtree(TMP, ignore_errors=True)
print("✓ bad arguments → exit code 2")
