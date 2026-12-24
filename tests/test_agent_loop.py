"""
Self-check for the tool agent loop (``TalkSession._with_tools``), no network:

    PYTHONPATH=src python tests/test_agent_loop.py     # needs the `mcp` extra

One delegation chains several tool calls on the real MCP fixture server, with
the model faked: it sees each real result, a missing argument is read rather
than guessed, a doubt is asked and the code runs the action on the yes, and what is said
afterwards follows the call's real status — never the model's story.
"""
from __future__ import annotations

import _hermetic  # noqa: F401

import json
import os
import sys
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
from loquivox.services import ai as ai_module, mcp_tools  # noqa: E402
from loquivox.services.talk import LEFT_PROMPT, TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

chat_module.ChatManager.add_message = staticmethod(lambda *a, **k: None)

cfg = config_module.CFG
config_module.CFG = cfg.__class__(**{**cfg.__dict__, "MCP_SERVERS": {"fx": {
    "command": sys.executable, "args": [str(ROOT / "tests/mcp_agent_server.py")],
    "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", "")}, "always": ["*"]}}})
mcp_tools.sync(timeout=20)

real = ai_module.AIService.complete


def call(name, **args):
    return {"id": f"c-{name}", "name": f"mcp_fx_{name}", "arguments": json.dumps(args)}


def drive(script, session):
    """A model that follows ``script(messages) -> list of calls | str``."""
    seen = []

    def fake(messages, on_delta=None, tools=None, tool_calls_out=None, **kw):
        seen.append((messages, [t["function"]["name"] for t in (tools or [])]))
        step = script(messages)
        if tool_calls_out is None:      # asked what is left of a cut task: no tool
            return step if isinstance(step, str) else ""
        if isinstance(step, str):
            return step
        tool_calls_out.extend(step)
        return ""
    ai_module.AIService.complete = staticmethod(fake)
    STATE.talk_session = session
    try:
        return session.consult(), seen
    finally:
        ai_module.AIService.complete = real
        STATE.talk_session = None


def tools_text(messages):
    return "\n".join(m["content"] for m in messages if m.get("role") == "tool")


