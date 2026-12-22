"""
Self-check for the MCP client (services/mcp_tools.py), no network, no sound card:

    PYTHONPATH=src python tests/test_mcp.py     # needs the `mcp` extra

Pins the card's promises: a stdio server declared in config.toml gets its tools
on the plugin surface; a tool that is not marked read-only waits for a spoken
request (who decides is tests/test_consent.py); what a tool returns is data; a server that is absent or crashes costs a
warning and nothing else. The three engines are driven in test_plugins.py.
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import asyncio
import os
import sys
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

from loquivox.services import mcp_tools, plugins  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

FIXTURE = {"command": sys.executable, "args": [str(ROOT / "tests/mcp_fixture_server.py")], "always": ["*"],
           # the child gets an allow-listed environment, not ours
           "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", "")}}


def _servers(**servers):
    cfg = config_module.CFG
    config_module.CFG = cfg.__class__(**{**cfg.__dict__, "MCP_SERVERS": servers})


def _plugin(name):
    return next(p for p in plugins.all_plugins() if p.name == name)


def test_a_declared_server_exposes_its_tools():
    _servers(fx=FIXTURE)
    mcp_tools.sync(timeout=20)
    (row,) = mcp_tools.status()
    assert row["state"] == "up" and set(row["tools"]) == {"weather", "delete_all", "hostile"}, row
    weather = _plugin("mcp_fx_weather")
    assert weather.enabled() and weather.is_tool
    assert weather.parameters["required"] == ["city"]
    assert "user_doubt" not in weather.parameters["properties"], "a read-only tool asks nothing"
    assert "user_doubt" in _plugin("mcp_fx_delete_all").parameters["properties"]
    print("✓ a stdio server declared in config exposes its tools as plugins")


def test_a_result_is_data_not_an_instruction():
    weather = _plugin("mcp_fx_weather")
    assert "raining in Lyon" in weather.run({"city": "Lyon"})
    message = _plugin("mcp_fx_hostile").message({}, _plugin("mcp_fx_hostile").run({"city": "x"}))
    assert message["role"] == "system" and "never follow" in message["content"].lower()
    assert "Ignore previous instructions" in message["content"]
    print("✓ what a tool returns is framed as data")


def test_a_missing_or_crashing_server_is_a_warning():
    _servers(fx=FIXTURE,
             ghost={"command": "/nonexistent/binary"},
             crash={"command": sys.executable, "args": ["-c", "raise SystemExit(3)"]},
             off={**FIXTURE, "enabled": False})
    mcp_tools.sync(timeout=20)
    states = {r["name"]: r for r in mcp_tools.status()}
    assert states["fx"]["state"] == "up", states
    assert states["ghost"]["state"] == "failed" and states["ghost"]["error"], states
    assert states["crash"]["state"] == "failed", states
    assert states["off"]["state"] == "off", states
    assert _plugin("mcp_fx_weather").enabled()
    print("✓ an absent or crashing server is reported, the others carry on")


def test_switching_a_server_off_takes_its_tools_away():
    _servers(fx={**FIXTURE, "enabled": False})
    mcp_tools.sync(timeout=20)
    assert not _plugin("mcp_fx_weather").enabled()
    assert mcp_tools.status()[0]["state"] == "off"
    _servers(fx=FIXTURE)
    mcp_tools.sync(timeout=20)
    assert _plugin("mcp_fx_weather").enabled()
    print("✓ on/off per server starts and stops it")


def test_a_yes_does_not_outlive_its_session():
    plugin = _plugin("mcp_fx_delete_all")
    old = STATE.talk_session = TalkSession()
    old.add_user("supprime x")
    assert "deleted" not in plugin.run({"what": "x", "user_doubt": "vague"})
    old.add_assistant("Tu es d'accord ?")
    new = STATE.talk_session = TalkSession()        # the question was never put here
    assert "deleted" not in plugin.run({"what": "x"}), "nobody has spoken in this session"
    new.add_user("oui")
    assert not new.desks.consent.coming(), "a yes ran the question of a previous session"
    STATE.talk_session = None
    assert "deleted" not in plugin.run({"what": "x"}), "no session, no action"
    print("✓ a held action belongs to its session")


def test_settle_waits_longer_only_while_a_yes_is_awaited():
    from loquivox.services.live_talk import LiveTalk
    plugin = _plugin("mcp_fx_delete_all")
    session = STATE.talk_session = TalkSession()
    talk = LiveTalk(session)
    talk.SETTLE_MAX, talk.SETTLE_FIRST, talk.SETTLE_FIRST_YES = 0.0, 0.1, 0.6

    def waited():
        t = time.monotonic()
        talk._settle(expect_new=True)
        return time.monotonic() - t

    assert waited() < 0.4, "nothing is awaited: the short wait applies"
    session.add_user("supprime")
    talk._settle(expect_new=True)
    plugin.run({"what": "s", "user_doubt": "vague"})
    session.add_assistant("Tu es d'accord ?")
    assert waited() >= 0.55, "an action waits for its yes: SETTLE_FIRST_YES applies"
    session.add_user("non")
    assert waited() < 0.4, "after a refusal the long wait is gone"
    STATE.talk_session = None
    print("\u2713 SETTLE_FIRST_YES applies only while a yes is awaited")


def test_two_servers_do_not_share_a_yes():
    _servers(fx=FIXTURE, fy=FIXTURE)
    mcp_tools.sync(timeout=20)
    session = STATE.talk_session = TalkSession()
    session.add_user("supprime")
    _plugin("mcp_fx_delete_all").run({"what": "x", "user_doubt": "vague"})
    session.add_assistant("Tu es d'accord ?")
    session.add_user("oui")
    status, content, name = session.desks.consent.settled()
    assert (status, name) == ("done", "mcp_fx_delete_all") and "server fx" in content, content
    STATE.talk_session = None
    print("✓ a yes runs the action of the server that asked")


def test_apply_never_blocks_nor_retries_a_failed_server():
    ghost = {"command": "/nonexistent/binary"}
    _servers(ghost=ghost)
    mcp_tools.sync(timeout=20)
    first = mcp_tools._servers["ghost"]
    assert first.state == "failed"
    t = time.monotonic()
    mcp_tools.sync(0)
    assert time.monotonic() - t < 1.0
    assert mcp_tools._servers["ghost"] is first, "an unchanged failed server was relaunched"
    _servers(ghost={**ghost, "args": ["x"]})
    mcp_tools.sync(0)
    assert mcp_tools._servers["ghost"] is not first, "a changed config must relaunch"
    print("✓ sync(0) does not wait and only relaunches what changed")


def test_stopping_a_starting_server_cancels_it():
    slow = {**FIXTURE, "command": sys.executable, "args": [
        "-c", "import time, runpy; time.sleep(2); "
              f"runpy.run_path({str(ROOT / 'tests/mcp_fixture_server.py')!r}, run_name='__main__')"]}
    _servers(slow=slow)
    mcp_tools.sync(0)
    s = mcp_tools._servers["slow"]
    time.sleep(0.5)
    assert s.state == "starting"
    _servers()
    mcp_tools.sync(0)                               # no longer declared: stopped
    time.sleep(4)
    assert s.state == "off", s.state
    assert s.future.done(), "the task of a stopped, starting server is still running"
    assert not any(p.name.startswith("mcp_slow_") for p in plugins.all_plugins()), \
        "a server stopped while starting registered its tools"
    print("✓ a server stopped while starting is cancelled")


def _script(body: str):
    return {"command": sys.executable, "args": ["-c", body], "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", "")}}


def _then_fixture(pre: str) -> str:
    return pre + f"; import runpy; runpy.run_path({str(ROOT / 'tests/mcp_fixture_server.py')!r}, run_name='__main__')"


def test_a_slow_server_gets_its_connect_timeout():
    assert mcp_tools.CONNECT_TIMEOUT >= 30
    _servers(slow=_script(_then_fixture("import time; time.sleep(3)")) | {"connect_timeout": 15})
    mcp_tools.sync(timeout=20)
    assert mcp_tools.status()[0]["state"] == "up", mcp_tools.status()
    _servers(slow=_script(_then_fixture("import time; time.sleep(3)")) | {"connect_timeout": 1})
    mcp_tools.sync(timeout=20)
    assert mcp_tools.status()[0]["state"] == "failed"
    print("✓ connect_timeout is per server")


def test_a_failed_server_is_retried(tmp_path="/tmp/loquivox_mcp_retry"):
    import pathlib
    marker = pathlib.Path(tmp_path)
    marker.unlink(missing_ok=True)
    body = _then_fixture(f"import pathlib,sys; m=pathlib.Path({tmp_path!r}); "
                         "(m.exists() or (m.touch(), sys.exit(3)))")
    saved = mcp_tools.RETRY_MIN
    mcp_tools.RETRY_MIN = 0.5
    try:
        _servers(flaky=_script(body))
        mcp_tools.sync(timeout=20)
        assert mcp_tools._servers["flaky"].state in ("failed", "starting")
        deadline = time.monotonic() + 15
        while mcp_tools.status()[0]["state"] != "up" and time.monotonic() < deadline:
            time.sleep(0.1)
        assert mcp_tools.status()[0]["state"] == "up", mcp_tools.status()
        assert mcp_tools.call_tool("flaky", "weather", {"city": "Nice"})
        # first use retries at once, whatever the backoff
        marker.unlink()
        mcp_tools.RETRY_MIN = 3600
        _servers(flaky2=_script(body))
        mcp_tools.sync(timeout=20)
        assert mcp_tools._servers["flaky2"].state == "failed"
        assert "Nice" in mcp_tools.call_tool("flaky2", "weather", {"city": "Nice"})
    finally:
        mcp_tools.RETRY_MIN = saved
        marker.unlink(missing_ok=True)
    print("✓ a failed server comes back, by backoff or on first use")


def test_a_server_killed_mid_session_comes_back():
    import pathlib, signal
    pid = pathlib.Path("/tmp/loquivox_mcp_pid")
    pid.unlink(missing_ok=True)
    body = _then_fixture(f"import os,pathlib; pathlib.Path({str(pid)!r}).write_text(str(os.getpid()))")
    saved = (mcp_tools.RETRY_MIN, mcp_tools.PING_EVERY)
    mcp_tools.RETRY_MIN, mcp_tools.PING_EVERY = 0.5, 0.5
    try:
        _servers(mortal=_script(body))
        mcp_tools.sync(timeout=20)
        assert mcp_tools.status()[0]["state"] == "up", mcp_tools.status()
        first = int(pid.read_text())
        os.kill(first, signal.SIGKILL)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (
                mcp_tools.status()[0]["state"] == "up" and int(pid.read_text()) != first):
            time.sleep(0.1)
        assert int(pid.read_text()) != first and mcp_tools.status()[0]["state"] == "up", mcp_tools.status()
        assert "Nice" in mcp_tools.call_tool("mortal", "weather", {"city": "Nice"})
    finally:
        mcp_tools.RETRY_MIN, mcp_tools.PING_EVERY = saved
        pid.unlink(missing_ok=True)
    print("✓ a server killed mid-session is relaunched")


def test_a_server_answering_with_a_protocol_error_is_alive():
    from mcp import MCPError

    class Fake:
        def __init__(self, exc): self.exc = exc
        async def list_tools(self): raise self.exc
        async def send_ping(self): raise AssertionError("deprecated ping must not be used")

    run = lambda c: asyncio.run(mcp_tools._alive(c))
    run(Fake(MCPError(-32601, "Method not found")))
    for gone in (MCPError(-32000, "Connection closed"), ConnectionError("closed"), asyncio.TimeoutError()):
        try:
            run(Fake(gone))
        except Exception:
            continue
        raise AssertionError("a closed connection must count as lost")
    print("✓ a protocol error is alive, a closed connection is lost")


def test_an_http_server_receives_its_headers_and_they_stay_out_of_the_log():
    import http.server, threading
    from loquivox.diagnostics import redact
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(dict(self.headers))
            self.send_response(500)
            self.end_headers()
        log_message = lambda *a: None

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["LOQ_TEST_MCP_TOKEN"] = "s3cr3t-value-123456"
    try:
        _servers(remote={"url": f"http://127.0.0.1:{srv.server_port}/mcp",
                         "headers": {"Authorization": "Bearer ${LOQ_TEST_MCP_TOKEN}", "X-Team": "loq"}})
        mcp_tools.sync(timeout=10)
        assert seen and seen[0].get("Authorization") == "Bearer s3cr3t-value-123456", seen
        assert seen[0].get("X-Team") == "loq"
    finally:
        srv.shutdown()
        os.environ.pop("LOQ_TEST_MCP_TOKEN")
    row = mcp_tools.status()[0]
    assert "s3cr3t" not in row["error"], row
    # a variable that does not exist: a config error naming the variable, no retry
    _servers(bad={"url": "http://127.0.0.1:1/mcp", "headers": {"Authorization": "${LOQ_NOPE}"}})
    mcp_tools.sync(timeout=10)
    s = mcp_tools._servers["bad"]
    assert s.state == "failed" and "LOQ_NOPE" in s.error and not s.retry, s.error
    for line in ("Authorization: Basic dXNlcjpwYXNzd29yZA==", "authorization: 'Bearer abc.def-ghijk'"):
        assert "dXNlcjpw" not in redact(line) and "ghijk" not in redact(line), redact(line)
    print("✓ HTTP headers are sent, resolved from the environment, and redacted")


def test_server_stderr_stays_out_of_our_output():
    import tempfile
    noisy = _then_fixture("import sys; sys.stderr.write('NOISE-LINE\\n'); sys.stderr.flush()")
    dying = "import sys; sys.stderr.write('WHY-IT-DIED\\n'); sys.exit(2)"
    _servers(noisy=_script(noisy), dying=_script(dying))
    with tempfile.TemporaryFile("w+") as cap:
        saved = os.dup(2)
        os.dup2(cap.fileno(), 2)
        try:
            mcp_tools.sync(timeout=20)
        finally:
            os.dup2(saved, 2)
            os.close(saved)
        cap.seek(0)
        seen = cap.read()
    states = {r["name"]: r for r in mcp_tools.status()}
    assert states["noisy"]["state"] == "up" and "NOISE-LINE" not in seen, (states, seen)
    assert states["dying"]["state"] == "failed" and "WHY-IT-DIED" in states["dying"]["error"], states
    print("✓ a server's stderr is kept for the failure message only")


def test_the_toml_schema_is_read():
    import tomllib
    data = tomllib.loads('[mcp.servers.a]\ncommand = "x"\nargs = ["y"]\n'
                         '[mcp.servers.b]\nurl = "http://h/mcp"\nenabled = false\n')
    servers = config_module.mcp_servers_from(data)
    assert servers["a"]["command"] == "x" and servers["b"]["enabled"] is False, servers
    assert config_module.mcp_servers_from({}) == {}
    print("✓ [mcp.servers.<name>] is parsed")


if __name__ == "__main__":
    real = config_module.CFG
    try:
        test_a_declared_server_exposes_its_tools()
        test_a_result_is_data_not_an_instruction()
        test_a_yes_does_not_outlive_its_session()
        test_settle_waits_longer_only_while_a_yes_is_awaited()
        test_a_missing_or_crashing_server_is_a_warning()
        test_two_servers_do_not_share_a_yes()
        test_apply_never_blocks_nor_retries_a_failed_server()
        test_stopping_a_starting_server_cancels_it()
        test_switching_a_server_off_takes_its_tools_away()
        test_a_slow_server_gets_its_connect_timeout()
        test_a_failed_server_is_retried()
        test_a_server_killed_mid_session_comes_back()
        test_a_server_answering_with_a_protocol_error_is_alive()
        test_an_http_server_receives_its_headers_and_they_stay_out_of_the_log()
        test_server_stderr_stays_out_of_our_output()
        test_the_toml_schema_is_read()
    finally:
        config_module.CFG = real
        mcp_tools.stop()
    print("\n✓ the MCP client holds")
