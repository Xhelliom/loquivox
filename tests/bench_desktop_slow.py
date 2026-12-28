"""
The time of a gesture on a desktop like a real one: a 3840×2160 private niri
with its wallpaper, bar and dock, a file manager on a FULL folder, two more
windows of the same size and a browser open; then an application busy drawing
(``bench_desktop_busy``), as any one is on a loaded desktop. No model and no token.

    python tests/bench_desktop_slow.py --tools DIR --out DIR
    python tests/bench_desktop_slow.py --out DIR --src OTHER/src   # another version, to compare

Three gestures of « make a folder, then delete it », through the real plugin and
driver. For each: its time, and where it went (``desktop_profile``). The pointer
is timed, not drawn (``FakeCursor``); its search of the window is the real one.

Exit code: 0 the folder was made and put in the trash, 1 not, 3 something is missing.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import niri_session as ns  # noqa: E402

FOLDERS, FILES_ = 60, 900
NAME = "vacances"


def fill(home: Path, folders: int, files: int) -> None:
    """A home folder that has lived."""
    for i in range(folders):
        (home / f"Dossier {i:03}").mkdir(parents=True, exist_ok=True)
    for i in range(files):
        (home / f"fichier-{i:04}.txt").write_text("x\n")


def scenario(s, out: Path, report: dict) -> None:
    import desktop_profile as dp
    import bench_desktop as b
    import bench_desktop_busy as busy
    from loquivox.services import desktop, interrupt

    def step(name: str, tool: str, args: dict, app: str = b.FILES) -> str:
        interrupt.spoke()
        interrupt.user_turn("vas-y")
        profile, log = dp.Profile(), io.StringIO()
        began = time.monotonic()
        with dp.measured(profile), contextlib.redirect_stdout(log):
            result = desktop.perform(tool, {**args, "app": app})
        total = time.monotonic() - began
        stages, counts = profile.closed(total)
        report[name] = {"seconds": round(total, 2), "stages": stages, "counts": counts,
                        "journal": [l for l in log.getvalue().splitlines() if "Desktop" in l],
                        "result": result[:200]}
        shown = ", ".join(f"{k} {v:.2f}" for k, v in sorted(stages.items(), key=lambda kv: -kv[1]) if v >= 0.05)
        print(f"{name:28} {total:6.2f} s   {shown}")
        for line in report[name]["journal"]:
            print(f"      {line}")
        return result

    win = s.window(b.FILES)
    nodes_began = time.monotonic()
    nodes = desktop.probe(win["pid"])
    report["probe"] = {"seconds": round(time.monotonic() - nodes_began, 2), "nodes": len(nodes)}
    print(f"one reading of Files by AT-SPI: {report['probe']['seconds']} s, {len(nodes)} nodes")
    step("read", "desktop_read", {})
    step("new folder (ctrl+shift+n)", "desktop_keys", {"keys": ["ctrl", "shift", "n"]})
    step("type its name", "desktop_type", {"text": NAME + "\n"})
    made = (s.home / NAME).is_dir()
    time.sleep(1.0)
    step("delete it", "desktop_keys", {"keys": ["delete"]})
    time.sleep(2.0)
    report["made"], report["deleted"] = made, made and not (s.home / NAME).exists()
    s.screenshot(out / "slow.png")
    s.spawn(sys.executable, str(ROOT / "tests" / "bench_desktop_busy.py"))
    if not ns.wait_for(lambda: s.window(busy.APP_ID), 60):
        raise ns.SessionError("the busy application did not open a window")
    time.sleep(3.0)
    step("busy app: read", "desktop_read", {}, busy.APP_ID)
    step("busy app: type", "desktop_type", {"text": "vacances"}, busy.APP_ID)
    step("busy app: key", "desktop_keys", {"keys": ["ctrl", "a"]}, busy.APP_ID)
    # one that no longer answers is read as nothing at all, never as a tree with holes
    pid = s.window(busy.APP_ID)["pid"]
    os.kill(pid, signal.SIGSTOP)
    began = time.monotonic()
    nodes = desktop.probe(pid)
    report["frozen"] = {"seconds": round(time.monotonic() - began, 2), "nodes": len(nodes)}
    os.kill(pid, signal.SIGCONT)
    print(f"a frozen application: {report['frozen']['seconds']} s, {len(nodes)} nodes")
    print(f"folder made: {report['made']}, then gone: {report['deleted']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tools", type=Path, default=ns.DEFAULT_TOOLS)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--src", type=Path, default=ROOT / "src", help="the code measured")
    ap.add_argument("--folders", type=int, default=FOLDERS)
    ap.add_argument("--files", type=int, default=FILES_)
    ap.add_argument("--wallpaper", type=Path)
    ap.add_argument("--browser", default="zen", choices=("zen", "chrome", "none"))
    opts = ap.parse_args(argv)
    out, tools, src = opts.out.resolve(), opts.tools.resolve(), opts.src.resolve()
    sys.path.insert(0, str(src))
    if not ns.in_sandbox():
        try:
            ns.require(tools)
        except ns.Missing as e:
            print(f"⏭  {e}", file=sys.stderr)
            return ns.EXIT_MISSING
        out.mkdir(parents=True, exist_ok=True)
        more = ["--folders", str(opts.folders), "--files", str(opts.files), "--browser", opts.browser]
        if opts.wallpaper:
            shutil.copy(opts.wallpaper, out / "wallpaper.jpg")
            more += ["--wallpaper", str(out / "wallpaper.jpg")]
        read_only = [ROOT, src] + [Path(p) for p in {sys.prefix, sys.base_prefix}
                                   if not Path(p).is_relative_to("/usr")]
        ns.enter_sandbox([sys.executable, str(Path(__file__).resolve()), "--tools", str(tools),
                          "--out", str(out), "--src", str(src), *more], tools, read_only, [out])
    import bench_desktop as b
    import bench_desktop_browser as browsers
    import bench_desktop_pointer as pointer
    sys.path.insert(0, str(src))                  # the benches put their own first
    ns.NIRI_CONFIG += pointer.LAYOUT
    report: dict = {}
    with pointer.Session(Path("/tmp/s0"), "3840x2160") as s:
        shell = [sys.executable, str(ROOT / "tests" / "bench_desktop_shell.py")]
        s.spawn(*shell, *(["--wallpaper", str(opts.wallpaper)] if opts.wallpaper else []))
        fill(s.home, opts.folders, opts.files)
        if opts.browser != "none":
            browsers.open_browser(s, opts.browser, "accueil",
                                  ("--force-renderer-accessibility",) if opts.browser == "chrome" else ())
        for argv_, app in ((("gnome-text-editor",), b.EDITOR), ((sys.executable, str(b.DRAWING_APP)), b.DRAWING),
                           (("nautilus", str(s.home)), b.FILES)):
            s.spawn(*argv_)
            if not ns.wait_for(lambda: s.window(app), 60):
                raise ns.SessionError(f"{app} did not open a window")
            time.sleep(2.0)
        time.sleep(3.0)
        b.CURSOR = True                           # timed, not drawn
        import bench_desktop_busy as busy
        b.configure(s, (b.EDITOR, b.FILES, busy.APP_ID))
        scenario(s, out, report)
        from loquivox.services import desktop
        desktop.shutdown()
    (out / "slow.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report.get("deleted") and not report["frozen"]["nodes"] else 1


if __name__ == "__main__":
    sys.exit(main())
