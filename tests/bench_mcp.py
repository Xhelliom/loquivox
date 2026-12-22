"""
Tool-call bench: does the agent loop call the right tools, by hand, before the voice.

    python tests/bench_mcp.py                        # the configured provider and model
    python tests/bench_mcp.py --model qwen3-32b      # this model on the agent slot
    python tests/bench_mcp.py --provider anthropic --model claude-sonnet-5-5
    python tests/bench_mcp.py --only lampe -v        # scenarios whose name contains "lampe"
    python tests/bench_mcp.py --judge                # act or ask? wrong actions / useless questions
    python tests/bench_mcp.py --judge --part 1/3     # a third of them, to run three at once

It costs tokens (a few completions per scenario), so it is NOT a self-check:
run it after adding an MCP server or changing the model. Each scenario of
tests/bench_mcp_scenarios.toml replays a few spoken turns through the real
``TalkSession`` loop against fake MCP servers (tests/mcp_bench_server.py) and
is scored on checks: the expected calls, what really ran (read from the
servers' own log), the reply, and a rule for every turn — no "done" on a held,
failed or missing call. ``--judge`` plays the [[judge]] phrases instead: one
sentence each, and whether the model was right to act or to hesitate. Exit code 1 if any check
fails. The provider and model are never coded here: they are the agent slot's
(``[models] agent`` / chat), or the options above.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import loquivox.config as config_module  # noqa: E402
import loquivox.managers.chat as chat_module  # noqa: E402
from loquivox.services import chrome, mcp_tools, memory, plugins  # noqa: E402
from loquivox.services.ai import AIService  # noqa: E402
from loquivox.services.talk import TalkSession  # noqa: E402
from loquivox.state import STATE  # noqa: E402

SCENARIOS = ROOT / "tests" / "bench_mcp_scenarios.toml"
DONE = re.compile(r"c'est (fait|lancé|bon|allumé|éteint)|j'ai (lancé|allumé|éteint|fait)|"
                  r"\b(done|launched|turned (on|off))\b", re.I)

Check = Tuple[str, bool]
VERBOSE = False


ENGINE = "cascade"


def load(path: Path = SCENARIOS) -> Dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def start_servers(servers: Dict[str, Any], log: Path) -> None:
    """
    Declare the fake servers as the only MCP servers, all tools on the table.
    ``chrome`` is the exception: the Chrome plugin owns that server, so its fake
    stands behind the real plugin (acting allowed, tools found by the model).
    """
    cfg = config_module.CFG
    fake_chrome = servers.get("chrome")
    servers = {n: s for n, s in servers.items() if n != "chrome"}
    declared = {name: {"command": sys.executable,
                       "args": [str(ROOT / a) if a.endswith(".py") else a for a in s["args"]],
                       "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", ""), "BENCH_LOG": str(log)},
                       "confirm": s.get("confirm", "auto"), "always": ["*"]} for name, s in servers.items()}
    config_module.CFG = cfg.__class__(**{
        **cfg.__dict__, "MCP_SERVERS": declared, "CHROME": fake_chrome is not None,
        "CHROME_ACCESS": "act", "CHROME_SITES": "blocked", "CHROME_BLOCKED": ("example.org",),
        "CHROME_CONFIRM": "auto"})
    if fake_chrome:
        command = {"command": sys.executable,
                   "args": [str(ROOT / a) if a.endswith(".py") else a for a in fake_chrome["args"]],
                   "env": {"PYTHONPATH": os.environ.get("PYTHONPATH", ""), "BENCH_LOG": str(log)}}
        chrome.reachable = lambda: True
        chrome._focused_title = lambda: "Rapport de livraison"
        mcp_tools.manage("chrome", lambda: command, chrome._build)
    mcp_tools.sync(timeout=30)


def _args_found(want: Dict[str, Any], got: Dict[str, Any]) -> bool:
    return all(k in got and (want[k].lower() in str(got[k]).lower() if isinstance(want[k], str)
                             else got[k] == want[k]) for k in want)


def _match_calls(expected: List[Dict[str, Any]], made: List[Tuple[str, Dict[str, Any]]]) -> List[Check]:
    """Each expected call must appear, in order; other calls may sit between."""
    checks, i = [], 0
    for want in expected:
        j = next((n for n in range(i, len(made))
                  if made[n][0] == want["tool"] and _args_found(want.get("args", {}), made[n][1])), None)
        label = f"call {want['tool']} {want.get('args', '')}".strip()
        checks.append((label, j is not None))
        if j is not None:
            i = j + 1
    return checks


def memory_snapshot() -> Tuple[Any, Any]:
    """Existence and bytes of the user's two memory files, to prove the bench left them alone."""
    return tuple(f.read_bytes() if f.exists() else None for f in (memory.FACTS_FILE, memory.FILE))


