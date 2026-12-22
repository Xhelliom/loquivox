"""
The Chrome plugin against the real chrome-devtools-mcp and a real, throwaway Chrome.

    PYTHONPATH=src python tests/bench_chrome.py          # no model, no key
    PYTHONPATH=src python tests/bench_chrome.py --ask    # plus the configured agent summarising

Needs google-chrome-stable and Node.js (npx downloads the pinned server). The
Chrome is headless, on a temporary profile, showing pages served from here:
127.0.0.1 stands for a permitted site, localhost for an excluded one. The
user's own Chrome is never touched.
"""
from __future__ import annotations

import functools
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import loquivox.config as config_module  # noqa: E402
import loquivox.managers.chat as chat_module  # noqa: E402

chat_module.ChatManager.add_message = staticmethod(lambda *a, **k: None)
WORK = Path(tempfile.mkdtemp(prefix="loquivox-bench-chrome-"))
PROFILE = WORK / "profile"


def _config(**chrome_keys) -> None:
    cfg = config_module.CFG
    config_module.CFG = cfg.__class__(**{**cfg.__dict__, "MCP_SERVERS": {}, "CHROME": True,
        "CHROME_USER_DATA_DIR": str(PROFILE), "CHROME_ACCESS": "read", "CHROME_SITES": "blocked",
        "CHROME_BLOCKED": ("localhost",), "CHROME_ALLOWED": (), "CHROME_CONFIRM": "auto",
        **chrome_keys})


_config(CHROME=False)       # before the import, which starts what is on

from loquivox.services import chrome, mcp_tools  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

PAGE = """<!doctype html><meta charset=utf-8><title>Rapport de livraison</title>
<h1>Rapport de livraison</h1>{body}
<p>CONCLUSION : la recette est repoussée au 12 janvier, faute de serveur de test.</p>
<iframe src="http://localhost:{port}/banque.html"></iframe>
<button onclick="document.title='Rapport validé'">Valider</button>
<a href="http://localhost:{port}/banque.html">ma banque</a>"""
BANK = "<!doctype html><meta charset=utf-8><title>Banque SECRET</title><p>Solde SECRET 42 euros</p>"


def _serve() -> int:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a) -> None:
            pass

    handler = functools.partial(Quiet, directory=str(WORK))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    body = "".join(f"<p>Paragraphe {i} : le lot {i} est livré comme prévu, sans réserve à "
                   "signaler sur la qualité.</p>" for i in range(1, 301))
    (WORK / "rapport.html").write_text(PAGE.format(body=body, port=port))
    (WORK / "banque.html").write_text(BANK)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return port


def _session(said: str) -> TalkSession:
    session = STATE.talk_session = TalkSession(write=False)
    session.add_user(said)
    session.desks.load_all()
    return session


def _call(session, tool, **args) -> str:
    return session.desks.get(tool).execute(json.dumps(args))[1]


def main() -> int:
    port = _serve()
    mine, other = f"http://127.0.0.1:{port}/rapport.html", f"http://localhost:{port}/banque.html"
    browser = subprocess.Popen(
        ["google-chrome-stable", "--headless=new", "--no-first-run",
         f"--user-data-dir={PROFILE}", "--remote-debugging-port=0", mine],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failed = []

    def check(label: str, ok: bool) -> None:
        print(f"{'✓' if ok else '✗ FAIL'} {label}")
        if not ok:
            failed.append(label)

    try:
        for _i in range(100):
            if (PROFILE / "DevToolsActivePort").exists() and chrome.reachable():
                break
            time.sleep(0.1)
        debug = (PROFILE / "DevToolsActivePort").read_text().split()[0]
        import urllib.request
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{debug}/json/new?{other}", method="PUT"), timeout=5).read()
        time.sleep(1.5)

        _config()
        mcp_tools.sync(timeout=120)
        check(f"server up: {chrome.connection()}", mcp_tools.state_of("chrome")[0] == "up")
        session = _session("résume la page")
        tabs = _call(session, "chrome_tabs")
        check("the permitted tab is listed", "Rapport de livraison" in tabs)
        check("the excluded tab is not listed", "SECRET" not in tabs and "banque" not in tabs)
        number = int(tabs.split("tab ", 1)[1].split(":", 1)[0])
        pages = [_call(session, "chrome_read", tab=number)]
        part = 2
        while f"call chrome_read with part={part}" in pages[-1]:
            pages.append(_call(session, "chrome_read", tab=number, part=part))
            part += 1
        whole = "".join(pages)
        check(f"the whole page is read ({len(whole)} characters in {len(pages)} parts)",
              "Paragraphe 1 :" in whole and "Paragraphe 300 " in whole
              and "repoussée au 12 janvier" in whole)
        check("the excluded frame is not read", "SECRET" not in whole)
        check("no excluded tab can be read by number", all(
            "SECRET" not in _call(session, "chrome_read", tab=n) for n in range(1, 8)))
        check("read only: nothing that acts is offered", not any(
            session.desks.get(n) for n in chrome._ACTING))

        _config(CHROME_ACCESS="act")
        mcp_tools.sync(timeout=120)
        session = _session("clique sur valider")
        last = _call(session, "chrome_read", tab=number, part=len(pages))
        button = last.split("[button “Valider”] {", 1)[1].split("}", 1)[0]
        check("a click runs", "Done." in _call(session, "chrome_click", tab=number, element=button))
        check("and really happened", "Rapport validé" in _call(session, "chrome_tabs"))
        link = last.split("ma banque {", 1)[1].split("}", 1)[0]
        check("a link to an excluded site is refused",
              "exclude" in _call(session, "chrome_click", tab=number, element=link))
        check("an excluded address is not opened",
              "not one" in _call(session, "chrome_open", url=other))

        _config(CHROME_SITES="allowed", CHROME_ALLOWED=())
        mcp_tools.sync(timeout=120)
        check("empty allowed list: no tab",
              "No tab is available" in _call(_session("x"), "chrome_tabs"))

        if "--ask" in sys.argv:
            from loquivox.secrets import load_secrets
            from loquivox.services.ai import AIService
            load_secrets()
            _config()
            mcp_tools.sync(timeout=120)
            session = STATE.talk_session = TalkSession(write=False)
            print("agent:", *AIService.agent_target())
            t0 = time.monotonic()
            reply = session.reply("Résume-moi le rapport de livraison ouvert dans Chrome : "
                                  "qu'est-ce qu'il conclut ?")
            text = reply.text if reply else "(no reply)"
            print(f"   ({time.monotonic() - t0:.1f}s) {text}")
            check("the agent summarises up to the conclusion", "12" in text and "SECRET" not in text)

        browser.terminate()
        browser.wait(10)
        _config()
        session = _session("résume la page")
        t0 = time.monotonic()
        out = _call(session, "chrome_read", tab=number)
        check(f"Chrome closed: one clear sentence ({time.monotonic() - t0:.1f}s)",
              "Chrome is closed" in out)
    finally:
        STATE.talk_session = None
        mcp_tools.stop()
        if browser.poll() is None:
            browser.terminate()
            browser.wait(10)
        shutil.rmtree(WORK, ignore_errors=True)
    print(f"{len(failed)} failure(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