try:
    # 1. read, then act: the missing lot is found, not guessed; the acting call waits
    session = TalkSession()
    session.add_user("lance le prochain lot de loquivox")

    def chain(messages):
        t = tools_text(messages)
        if "launched" in t:
            return "C'est lancé."
        if "13" not in t:
            return [call("find_lot", project="loquivox")]
        return [call("launch_lot", project="loquivox", lot=13, user_doubt="vague",
                     spoken_action="lancer le lot treize de Loquivox")]

    answer, seen = drive(chain, session)
    assert "13" in tools_text(seen[1][0]), "the second round never saw the first real result"
    assert all("mcp_fx_launch_lot" in names for _m, names in seen), "tools were removed in a round"
    assert "lancer le lot treize de Loquivox" in answer and "?" in answer, answer
    assert "launch_lot" not in answer and "=" not in answer, answer
    assert "launched" not in answer and "lancé" not in answer.lower(), answer
    print("✓ two calls chained in one delegation; the lot is read, the question can be said")

    # 2. the yes runs that exact action by itself, once, whatever the model calls next
    session.add_assistant(answer)
    session.add_user("oui")
    answer, seen = drive(
        lambda m: "C'est lancé." if "did NOT run" in tools_text(m)
        else [call("launch_lot", project="loquivox", lot=14)], session)
    first = seen[0][0][-1]
    assert first["role"] == "user" and "launched lot 13 of loquivox" in first["content"], first
    assert "launched lot 14" not in tools_text(seen[1][0]) and answer == "C'est lancé."
    print("✓ the code runs the frozen action after the yes, and a second call does not run")

    # 2b. a no is acknowledged without a model call; a clear request asks nothing
    session.add_user("lance le lot 15")
    drive(lambda m: [call("launch_lot", project="loquivox", lot=15, user_doubt="vague")], session)
    session.add_assistant("Tu es d'accord ?")
    session.add_user("non")
    answer, seen = drive(lambda m: "never called", session)
    assert answer and not seen and answer != "never called", (answer, seen)
    session.add_user("lance le lot 16")
    answer, seen = drive(lambda m: "C'est lancé." if tools_text(m)
                         else [call("launch_lot", project="loquivox", lot=16)], session)
    assert "launched lot 16" in tools_text(seen[1][0]) and answer == "C'est lancé."
    session.add_user("merci")       # the next request must know it was done (it ran it again)
    _answer, seen = drive(lambda m: "De rien.", session)
    known = seen[0][0][1]["content"]
    assert '"lot": 13' in known and '"lot": 16' in known and '"lot": 15' not in known, known
    print("✓ a no is said, a clear request runs without a question")

    # 3. a failed call is never "done", whatever the model says
    session = TalkSession()
    session.add_user("fais broken")
    answer, _s = drive(lambda m: "C'est fait !" if "ÉCHEC" in tools_text(m)
                       else [call("broken", what="x")], session)
    assert "failed" in answer and "broken" in answer and "fait" not in answer.lower(), answer
    print("✓ what is said after a failed call is the failure")

    # 4. bounded in rounds, tools kept to the end
    session = TalkSession()
    session.add_user("boucle")
    config_module.CFG = config_module.CFG.__class__(
        **{**config_module.CFG.__dict__, "AGENT_MAX_TURNS": 4})
    answer, seen = drive(lambda m: [call("find_lot", project="x")], session)
    rounds = [n for m, n in seen if m[0]["content"] != LEFT_PROMPT]
    assert len(rounds) == 4 and all(rounds), len(rounds)
    assert answer and "13" not in answer
    print("✓ the loop stops at its bound with the tools still on the table")

    # 4b. bound hit right after a call that worked: the action happened, say so
    session = TalkSession()
    session.add_user("lance")
    config_module.CFG = config_module.CFG.__class__(
        **{**config_module.CFG.__dict__, "AGENT_MAX_TURNS": 1})
    answer, _s = drive(lambda m: "open the lot" if m[0]["content"] == LEFT_PROMPT
                       else [call("find_lot", project="x")], session)
    assert "find lot" in answer.lower() and "open the lot" in answer, answer
    assert "Done:" in answer or "Fait :" in answer, answer
    print("✓ the bound after a done call does not say nothing was done")

    # 4c. the words written before a tool call are said at once, once, marker-free
    config_module.CFG = config_module.CFG.__class__(
        **{**config_module.CFG.__dict__, "AGENT_MAX_TURNS": 4})
    session = TalkSession()
    session.add_user("où en est le lot ?")
    spoken, order = [], []
    fake_real = ai_module.AIService.complete

    def lead_in(messages, on_delta=None, tools=None, tool_calls_out=None, **kw):
        if not tools_text(messages):
            tool_calls_out.extend([call("find_lot", project="x")])
            return "Je regarde. [[WRITE]]"
        order.append(list(spoken))     # what was already said when round 2 started
        return "Le lot 13 est prêt."
    ai_module.AIService.complete = staticmethod(lead_in)
    try:
        reply = session._answer(None, spoken.append)
    finally:
        ai_module.AIService.complete = fake_real
    assert spoken == ["Je regarde."], spoken
    assert order == [["Je regarde."]], (order, "the lead-in waited for the tools")
    assert reply.text == "Le lot 13 est prêt." and not reply.done, reply
    print("✓ a lead-in before tool calls is said first, not again, without the marker")

    # 4e. a lead-in the user cut in on stops the loop: no more reads, nothing kept
    session = TalkSession()
    session.add_user("où en est le lot ?")
    rounds = []

    def chatty(messages, on_delta=None, tools=None, tool_calls_out=None, **kw):
        rounds.append(1)
        tool_calls_out.extend([call("find_lot", project="x")])
        return f"Je regarde {len(rounds)}."
    ai_module.AIService.complete = staticmethod(chatty)
    try:
        reply = session._answer(None, lambda t: False)
    finally:
        ai_module.AIService.complete = fake_real
    assert reply is None and len(rounds) == 1, (reply, rounds)
    assert all("Je regarde" not in (t["content"] or "") for t in session.turns), session.turns
    print("✓ a cut lead-in stops the loop and is not kept in the turns")

    # 5. the loop names no provider or model
    src = (ROOT / "src/loquivox/services/talk.py").read_text()
    body = src[src.index("def _with_tools"):src.index("def consult")]
    assert not any(w in body.lower() for w in ("groq", "openai", "anthropic", "claude", "gpt")), "provider named"
    print("✓ the loop names no provider")
finally:
    ai_module.AIService.complete = real
    config_module.CFG = cfg
    mcp_tools.stop()