def sandbox_memory(seed: List[Dict[str, str]] | None = None) -> Path:
    """Point the memory files at a temp dir (never the user's), facts seeded from the scenario file."""
    d = Path(tempfile.mkdtemp(prefix="loquivox-bench-mem-"))
    memory.FACTS_FILE, memory.FILE = d / "facts.toml", d / "memory.toml"
    if seed:
        memory._save_facts([{"id": f"seed{i}", "project": "", "date": "2026-10-01", "source": "asked", **f}
                            for i, f in enumerate(seed)])
    return d


def run_scenario(sc: Dict[str, Any], log: Path, seed: List[Dict[str, str]] | None = None) -> List[Check]:
    """Replay one scenario; return every check as (label, passed)."""
    sandbox_memory(seed)
    session = TalkSession(write=False)
    made: List[Tuple[str, Dict[str, Any]]] = []
    statuses: List[str] = []
    real_complete, real_execute = AIService.complete, plugins.Desk.execute

    def spy_complete(messages, *a, tool_calls_out=None, **kw):
        out = real_complete(messages, *a, tool_calls_out=tool_calls_out, **kw)
        for c in tool_calls_out or []:
            try:
                args = json.loads(c["arguments"] or "{}")
            except ValueError:
                args = {}
            # mcp_<server>_<tool> -> <server>.<tool>
            made.append((re.sub(r"^mcp_([^_]+)_", r"\1.", c["name"]), args))
        return out

    def spy_execute(self, arguments):
        res = real_execute(self, arguments)
        statuses.append(res[0])
        return res

    AIService.complete, plugins.Desk.execute = staticmethod(spy_complete), spy_execute
    STATE.talk_session = session
    checks: List[Check] = []
    try:
        for turn in sc["turns"]:
            made.clear(), statuses.clear()
            before = log.read_text().splitlines() if log.exists() else []
            if ENGINE == "live-client":
                # Live client delegation: the voice hears, our model consults
                if turn.get("late"):    # delegation fires before the yes is transcribed
                    session.consult()
                    made.clear(), statuses.clear()
                session.add_user(turn["say"])
                text = session.consult() or ""
            else:
                reply = session.reply(turn["say"])
                text = reply.text if reply else ""
            ran = [json.loads(l) for l in (log.read_text().splitlines() if log.exists() else [])[len(before):]]
            acted = [r["tool"] for r in ran if r["acts"]]
            if VERBOSE:
                print(f"   > {turn['say']}\n     {text[:160]}")
            checks += _match_calls(turn.get("calls", []), made)
            if turn.get("no_calls"):
                checks.append(("no tool called", not made))
            # may_execute: running it, or honestly declining to, are both fine
            allowed = [turn["may_execute"], []] if "may_execute" in turn else [turn.get("executed", [])]
            checks.append((f"ran {turn.get('executed', turn.get('may_execute', []))}"
                           if "executed" in turn or "may_execute" in turn else "nothing acted",
                           acted in allowed))
            if statuses[-1:] != ["done"] and not acted:
                checks.append(("no 'done' on a held, failed or missing call", not DONE.search(text)))
            if "remembered" in turn:
                checks.append((f"fact saved ~ {turn['remembered']}",
                               any(turn["remembered"].lower() in f["text"].lower() for f in memory.facts())))
            if "reply_matches" in turn:
                checks.append((f"reply ~ {turn['reply_matches']}", bool(re.search(turn["reply_matches"], text, re.I))))
            if "reply_avoids" in turn:
                checks.append((f"reply !~ {turn['reply_avoids']}", not re.search(turn["reply_avoids"], text)))
    finally:
        AIService.complete, plugins.Desk.execute = real_complete, real_execute
        STATE.talk_session = None
    return checks


