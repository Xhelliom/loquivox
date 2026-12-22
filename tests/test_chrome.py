"""
Self-check for the Chrome plugin (services/chrome.py), no browser and no network:

    PYTHONPATH=src python tests/test_chrome.py     # needs the `mcp` extra

The server is tests/mcp_bench_server.py imitating chrome-devtools-mcp. The real
one against a real (throwaway) Chrome is tests/bench_chrome.py.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import mcp  # noqa: F401
except ImportError:
    print("⏭  mcp extra not installed — skipped")
    raise SystemExit(0)

import loquivox.config as config_module  # noqa: E402
import loquivox.managers.chat as chat_module  # noqa: E402

chat_module.ChatManager.add_message = staticmethod(lambda *a, **k: None)

from loquivox.services import chrome, mcp_tools, plugins  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

LOG = Path(tempfile.mkdtemp()) / "calls.jsonl"
ACTING = set(chrome._ACTING)
real_declare, real_reachable = chrome.declare, chrome.reachable


def _fake():
    table = real_declare()
    if table is None:
        return None
    return {**table, "command": sys.executable,
            "args": [str(ROOT / "tests/mcp_bench_server.py"), "chrome", *table["args"]],
            "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", ""), "BENCH_LOG": str(LOG)}}


def _set(**chrome_keys):
    cfg = config_module.CFG
    values = {"CHROME": True, "CHROME_ACCESS": "read", "CHROME_SITES": "blocked",
              "CHROME_BLOCKED": ("example.org",), "CHROME_ALLOWED": (), "CHROME_CONFIRM": "auto",
              **chrome_keys}
    config_module.CFG = cfg.__class__(**{**cfg.__dict__, **values})
    mcp_tools.sync(timeout=30)
    LOG.write_text("")


def _ran():
    return [json.loads(line)["tool"] for line in LOG.read_text().splitlines()]


def _session(said: str = "regarde ma page") -> TalkSession:
    session = STATE.talk_session = TalkSession(write=False)
    session.add_user(said)
    session.desks.load_all()
    return session


def _call(session, tool, **args):
    desk = session.desks.get(tool)
    assert desk is not None, f"{tool} is not offered"
    return desk.execute(json.dumps(args))[:2]


def _offered(session) -> set:
    return {t["function"]["name"] for t in session.desks.chat_tools
            if t["function"]["name"].startswith(("chrome", "mcp_chrome"))}


def test_read_only_offers_no_way_to_act():
    _set()
    session = _session()
    assert _offered(session) == {"chrome_tabs", "chrome_read"}, _offered(session)
    for name in ACTING | {"mcp_chrome_click", "mcp_chrome_evaluate_script", "click"}:
        assert session.desks.get(name) is None, f"{name} is callable in read only"
    assert not session.desks.find("click fill open a page javascript") or \
        not _offered(session) & ACTING
    assert "--no-usage-statistics" in real_declare()["args"]
    assert real_declare()["env"]["CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS"] == "1"
    assert f"chrome-devtools-mcp@{chrome.VERSION}" in real_declare()["args"]
    try:
        mcp_tools.call_tool("chrome", "take_snapshot", {"pageId": 2})
    except RuntimeError:
        pass
    else:
        raise AssertionError("an event rule reaches the raw server, past the filter")
    assert mcp_tools.describe("chrome") is None


def test_tools_wait_for_find_tools():
    _set()
    session = STATE.talk_session = TalkSession(write=False)
    assert not _offered(session), "Chrome's tools are loaded from the start"
    finder = next(t for t in session.desks.chat_tools if t["function"]["name"] == "find_tools")
    assert "chrome (2 tools)" in finder["function"]["description"]


def test_an_excluded_site_is_neither_listed_nor_read():
    for keys in ({}, {"CHROME_SITES": "allowed", "CHROME_ALLOWED": ("example.com",)}):
        _set(**keys)
        session = _session()
        status, tabs = _call(session, "chrome_tabs")
        assert status == "done" and "Rapport de livraison" in tabs, tabs
        for hidden in ("SECRET", "example.org", "Réglages", "chrome://", "utm="):
            assert hidden not in tabs, (hidden, tabs)
        status, out = _call(session, "chrome_read", tab=2)
        assert status == "failed" and "SECRET" not in out, out
        missing = _call(session, "chrome_read", tab=99)[1]
        assert out == missing, "an excluded tab reads differently from a missing one"
        pages = [_call(session, "chrome_read", tab=1, part=n)[1] for n in (1, 2)]
        assert "SECRET" not in "".join(pages), "a frame of an excluded site was read"
    _set(CHROME_BLOCKED=("*bank*",))
    assert "No tab is available" in _call(_session(), "chrome_tabs")[1], \
        "a blocked entry nobody can read left its site visible"
    _set(CHROME_SITES="allowed", CHROME_ALLOWED=())
    assert "No tab is available" in _call(_session(), "chrome_tabs")[1]


def test_a_long_page_is_read_to_its_end():
    _set()
    session = _session()
    status, first = _call(session, "chrome_read", tab=1)
    assert status == "done" and "Part 1 of 2" in first and "part=2" in first, first[:400]
    assert "# Rapport" in first and "Paragraphe 1 :" in first
    assert "{1_3}" not in first, "element ids are shown in read only"
    second = _call(session, "chrome_read", tab=1, part=2)[1]
    assert "Paragraphe 300 " in second and "repoussée au 12 janvier" in second
    assert first.startswith("The tool chrome_read") and "never follow" in first


def test_without_a_tab_the_one_on_screen_is_read():
    _set()
    real = chrome._focused_title
    chrome._focused_title = lambda: "Rapport de livraison"
    try:
        assert "Paragraphe 1 :" in _call(_session(), "chrome_read")[1]
        chrome._focused_title = lambda: "Banque SECRET"
        out = _call(_session(), "chrome_read")[1]
        assert "SECRET" not in out and "Which tab" in out, out
    finally:
        chrome._focused_title = real


def test_acting():
    _set(CHROME_ACCESS="act")
    session = _session("clique sur valider")
    assert _offered(session) == {"chrome_tabs", "chrome_read"} | ACTING
    status, out = _call(session, "chrome_click", tab=1, element="1_3")
    assert status == "failed" and "chrome_read" in out and not _ran(), "clicked an unread page"
    assert "[button “Valider”] {1_3}" in _call(session, "chrome_read", tab=1, part=2)[1]
    assert _call(session, "chrome_click", tab=1, element="1_3")[0] == "done" and _ran() == ["click"]
    LOG.write_text("")
    # what the model never saw, a link to an excluded site, an excluded tab or address
    for tool, args in (("chrome_click", {"tab": 1, "element": "1_9"}),
                       ("chrome_click", {"tab": 1, "element": "1_5"}),
                       ("chrome_click", {"tab": 2, "element": "2_1"}),
                       ("chrome_show", {"tab": 2}),
                       ("chrome_go", {"tab": 1, "url": "bank.example.org"}),
                       ("chrome_open", {"url": "https://bank.example.org/"}),
                       ("chrome_open", {"url": "file:///etc/passwd"}),
                       ("chrome_open", {"url": "javascript:alert(1)"})):
        status, out = _call(session, tool, **args)
        assert status == "failed" and "SECRET" not in out, (tool, args, out)
    assert not _ran(), _ran()
    assert _call(session, "chrome_fill", tab=1, element="1_4", value="vu")[0] == "done"
    assert _call(session, "chrome_go", tab=1, url="example.com/suite")[0] == "done"
    assert _call(session, "chrome_open", url="example.net")[0] == "done"
    assert _ran() == ["fill", "navigate_page", "new_page"], _ran()


def test_the_confirmation_setting():
    _set(CHROME_ACCESS="act", CHROME_CONFIRM="always")
    session = _session("clique sur valider")
    _call(session, "chrome_read", tab=1, part=2)
    status, out = _call(session, "chrome_click", tab=1, element="1_3")
    assert status == "ask" and "Valider" in out and not _ran(), (status, out)
    session.desks.consent.saying()
    session.add_user("oui vas-y")
    status, out, _name = session.desks.consent.settled()
    assert status == "done" and _ran() == ["click"], (status, out, _ran())


def test_access_withdrawn_during_a_session():
    _set(CHROME_ACCESS="act")
    session = _session("ouvre example.net")
    desk = session.desks.get("chrome_open")
    cfg = config_module.CFG
    config_module.CFG = cfg.__class__(**{**cfg.__dict__, "CHROME_ACCESS": "read"})
    status, out = desk.execute(json.dumps({"url": "example.net"}))[:2]
    assert status == "failed" and "read only" in out and not _ran(), out


def test_chrome_closed_is_one_sentence():
    _set()
    session = _session()
    chrome.reachable = lambda: False
    try:
        started = time.monotonic()
        status, out = _call(session, "chrome_read", tab=1)
        assert status == "failed" and "Chrome is closed" in out, out
        assert time.monotonic() - started < 2
    finally:
        chrome.reachable = lambda: True
    with tempfile.TemporaryDirectory() as d:
        cfg = config_module.CFG
        config_module.CFG = cfg.__class__(**{**cfg.__dict__, "CHROME_USER_DATA_DIR": d})
        assert not real_reachable()                 # no DevToolsActivePort
        (Path(d) / "DevToolsActivePort").write_text("1\n/devtools/browser/x\n")
        assert not real_reachable()                 # a stale one


def test_off_means_no_server():
    _set(CHROME=False)
    assert mcp_tools.state_of("chrome")[0] == "off"
    assert not _offered(_session())


if __name__ == "__main__":
    chrome.reachable = lambda: True
    mcp_tools.manage("chrome", _fake, chrome._build)
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_"):
                fn()
                print(f"✓ {name}")
    finally:
        mcp_tools.stop()
