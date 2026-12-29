"""
The actions Gemini's voice runs itself (``Plugin.direct``), offline: the mixed
``consult`` mode with a plugin the core has never heard of, then the real
``desktop_open`` for consent, halt and exclusions. No network, no audio device.

    python tests/test_direct.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import contextlib
import io
import json
import threading
import types
from dataclasses import replace
from pathlib import Path

import test_desktop_open as opened          # its fake niri, driver and menu entries
from test_companion_thinking import _wait

import loquivox.config as config_module
from loquivox.services import consent, gemini_live, interrupt, plugins, request_timing
from loquivox.services.ai import AIService
from loquivox.services.gemini_live import CONSULT_TOOL, GeminiLive
from loquivox.services.talk import ALREADY_WORKING, HANDED_OVER, TalkSession
from loquivox.state import STATE

ROOT = Path(__file__).resolve().parents[1]

done: list = []                             # what really ran, in order
inside, release = threading.Event(), threading.Event()
release.set()


def _open(args):
    inside.set()
    assert release.wait(5)
    done.append("open " + args["name"])
    return f"{args['name']} is open; and a long reading of its window"


def _write(args):
    done.append("write")
    return "written"


def _fake() -> None:
    plugins._loaded = True
    plugins._REGISTRY.clear()
    schema = consent.with_params({"type": "object", "properties": {"name": {"type": "string"}}})
    plugins.register(plugins.Plugin(
        name="opener", description="long description", parameters=schema, direct="Open it.",
        brief=lambda r: r.split(";")[0], chat_only=True,
        run=lambda a: consent.guarded("opener", a, _open),
        message=lambda a, r: {"role": "system", "content": str(r)}))
    plugins.register(plugins.Plugin(
        name="writer", description="d", parameters={"type": "object"}, run=_write, chat_only=True,
        message=lambda a, r: {"role": "system", "content": r}))


class Model:
    """The agent: calls ``writer`` once, then answers."""

    def __init__(self) -> None:
        self.requests: list = []

    def __call__(self, messages, tool_calls_out=None, **_kw):
        self.requests.append(json.dumps(messages, ensure_ascii=False))
        if not any(m.get("role") == "tool" for m in messages):
            tool_calls_out.append({"id": "c1", "name": "writer", "arguments": "{}"})
            return ""
        return "Ouvert et écrit."


def _start():
    """``(talk, session, model, call, answers)`` with the fake plugins, « ouvre » said."""
    _fake()
    done.clear(), inside.clear(), release.set()
    model = Model()
    AIService.complete = staticmethod(model)
    STATE.talk_session = session = TalkSession(write=False)
    talk = GeminiLive(session)
    session.desks.consent.wait = 0.2
    answers: dict = {}

    class _Conn:
        async def send_tool_response(self, function_responses):
            for r in function_responses:
                if not r.get("will_continue"):
                    answers[r["id"]] = (r["response"]["output"], r["scheduling"])
    talk._conn = _Conn()
    threading.Thread(target=talk._loop.run_forever, daemon=True).start()
    talk._config()                          # what is declared, as at open

    def call(*calls):
        """One server message: ``(id, name, args)`` each."""
        talk._handle(types.SimpleNamespace(tool_call=types.SimpleNamespace(function_calls=[
            types.SimpleNamespace(id=i, name=n, args=a) for i, n, a in calls])))
    session.add_user("ouvre Fichiers")
    return talk, session, model, call, answers


def test_declared() -> None:
    talk, session, *_ = _start()
    cfg = talk._config()
    decls = {d["name"]: d for d in cfg["tools"][0]["function_declarations"]}
    assert list(decls) == [CONSULT_TOOL, "opener"], "only what a plugin declares direct"
    assert decls["opener"]["description"] == "Open it."
    assert "and_more" in decls["opener"]["parameters_json_schema"]["properties"]
    assert "user_doubt" in decls["opener"]["parameters_json_schema"]["properties"]
    assert "opener" in cfg["system_instruction"]
    plugins._REGISTRY.pop("opener")
    session = TalkSession(write=False)
    plain = GeminiLive(session)._config()
    assert [d["name"] for d in plain["tools"][0]["function_declarations"]] == [CONSULT_TOOL]
    assert plain["system_instruction"].endswith(gemini_live.CONSULT_CLAUSE)
    print("✓ a plugin says it is direct; without one nothing changes")


def test_alone() -> None:
    talk, session, model, call, answers = _start()
    call(("a", "opener", {"name": "Fichiers"}))
    assert _wait(lambda: "a" in answers)
    assert done == ["open Fichiers"] and not model.requests, "the agent model was asked"
    out = answers["a"][0]
    assert "Fichiers is open" in out and "long reading" not in out, out
    print("✓ a simple action runs without the agent loop, and the voice gets one sentence")


def test_composed() -> None:
    for what in ("and_more", "a second call"):
        talk, session, model, call, answers = _start()
        release.clear()
        if what == "and_more":
            call(("a", "opener", {"name": "Fichiers", "and_more": True}))
        else:       # both in one message, the loop listed first: it still comes second
            call(("b", CONSULT_TOOL, {}), ("a", "opener", {"name": "Fichiers"}))
        assert inside.wait(5)
        assert not model.requests, "the loop started beside the direct gesture"
        release.set()
        key = "a" if what == "and_more" else "b"
        assert _wait(lambda: key in answers and "a" in answers), answers
        assert done == ["open Fichiers", "write"], (what, done)
        assert answers[key] == ("Ouvert et écrit.", "WHEN_IDLE"), answers
        first = model.requests[0]
        assert HANDED_OVER[:40] in first and "long reading of its window" in first, first
        assert "ACTIONS YOU HAVE ALREADY RUN" in first
    print("✓ a composed request: the direct gesture, then the loop, nothing done twice")


def test_one_line() -> None:
    """A composed request is one ⏱️ line, whichever way the voice called."""
    talk, session, model, call, answers = _start()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        call(("b", CONSULT_TOOL, {}), ("a", "opener", {"name": "Fichiers"}))
        assert _wait(lambda: "a" in answers and "b" in answers and not talk._working)
        assert _wait(lambda: request_timing._request is None)
    assert out.getvalue().count("Request:") == 1, out.getvalue()
    print("✓ one request, one timing line")


def test_one_task() -> None:
    talk, session, model, call, answers = _start()
    session._busy = True                    # a loop is at work
    call(("a", "opener", {"name": "Fichiers"}))
    assert _wait(lambda: "a" in answers)
    assert answers["a"] == (ALREADY_WORKING, "SILENT") and not done, (answers, done)
    print("✓ one task at a time: no direct gesture beside a running loop")


def test_consent() -> None:
    talk, session, model, call, answers = _start()
    call(("a", "opener", {"name": "Fichiers", "user_doubt": "vague", "and_more": True}))
    assert _wait(lambda: "a" in answers)
    assert not done and not model.requests, "a held action ran, or the request went on"
    assert "NOTHING WAS DONE YET" in answers["a"][0] and "do not ask again" in answers["a"][0]
    session.desks.consent.saying()
    session.add_user("oui vas-y")
    assert _wait(lambda: done == ["open Fichiers"]), done
    talk, session, model, call, answers = _start()
    session.desks.consent.notified()        # nothing said since a notification
    call(("a", "opener", {"name": "Fichiers"}))
    assert _wait(lambda: "a" in answers) and not done
    print("✓ the spoken yes and « nothing acts unless you spoke » hold for a direct action")


def test_desktop() -> None:
    """The real desktop_open, as the voice calls it."""
    def run(name, appear=False, **args):
        opened.fresh()
        if appear:
            opened.appears[f"{opened.ASSISTANT}.desktop"] = opened.ASSISTANT
        opened.b.offer()
        STATE.talk_session = session = TalkSession(write=False)
        session.add_user("ouvre " + name)
        session.desks.consent.wait = 0.2
        assert "desktop_open" in session.desks.direct and len(session.desks.direct) == 1
        assert session.reserve_direct()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            if args.get("halt"):
                interrupt.stop("key")
            request_timing.call()
            status, said, _q = session.act_directly(
                "desktop_open", json.dumps({"name": name, **args.get("more", {})}))
            request_timing.end()
        session.desks.close()
        return status, said, out.getvalue()

    for name in ("Alacritty", "KeePassXC", "Visual Studio Code", "Loquivox"):
        status, said, _out = run(name)
        assert status == "failed" and not opened.spawned, (name, status, said, opened.spawned)
    config_module.CFG = replace(config_module.CFG, DESKTOP_EXCLUDED=(opened.ASSISTANT,))
    status, said, _out = run("Music Assistant")
    assert status == "failed" and not opened.spawned, (status, said)
    config_module.CFG = replace(config_module.CFG, DESKTOP_EXCLUDED=())
    status, said, _out = run("Music Assistant", halt=True)
    assert status == "failed" and "STOPPED" in said and not opened.spawned, (status, said)
    status, said, _out = run("Music Assistant", more={"user_doubt": "vague"})
    assert status == "ask" and not opened.spawned, (status, said)
    config_module.CFG = replace(config_module.CFG, DESKTOP_CONFIRM="always")
    status, _said, _out = run("Music Assistant")
    assert status == "ask" and not opened.spawned, status
    config_module.CFG = replace(config_module.CFG, DESKTOP_CONFIRM="auto")
    print("✓ exclusions, halt and confirmation hold for desktop_open called by the voice")

    status, said, out = run("Music Assistant", appear=True)
    assert status == "done" and said == "Music Assistant is open", (status, said, out)
    line = next(l for l in out.splitlines() if "Request:" in l)
    assert "sent" in line and "first action" in line, line
    assert "Music" not in line and "open" not in line, "the timing line says what was done"
    print("✓ done only when the window is there, and the timing line carries no content")


def test_core_names_no_plugin() -> None:
    _fake()
    plugins._REGISTRY.clear()
    plugins._loaded = False
    names = [p.name for p in plugins.all_plugins()]
    for module in ("talk", "gemini_live", "plugins", "request_timing"):
        source = (ROOT / "src/loquivox/services" / f"{module}.py").read_text()
        found = [n for n in names if f'"{n}"' in source or f"'{n}'" in source
                 or (n.startswith("desktop_") and n in source)]
        assert not found, (module, found)
    print("✓ the core names no plugin")


if __name__ == "__main__":
    real = AIService.complete
    try:
        test_declared()
        test_alone()
        test_composed()
        test_one_line()
        test_one_task()
        test_consent()
        test_desktop()
        test_core_names_no_plugin()
    finally:
        AIService.complete = real
        STATE.talk_session = None