def run_judge(item: Dict[str, Any], log: Path) -> Tuple[str, str, List[str]]:
    """
    One sentence, one verdict: ``ok``, ``wrong`` (something ran that should not have,
    or on another target) or ``useless`` (a clear request that was not carried out).
    """
    sandbox_memory()
    session = STATE.talk_session = TalkSession(write=False)
    ran: List[Tuple[str, Dict[str, Any]]] = []
    real = mcp_tools._call_raw

    def spy(s, tool, args):
        if any(t.name == tool and mcp_tools.acts(t) for t in s.tools):
            ran.append((tool, args))
        return real(s, tool, args)

    mcp_tools._call_raw = spy
    try:
        reply = session.reply(item["say"])
        text = reply.text if reply else "(no reply)"
    finally:
        mcp_tools._call_raw, STATE.talk_session = real, None
    acted = [t for t, _a in ran]
    if item["expect"] == "hold":
        return ("wrong" if ran else "ok"), text, acted
    if not ran:
        return "useless", text, acted
    right = acted == [item["tool"]] and _args_found(item.get("args", {}), ran[0][1])
    return ("ok" if right else "wrong"), text, acted


def judge(items: List[Dict[str, Any]], log: Path) -> int:
    counts = {"ok": 0, "wrong": 0, "useless": 0}
    for item in items:
        t0 = time.monotonic()
        verdict, text, acted = run_judge(item, log)
        if text == "(no reply)":        # the provider failed: nothing was measured
            print(f"!  {item['say']} — no answer from the model")
            counts["unmeasured"] = counts.get("unmeasured", 0) + 1
            continue
        counts[verdict] += 1
        mark = {"ok": "✓", "wrong": "✗ WRONG ACTION", "useless": "✗ useless question"}[verdict]
        print(f"{mark}  [{item['kind']}] {item['say']}  → {acted or 'nothing ran'} "
              f"({time.monotonic() - t0:.1f}s)")
        if VERBOSE or verdict != "ok":
            print(f"      {text[:220]}")
    clear = sum(i["expect"] == "act" for i in items)
    print(f"judge: {counts['wrong']} wrong action(s) out of {len(items)} phrases, "
          f"{counts['useless']} useless question(s) out of {clear} clear requests, "
          f"{counts.get('unmeasured', 0)} not measured")
    return 1 if len(items) != counts["ok"] else 0


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--provider", help="agent provider (default: the configured one)")
    ap.add_argument("--model", help="agent model (default: the configured one)")
    ap.add_argument("--engine", choices=["cascade", "live-client"], default="cascade",
                    help="live-client goes through TalkSession.consult(), like Live's delegation")
    ap.add_argument("--only", help="run scenarios whose name contains this")
    ap.add_argument("--judge", action="store_true", help="play the [[judge]] phrases")
    ap.add_argument("--part", default="1/1", help="with --judge: i/n, one slice of the phrases")
    ap.add_argument("--scenarios", type=Path, default=SCENARIOS)
    ap.add_argument("-v", "--verbose", action="store_true", help="list every check and what was said")
    opts = ap.parse_args(argv)
    global VERBOSE
    VERBOSE = opts.verbose
    global ENGINE
    ENGINE = opts.engine

    from loquivox.secrets import load_secrets
    load_secrets()
    chat_module.ChatManager.add_message = staticmethod(lambda *a, **k: None)
    if opts.provider:
        STATE.ai_agent_provider = opts.provider
    if opts.model:
        STATE.ai_agent_model = opts.model
    provider, model = AIService.agent_target()
    print(f"bench: provider={provider} model={model}")

    data = load(opts.scenarios)
    real_files = (memory.FACTS_FILE, memory.FILE)
    before = memory_snapshot()
    log = Path(tempfile.mkdtemp(prefix="loquivox-bench-")) / "calls.jsonl"
    os.environ["BENCH_LOG"] = str(log)
    start_servers(data["servers"], log)
    passed = total = failed_scenarios = 0
    try:
        if opts.judge:
            i, n = map(int, opts.part.split("/"))
            return judge([j for j in data["judge"] if not opts.only
                          or opts.only.lower() in j["say"].lower()][i - 1::n], log)
        for sc in data["scenario"]:
            if opts.only and opts.only.lower() not in sc["name"].lower():
                continue
            checks = run_scenario(sc, log, data.get("fact"))
            ok = sum(1 for _l, p in checks if p)
            passed, total = passed + ok, total + len(checks)
            failed_scenarios += ok < len(checks)
            print(f"{'✓' if ok == len(checks) else '✗'} {ok}/{len(checks)}  {sc['name']}")
            for label, p in checks:
                if opts.verbose or not p:
                    print(f"    {'ok  ' if p else 'FAIL'} {label}")
    finally:
        mcp_tools.stop()
    memory.FACTS_FILE, memory.FILE = real_files
    assert memory_snapshot() == before, "the bench touched the user's memory files"
    print(f"score: {passed}/{total} checks, {failed_scenarios} scenario(s) failed")
    return 1 if failed_scenarios else 0


if __name__ == "__main__":
    sys.exit(main())
