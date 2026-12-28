"""
A private niri, shut away from the user's desktop, for tests/bench_desktop.py.

Two layers, on purpose:

* ``enter_sandbox`` re-runs the calling script under bubblewrap. ``/run``, ``/home``,
  ``/tmp`` and ``/dev`` are replaced by empty ones and the rest is read-only, so the
  real Wayland, D-Bus and PipeWire sockets, ``/dev/uinput`` and the user's files are
  not *avoided*: they do not exist in there. The process namespace dies with the bench.
* ``NiriSession`` then starts, inside it, a headless ``cage`` holding a niri with a
  French keyboard, its own D-Bus and AT-SPI buses and a blank HOME. It refuses to
  start anywhere else.

Everything read back (``windows``, ``texts``, ``setting``, the files under ``home``)
comes from niri, AT-SPI, GSettings and the disk, never from the driver being tested.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

#: exit code when a program is missing (1 = a task failed, 2 = bad arguments)
EXIT_MISSING = 3
MARK = "LOQUIVOX_BENCH_SANDBOX"
ATSPI_LAUNCHER = "/usr/lib/at-spi-bus-launcher"
DEFAULT_TOOLS = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "loquivox" / "desktop-bench"
#: program → where it comes from; "fetch" = tests/fetch_desktop_tools.sh
PROGRAMS = {
    "bwrap": "bubblewrap", "niri": "niri", "cage": "fetch", "wlr-randr": "fetch",
    "cua-driver": "fetch", "dbus-daemon": "dbus", "gdbus": "glib2", "gsettings": "glib2",
    "grim": "grim", "gio": "glib2", "gnome-text-editor": "gnome-text-editor", "nautilus": "nautilus",
    ATSPI_LAUNCHER: "at-spi2-core",
}
#: all that crosses from the caller's environment into the sandbox
KEEP_ENV = ("LANG", "TERM", "GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")

NIRI_CONFIG = """\
hotkey-overlay {{
  skip-at-startup
}}
prefer-no-csd
xwayland-satellite {{
  off
}}
animations {{
  off
}}
input {{
  keyboard {{
    xkb {{
      layout "fr"
    }}
  }}
}}
screenshot-path "{run}/shot-%s.png"
"""


class Missing(RuntimeError):
    """What the bench needs and this machine does not have."""


class SessionError(RuntimeError):
    """The private session did not start: the bench's fault, never the model's."""


def _path(tools: Path) -> str:
    return f"{tools}/usr/bin:/usr/local/bin:/usr/bin:/bin"


def missing(tools: Path) -> List[str]:
    """One line per absent program (or library, or GPU), empty when all is there."""
    out = [f"{name}  ({'tests/fetch_desktop_tools.sh' if origin == 'fetch' else 'package ' + origin})"
           for name, origin in PROGRAMS.items() if not shutil.which(name, path=_path(tools))]
    cage = shutil.which("cage", path=_path(tools))
    if cage:
        libs = subprocess.run(["ldd", cage], capture_output=True, text=True,
                              env={"LD_LIBRARY_PATH": f"{tools}/usr/lib", "PATH": "/usr/bin"}).stdout
        out += [f"{line.split()[0]}  (library of cage, tests/fetch_desktop_tools.sh)"
                for line in libs.splitlines() if "not found" in line]
    if not render_node():
        out.append("/dev/dri/renderD*  (a GPU render node: niri does not start without one)")
    return out


def _is_nvidia(node: str) -> bool:
    try:
        return Path(f"/sys/class/drm/{Path(node).name}/device/vendor").read_text().strip() == "0x10de"
    except OSError:
        return False


def render_node() -> Optional[str]:
    """``LOQUIVOX_BENCH_GPU``, or the first render node, a Mesa one before an NVIDIA one."""
    nodes = sorted((str(p) for p in Path("/dev/dri").glob("renderD*")), key=lambda n: (_is_nvidia(n), n))
    return os.environ.get("LOQUIVOX_BENCH_GPU") or (nodes[0] if nodes else None)


def require(tools: Path) -> None:
    lacks = missing(tools)
    if lacks:
        raise Missing("the desktop bench cannot run, missing:\n  - " + "\n  - ".join(lacks)
                      + f"\ntests/fetch_desktop_tools.sh puts its share in {tools} without installing anything")


def in_sandbox() -> bool:
    """The marker AND the facts: no user runtime directory, no input devices."""
    return (os.environ.get(MARK) == "1" and not os.path.exists("/run/user")
            and not os.path.exists("/dev/uinput") and not os.path.exists("/dev/input"))


def sandbox_argv(read_only: Sequence[Path], writable: Sequence[Path] = ()) -> List[str]:
    """The bubblewrap command line, without the command it runs."""
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--dev-bind", "/dev/dri", "/dev/dri",
            "--proc", "/proc", "--tmpfs", "/run", "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/tmp",
            "--tmpfs", "/var/tmp",
            "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--die-with-parent"]
    resolv = Path("/etc/resolv.conf").resolve()
    if resolv.is_relative_to("/run") and resolv.exists():   # systemd-resolved: the model needs DNS
        argv += ["--ro-bind", str(resolv), str(resolv)]
    if _is_nvidia(render_node() or ""):     # its driver talks to nodes of its own
        for p in sorted(Path("/dev").glob("nvidia*")):
            argv += ["--dev-bind", str(p), str(p)]
    for p in read_only:
        argv += ["--ro-bind", str(p), str(p)]
    for p in writable:
        argv += ["--bind", str(p), str(p)]
    return argv + ["--dir", "/tmp/home"]


def sandbox_env(tools: Path) -> Dict[str, str]:
    env = {k: os.environ[k] for k in KEEP_ENV if os.environ.get(k)}
    env.update({MARK: "1", "HOME": "/tmp/home", "PATH": _path(tools), "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1", "LOQUIVOX_LOG_FILE": "", "LOQUIVOX_BENCH_GPU": render_node() or ""})
    return env


def enter_sandbox(command: Sequence[str], tools: Path, read_only: Sequence[Path],
                  writable: Sequence[Path] = ()) -> None:
    """Replace this process with ``command`` running in the sandbox. Does not return."""
    require(tools)
    argv = sandbox_argv([*read_only, tools], writable) + ["--chdir", "/tmp", "--", *command]
    os.execve(shutil.which("bwrap"), argv, sandbox_env(tools))


def wait_for(test: Callable[[], Any], seconds: float, step: float = 0.1) -> Any:
    """``test()`` as soon as it is true, or its last value once the time is up."""
    end = time.monotonic() + seconds
    while True:
        found = test()
        if found or time.monotonic() > end:
            return found
        time.sleep(step)


#: every showing text of the session's applications, as [application, role, name, text]
_PROBE = """
import json, gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
Atspi.init(); Atspi.set_timeout(1500, 3000)
out = []
def walk(app, node, depth):
    if node is None or depth > 40: return
    try:
        if node.get_state_set().contains(Atspi.StateType.SHOWING):
            text = ""
            if node.is_text():
                text = Atspi.Text.get_text(node, 0, Atspi.Text.get_character_count(node))
            out.append([app, node.get_role_name(), node.get_name() or "", text])
        for i in range(min(node.get_child_count(), 300)):
            walk(app, node.get_child_at_index(i), depth + 1)
    except Exception: pass
desktop = Atspi.get_desktop(0)
for i in range(desktop.get_child_count()):
    app = desktop.get_child_at_index(i)
    if app: walk(app.get_name(), app, 0)
print(json.dumps(out))
"""


class NiriSession:
    """One private session. ``with NiriSession() as s:`` starts it and ends all of it."""

    def __init__(self, run: Path, size: str = "1920x1080") -> None:
        if not in_sandbox():
            raise SessionError("refusing to start outside the sandbox (use enter_sandbox)")
        self.run, self.size, self.home = run, size, run / "home"
        self.env: Dict[str, str] = {}
        self._procs: List[subprocess.Popen] = []

    # -- life ------------------------------------------------------------------
    def __enter__(self) -> "NiriSession":
        try:
            self._start()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def spawn(self, *argv: str, env: Optional[Dict[str, str]] = None, **kw: Any) -> subprocess.Popen:
        """A program of the session: its environment, its log, ended with it."""
        kw.setdefault("stdout", open(self.run / f"{Path(argv[0]).name}.log", "a"))
        kw.setdefault("stderr", open(self.run / f"{Path(argv[0]).name}.log", "a"))
        proc = subprocess.Popen(argv, env=env or self.env, cwd=self.home, start_new_session=True, **kw)
        self._procs.append(proc)
        return proc

    def _start(self) -> None:
        outer = self.run / "outer"
        for d in (self.run, outer, self.home):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.run / "niri.kdl").write_text(NIRI_CONFIG.format(run=self.run))
        # no key, no variable of the caller: a program of the session gets this and nothing else
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "LANG": "fr_FR.UTF-8",
                    "XDG_RUNTIME_DIR": str(self.run), "XDG_SESSION_TYPE": "wayland",
                    "XDG_CURRENT_DESKTOP": "niri", "GDK_BACKEND": "wayland", "GVFS_DISABLE_FUSE": "1",
                    "CUA_DRIVER_RS_ENABLE_WAYLAND": "1", "CUA_DRIVER_RS_TELEMETRY_ENABLED": "false",
                    "CUA_TELEMETRY_ENABLED": "false"}
        # The accessibility bus is started by D-Bus itself, at the first call below. Never
        # start the launcher by hand as well: two of them fight over one socket, and half the
        # sessions end up with applications that cannot be read.
        bus = self.spawn("dbus-daemon", "--session", "--nofork", "--print-address=1",
                         env={**self.env, "ATSPI_DBUS_IMPLEMENTATION": "dbus-daemon"},
                         stdout=subprocess.PIPE, text=True)
        self.env["DBUS_SESSION_BUS_ADDRESS"] = bus.stdout.readline().strip()

        def a11y(method: str, *args: str) -> str:
            return self.output("gdbus", "call", "--session", "--dest", "org.a11y.Bus",
                               "--object-path", "/org/a11y/bus", "--method", method, *args)
        address = wait_for(lambda: a11y("org.a11y.Bus.GetAddress"), 15)
        if not address:
            raise SessionError(self._why("AT-SPI bus", "dbus-daemon"))
        self.env["AT_SPI_BUS_ADDRESS"] = address.strip()[2:-3]
        a11y("org.freedesktop.DBus.Properties.Set", "org.a11y.Status", "IsEnabled", "<true>")

        libs = os.environ["PATH"].split(":")[0].removesuffix("/bin") + "/lib"
        self.outer_env = {**self.env, "XDG_RUNTIME_DIR": str(outer), "WAYLAND_DISPLAY": "wayland-0"}
        self.spawn("cage", "-d", "--", "sleep", "infinity", env={
            **{k: v for k, v in self.outer_env.items() if k != "WAYLAND_DISPLAY"}, "LD_LIBRARY_PATH": libs,
            "WLR_BACKENDS": "headless", "WLR_HEADLESS_OUTPUTS": "1", "WLR_LIBINPUT_NO_DEVICES": "1",
            "WLR_RENDERER": "gles2", "WLR_RENDER_DRM_DEVICE": render_node() or ""})
        if not wait_for(lambda: (outer / "wayland-0").exists(), 20):
            raise SessionError(self._why("headless compositor", "cage"))
        subprocess.run(["wlr-randr", "--output", "HEADLESS-1", "--custom-mode", self.size],
                       env=self.outer_env, check=True, capture_output=True)
        self.spawn("niri", "--config", str(self.run / "niri.kdl"),
                   env={**self.env, "WAYLAND_DISPLAY": str(outer / "wayland-0")})
        sock = wait_for(lambda: next(self.run.glob("niri.wayland-*.sock"), None), 30)
        if not sock:
            raise SessionError(self._why("niri", "niri"))
        self.env.update(NIRI_SOCKET=str(sock), WAYLAND_DISPLAY=sock.name.split(".")[1])
        # as a real session does: an application D-Bus starts finds the compositor
        self.output("gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                    "--object-path", "/org/freedesktop/DBus",
                    "--method", "org.freedesktop.DBus.UpdateActivationEnvironment",
                    "{" + ", ".join(f"'{k}': '{self.env[k]}'" for k in (
                        "WAYLAND_DISPLAY", "NIRI_SOCKET", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP",
                        "GDK_BACKEND", "AT_SPI_BUS_ADDRESS")) + "}")

    def _why(self, what: str, log: str) -> str:
        path = self.run / f"{log}.log"
        return f"{what} did not start: {path.read_text()[-600:] if path.exists() else 'no log'}"

    def close(self) -> None:
        """End every program of the session, last started first."""
        for sig, patience in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0)):
            for proc in reversed(self._procs):
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        pass
            if wait_for(lambda: all(p.poll() is not None for p in self._procs), patience):
                break
        self._procs.clear()

    # -- reading the state back --------------------------------------------------
    def output(self, *argv: str, timeout: float = 20) -> str:
        """What a program prints in the session, "" if it fails."""
        try:
            done = subprocess.run(argv, env=self.env, cwd=self.home, capture_output=True,
                                  text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return ""
        return done.stdout if done.returncode == 0 else ""

    def niri(self, *args: str) -> Any:
        out = self.output("niri", "msg", "-j", *args)
        return json.loads(out) if out.strip() else None

    def windows(self) -> List[Dict[str, Any]]:
        return self.niri("windows") or []

    def window(self, app_id: str) -> Optional[Dict[str, Any]]:
        return next((w for w in self.windows() if w["app_id"] == app_id), None)

    def texts(self, app: str) -> List[str]:
        """
        Every text shown by the application whose AT-SPI name contains ``app``.

        An open application that shows nothing at all is one we cannot read:
        that is said, never taken for "the text is not there".
        """
        out = self.output(sys.executable, "-c", _PROBE, timeout=40)
        nodes = [n for n in json.loads(out or "[]") if app in n[0]]
        if not nodes:
            raise SessionError(f"{app} cannot be read through AT-SPI, only: {sorted({n[0] for n in json.loads(out or "[]")})}")
        return [text for _name, _role, _label, text in nodes if text]

    def setting(self, schema: str, key: str) -> str:
        return self.output("gsettings", "get", schema, key).strip()

    def screenshot(self, path: Path) -> None:
        """What a person in front of the private screen would see."""
        subprocess.run(["grim", str(path)], env=self.outer_env, capture_output=True, timeout=30)
