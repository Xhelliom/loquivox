"""
The user's Chrome, as a plugin: read the pages open in it and, when allowed, act.

The browser side is Google's ``chrome-devtools-mcp`` (pinned, run through
``npx``), owned by this module (``mcp_tools.manage``): **its tools are never
given to a model**. What a model sees is the short explicit list below, so a
tool the server adds or renames changes nothing here.

- reading (always): ``chrome_tabs``, ``chrome_read`` (the page's *text*, from
  its accessibility tree: the whole document, not what fits on screen);
- acting (``[chrome] access = "act"`` only, each through ``consent.guarded``):
  ``chrome_show``, ``chrome_open``, ``chrome_go``, ``chrome_click``,
  ``chrome_fill``, ``chrome_key``. No JavaScript, screenshot, network or console.

**Sites.** A tab the settings exclude does not exist: it is not listed, not
read (nor is an excluded frame inside a permitted page), and no tool takes it.
The filter is ours, on the addresses the server reports, checked at each call.
The server's own ``--blockedUrlPattern`` / ``--allowedUrlPattern`` are not used:
they block the network of the *user's* browsing while we are connected.

**Chrome closed** is one clear sentence, found by looking for the debugging port
before calling: nothing connects at start (Chrome asks the user's permission at
each new connection, so the first call is when it asks).
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import loquivox.config as config_module
from loquivox.i18n import _, N_
from loquivox.services import consent, mcp_tools
from loquivox.services.plugins import FAILED, Plugin, register

#: the chrome-devtools-mcp release this was written and tried against
VERSION = "1.17.0"
SERVER = "chrome"
#: characters of page text per call (about 4k tokens); the rest is the next part
PART = 16000
MAX_TABS = 60

CLOSED = ("Chrome is closed, or remote debugging is not turned on: the user turns it on in "
          "Chrome at chrome://inspect/#remote-debugging.")
REFUSED_BY_CHROME = ("Chrome did not accept the connection: the permission it asks on screen "
                     "was refused or not answered.")
NO_TAB = "No such tab. Call chrome_tabs to see the tabs you can use."
READ_AGAIN = "The page has changed or was not read. Call chrome_read on that tab, then try again."
ACTING_OFF = "Acting in Chrome is turned off in the settings: it is read only."

#: the last thing Chrome answered, for the Settings card: "" (nothing yet), "ok", "refused"
_last = ""
#: tab id → (session, address, {element uid: (role, name, link address)}) as last read:
#: only what was read in this conversation can be acted on
_seen: Dict[int, Tuple[Any, str, Dict[str, Tuple[str, str, str]]]] = {}


class ChromeError(RuntimeError):
    """A reason the model may be told as it is (it quotes nothing from a page)."""


# --- which sites exist --------------------------------------------------------

def _host_port(entry: str) -> Tuple[str, Optional[int]]:
    """``(host, port)`` of an address or of a list entry; ("", None) if it has none."""
    entry = entry.strip().lower()
    try:
        parts = urlsplit(entry if "://" in entry else "//" + entry)
        host, port = (parts.hostname or "").rstrip("."), parts.port
        if host.startswith("*."):
            host = host[2:]
        if host and ":" not in host:
            host = host.encode("idna").decode()
    except (ValueError, UnicodeError):
        return "", None
    return ("" if "*" in host else host), port


def _matches(host: str, port: int, entries: Tuple[str, ...]) -> bool:
    for entry in entries:
        h, p = _host_port(entry)
        if h and (p is None or p == port) and (host == h or host.endswith("." + h)):
            return True
    return False


def _unreadable(entries: Tuple[str, ...]) -> List[str]:
    return [e for e in entries if not _host_port(e)[0]]


def site_allowed(url: str) -> bool:
    """
    Whether a page at ``url`` exists for us. Web pages only (no file:, chrome:,
    extension…). An entry names a host and its subdomains, with an optional port.
    """
    cfg = config_module.CFG
    if url.startswith("blob:"):
        url = url[5:]
    try:
        parts = urlsplit(url)
        scheme, port = parts.scheme.lower(), parts.port
    except ValueError:
        return False
    if scheme not in ("http", "https"):
        return False
    host, _port = _host_port(url)
    if not host:
        return False
    port = port or (443 if scheme == "https" else 80)
    if cfg.CHROME_SITES == "blocked":
        if _unreadable(cfg.CHROME_BLOCKED):
            return False        # which site was meant is unknown: show none
        return not _matches(host, port, cfg.CHROME_BLOCKED)
    return _matches(host, port, cfg.CHROME_ALLOWED)


def _short(url: str) -> str:
    """An address without its query and fragment, where session tokens live."""
    return url.split("?", 1)[0].split("#", 1)[0][:200]


# --- the connection -----------------------------------------------------------

def profile_dir() -> Path:
    custom = config_module.CFG.CHROME_USER_DATA_DIR
    if custom:
        return Path(custom).expanduser()
    base = os.environ.get("CHROME_CONFIG_HOME") or os.environ.get("XDG_CONFIG_HOME")
    return Path(base or Path.home() / ".config") / "google-chrome"


def reachable() -> bool:
    """Whether Chrome is up with remote debugging on. Silent: no permission is asked."""
    try:
        port = int((profile_dir() / "DevToolsActivePort").read_text().split()[0])
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except (OSError, ValueError, IndexError):
        return False


def declare() -> Optional[Dict[str, Any]]:
    """The server's table for ``mcp_tools``, None while the plugin is off."""
    cfg = config_module.CFG
    if not cfg.CHROME:
        return None
    args = ["-y", f"chrome-devtools-mcp@{VERSION}", "--autoConnect",
            "--no-usage-statistics", "--no-performance-crux", "--experimentalStructuredContent",
            "--no-javascript-evaluation", "--no-file-navigations", "--no-category-emulation",
            "--no-category-performance", "--no-category-network", "--no-category-memory"]
    if cfg.CHROME_ACCESS != "act":
        args.append("--no-category-input")
    if cfg.CHROME_USER_DATA_DIR:
        args.append(f"--userDataDir={profile_dir()}")
    return {"command": "npx", "args": args,
            "env": {"CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS": "1",
                    "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"},
            "connect_timeout": 120,     # the first npx run downloads it
            "description": "Read the pages open in the user's Chrome browser (their tabs, to "
                           "summarise or look something up)"
                           + (", and act in them" if cfg.CHROME_ACCESS == "act" else "")}


def _server(tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """Call one tool of the server, its structured answer; ChromeError with a sayable reason."""
    global _last
    if not reachable():
        raise ChromeError(CLOSED)
    try:
        result = mcp_tools.request(SERVER, tool, args)
    except RuntimeError as e:
        print(f"⚠️  Chrome {tool}: {type(e.__cause__ or e).__name__}")
        _last = "refused"
        raise ChromeError(REFUSED_BY_CHROME) from e
    data = result.structured_content or {}
    if result.is_error:
        why = str(data.get("errorMessage") or "")
        if "connect" in why.lower():
            _last = "refused"
            raise ChromeError(REFUSED_BY_CHROME)
        if "dialog" in why.lower():
            raise ChromeError("A dialog is open in that tab: the user has to close it first.")
        if "page" in why.lower():
            raise ChromeError(NO_TAB)
        raise ChromeError("Chrome could not do it. Read the page again before retrying.")
    _last = "ok"
    return data


def _tabs() -> List[Dict[str, Any]]:
    """The tabs that exist for us."""
    return [p for p in _server("list_pages", {}).get("pages", [])
            if site_allowed(str(p.get("url", "")))]


def _tab(tab: Any, tabs: List[Dict[str, Any]]) -> Dict[str, Any]:
    found = next((p for p in tabs if str(p.get("id")) == str(tab).strip()), None)
    if found is None:       # an excluded tab and a missing one read the same
        raise ChromeError(NO_TAB)
    return found


def _focused_title() -> str:
    """The page title of the Chrome window the user is looking at, "" if it is not Chrome."""
    try:
        from loquivox.platform import get_screenshot
        title, app = get_screenshot().focused_window_info()
    except Exception:       # no such answer on this session
        return ""
    if "chrom" not in app.lower():
        return ""
    for suffix in (" - Google Chrome", " - Chromium"):
        title = title.removesuffix(suffix)
    return " ".join(title.split())


def _on_screen(tabs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The tab in front of the user, when its title says which one it is."""
    front = _focused_title()
    if not front:
        return None

    def same(page: Dict[str, Any]) -> bool:
        title = " ".join(str(page.get("title", "")).split())
        return title == front or (title.endswith("...") and front.startswith(title[:-3]))

    found = [p for p in tabs if same(p)]
    return found[0] if len(found) == 1 else None


def _listing(tabs: List[Dict[str, Any]]) -> str:
    front = _on_screen(tabs)
    lines = [f"tab {p['id']}: {' '.join(str(p.get('title', '')).split())} — {_short(p['url'])}"
             + (" (the one on screen)" if p is front else "") for p in tabs[:MAX_TABS]]
    if len(tabs) > MAX_TABS:
        lines.append(f"… and {len(tabs) - MAX_TABS} more tabs")
    return "\n".join(lines) or "No tab is available."


# --- a page as text -----------------------------------------------------------

_FIELDS = {"textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "slider",
           "spinbutton"}
_BUTTONS = {"button", "menuitem", "menuitemcheckbox", "menuitemradio", "tab", "option",
            "treeitem", "DisclosureTriangle"}


def page_text(root: Dict[str, Any], uids: bool) -> Tuple[str, Dict[str, Tuple[str, str, str]]]:
    """
    ``(text, elements)`` of a snapshot tree: headings, text, links, controls.
    ``uids`` marks each control with the id the acting tools take. A frame of an
    excluded site is left out, content and controls alike.
    """
    lines: List[str] = []
    buf: List[str] = []
    elements: Dict[str, Tuple[str, str, str]] = {}

    def flush() -> None:
        text = " ".join("".join(buf).split())
        if text:
            lines.append(text)
        buf.clear()

    def inline(text: str) -> None:
        # text runs that touch (bold, a link mid-sentence) stay on one line
        if buf and not (buf[-1][-1:].isspace() or text[:1].isspace() or text[:1] in ".,;:!?)»"):
            flush()
        buf.append(text)

    def mark(node: Dict[str, Any]) -> str:
        uid, role = str(node.get("id", "")), str(node.get("role", ""))
        elements[uid] = (role, str(node.get("name", "")), str(node.get("url", "")))
        return f" {{{uid}}}" if uids else ""

    def walk(node: Dict[str, Any], framed: bool = False) -> None:
        role, name = str(node.get("role", "")), str(node.get("name", ""))
        children = node.get("children") or []
        if role == "RootWebArea" and framed:
            url = str(node.get("url", ""))
            if not (url.startswith(("about:", "data:")) or site_allowed(url)):
                return
        framed = framed or role in ("Iframe", "IframePresentational")
        if role == "StaticText":
            inline(name)
        elif role == "link" and name:
            inline(name + mark(node))
        elif role == "heading" and name:
            flush()
            lines.append("#" * min(int(node.get("level") or 1), 6) + " " + name)
        elif role in _FIELDS:
            flush()
            value = node.get("value")
            state = " checked" if node.get("checked") is True else ""
            lines.append(f"[{role} “{name}”{state}"
                         + (f": {value}" if value not in (None, "") else "") + "]" + mark(node))
            if role == "combobox":
                for child in children:
                    walk(child, framed)
        elif role in _BUTTONS and name:
            flush()
            lines.append(f"[{role} “{name}”]" + mark(node))
        elif name and not children:
            flush()
            lines.append(f"[image: {name}]" if role in ("image", "img") else name)
        else:
            flush()
            for child in children:
                walk(child, framed)
            flush()

    walk(root)
    flush()
    return "\n".join(lines), elements


def parts(text: str, size: int = PART) -> List[str]:
    """``text`` cut into parts of at most ``size`` characters, on line ends when it can."""
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            line, rest = line[:size], line[size:]
            if cur:
                out.append(cur)
            out.append(line)
            cur, line = "", rest
        if len(cur) + len(line) > size:
            out.append(cur)
            cur = ""
        cur += line
    return out + [cur] if cur or not out else out


# --- the tools ----------------------------------------------------------------

def _read_tabs(args: Dict[str, Any]) -> str:
    return _listing(_tabs())


def _read(args: Dict[str, Any]) -> str:
    tabs = _tabs()
    wanted = str(args.get("tab") or "").strip()
    page = _tab(wanted, tabs) if wanted else _on_screen(tabs)
    if page is None:
        return ("Which tab is not clear: pick it from this list and call again, or ask the "
                "user.\n" + _listing(tabs))
    root = _server("take_snapshot", {"pageId": page["id"]}).get("snapshot") or {}
    url = str(root.get("url", ""))
    if not site_allowed(url):       # it moved between the list and the read
        raise ChromeError(NO_TAB)
    act = config_module.CFG.CHROME_ACCESS == "act"
    text, elements = page_text(root, uids=act)
    _seen[page["id"]] = (_session(), url, elements)
    cut = parts(text)
    try:
        number = min(max(int(args.get("part") or 1), 1), len(cut))
    except (TypeError, ValueError):
        number = 1
    head = f"tab {page['id']}: {root.get('name', '')} — {_short(url)}"
    if len(cut) > 1:
        head += f"\nPart {number} of {len(cut)}."
        if number < len(cut):
            head += (f" The page goes on: call chrome_read with part={number + 1} to read it "
                     "(a summary needs every part).")
    return f"{head}\n\n{cut[number - 1] or '(no text on this page)'}"


def _url(value: Any) -> str:
    url = str(value or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    if not site_allowed(url):
        raise ChromeError("That address is not one the settings let you open.")
    return url


def _session() -> Any:
    from loquivox.state import STATE    # lazy: the rules CLI runs without GTK
    return STATE.talk_session


def _read_here(number: int) -> Tuple[str, Dict[str, Tuple[str, str, str]]]:
    session, url, elements = _seen.get(number, (None, "", {}))
    return (url, elements) if session is _session() else ("", {})


def _element(args: Dict[str, Any], page: Dict[str, Any]) -> Tuple[str, Tuple[str, str, str]]:
    uid = str(args.get("element") or "").strip("{} ")
    url, elements = _read_here(page["id"])
    if url != page["url"] or uid not in elements:
        raise ChromeError(READ_AGAIN)
    return uid, elements[uid]


def _done(data: Dict[str, Any]) -> str:
    if str(data.get("message", "")).startswith("Unable"):
        return f"{FAILED}the page did not load."
    return "Done. Read the tab again (chrome_read) before saying what came of it."


def _prepare(name: str, args: Dict[str, Any]) -> Tuple[str, Callable[[], str]]:
    """
    Check an acting call against what is there now: ``(what it does, run)``.
    ``run`` checks again, since a yes may come well after the question.
    """
    if name == "chrome_open":
        url = _url(args.get("url"))
        return (_("open {url} in a new tab").format(url=_short(url)),
                lambda: _done(_server("new_page", {"url": url})))
    page = _tab(args.get("tab"), _tabs())
    number, before = page["id"], page["url"]
    site = _host_port(before)[0]

    def still() -> None:
        if _tab(number, _tabs())["url"] != before:
            raise ChromeError(READ_AGAIN)

    def run(tool: str, call: Dict[str, Any]) -> Callable[[], str]:
        def go() -> str:
            still()
            return _done(_server(tool, {"pageId": number, **call}))
        return go

    if name == "chrome_show":
        return (_("show the tab {site}").format(site=site),
                run("select_page", {"bringToFront": True}))
    if name == "chrome_go":
        url = _url(args.get("url"))
        return (_("load {url} in the tab {site}").format(url=_short(url), site=site),
                run("navigate_page", {"type": "url", "url": url,
                                      "handleBeforeUnload": "dismiss"}))  # keep a filled form
    if name == "chrome_key":
        key = str(args.get("key") or "")
        return (_("press {key} on {site}").format(key=key, site=site),
                run("press_key", {"key": key}))
    uid, info = _element(args, page)
    role, label, link = info
    if name == "chrome_click":
        if link.startswith(("http:", "https:", "file:")) and not site_allowed(link):
            raise ChromeError("That link leads to a site the settings exclude.")
        said = _("click “{name}” on {site}").format(name=label or role, site=site)
        act = run("click", {"uid": uid})
    else:
        value = str(args.get("value") or "")
        said = _("write “{text}” in “{name}” on {site}").format(
            text=value[:80], name=label or role, site=site)
        act = run("fill", {"uid": uid, "value": value})

    def checked() -> str:
        if _read_here(number)[1].get(uid) != info:
            raise ChromeError(READ_AGAIN)
        return act()

    return said, checked


def _frame(tool: str) -> Callable[[str], str]:
    def framed(result: str) -> str:
        frame = mcp_tools.FAILED_FRAME if result.startswith(FAILED) else mcp_tools.RESULT_FRAME
        # a page cannot close its own frame
        return frame.format(tool=tool, server="Chrome",
                            content=result.replace("</tool_result", "< /tool_result"))
    return framed


def _guard(tool: str, work: Callable[[], str]) -> str:
    """Run ``work``; whatever goes wrong is a FAILED sentence, journaled without content."""
    t0 = time.monotonic()
    try:
        if not config_module.CFG.CHROME:
            raise ChromeError("Chrome is turned off in the settings.")
        out = work()
    except ChromeError as e:
        out = f"{FAILED}{e}"
    except Exception as e:
        print(f"⚠️  Chrome {tool} failed: {type(e).__name__}")
        out = f"{FAILED}Chrome could not do it."
    print(f"🔧 Chrome {tool}: {'❌' if out.startswith(FAILED) else 'ok'} "
          f"({time.monotonic() - t0:.1f}s)")
    return out


def _acting(name: str) -> Callable[[Dict[str, Any]], str]:
    def run(args: Dict[str, Any]) -> str:
        call = {k: v for k, v in args.items() if k not in ("spoken_action", "user_doubt")}
        prepared: List[Tuple[str, Callable[[], str]]] = []

        def prepare() -> str:
            if config_module.CFG.CHROME_ACCESS != "act":
                raise ChromeError(ACTING_OFF)
            prepared.append(_prepare(name, call))
            return ""

        refused = _guard(name, prepare)     # nothing is asked about what cannot run
        if refused.startswith(FAILED):
            return refused
        said, go = prepared[0]

        def perform(_args: Dict[str, Any]) -> str:
            def work() -> str:
                if config_module.CFG.CHROME_ACCESS != "act":
                    raise ChromeError(ACTING_OFF)
                return go()
            return _guard(name, work)

        return consent.guarded(
            name, args, perform, policy=consent.policy_of(config_module.CFG.CHROME_CONFIRM),
            frame=_frame(name), where="Chrome", describe=said, group=SERVER,
            key=f"{name} {json.dumps(call, sort_keys=True, default=str)}")
    return run


_TAB = {"type": "integer", "description": "the tab's number, from chrome_tabs"}
_ELEMENT = {"type": "string", "description": "the id in {braces} beside the element in chrome_read"}

#: name → (description, properties, required). The whole of what a model is offered.
_READING = {
    "chrome_tabs": ("List the tabs open in the user's Chrome browser.", {}, []),
    "chrome_read": (
        "Read the text of a page open in the user's Chrome, whole page included, to summarise it "
        "or find something in it. Leave tab out for the page the user is looking at.",
        {"tab": _TAB, "part": {"type": "integer", "description": "for a long page: 2, 3…"}}, []),
}
_ACTING = {
    "chrome_show": ("Bring a Chrome tab to the front.", {"tab": _TAB}, ["tab"]),
    "chrome_open": ("Open an address in a new Chrome tab.", {"url": {"type": "string"}}, ["url"]),
    "chrome_go": ("Load an address in an existing Chrome tab.",
                  {"tab": _TAB, "url": {"type": "string"}}, ["tab", "url"]),
    "chrome_click": ("Click an element of a Chrome page. Read the page first.",
                     {"tab": _TAB, "element": _ELEMENT}, ["tab", "element"]),
    "chrome_fill": ("Write in a field (or pick an option of a list) of a Chrome page. Read the "
                    "page first.", {"tab": _TAB, "element": _ELEMENT, "value": {"type": "string"}},
                    ["tab", "element", "value"]),
    "chrome_key": ("Press a key in a Chrome page, e.g. Enter.",
                   {"tab": _TAB, "key": {"type": "string"}}, ["tab", "key"]),
}

_NOTES = {"chrome_tabs": N_("looking at the tabs"), "chrome_read": N_("reading the page")}


def _plugin(name: str, description: str, properties: Dict[str, Any], required: List[str],
            acting: bool) -> Plugin:
    params: Dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        params["required"] = required
    framed = _frame(name)

    def message(args: Dict[str, Any], result: str) -> Dict[str, str]:
        return {"role": "system",
                "content": str(result) if isinstance(result, consent.Notice) else framed(result)}

    def on() -> bool:
        cfg = config_module.CFG
        return (cfg.CHROME and mcp_tools.state_of(SERVER)[0] == "up"
                and (not acting or cfg.CHROME_ACCESS == "act"))

    reader = {"chrome_tabs": _read_tabs, "chrome_read": _read}.get(name)
    return Plugin(
        name=name, group=SERVER, deferred=True,
        description=description + (" " + consent.ACTS if acting else ""),
        parameters=consent.with_params(params) if acting else params,
        started="Working on it in Chrome: say in a few words that you are on it, and never "
                "claim it is done — the real outcome, or a question for the user, follows.",
        run=_acting(name) if acting else lambda args: _guard(name, lambda: reader(args)),
        message=message, enabled=on,
        note=lambda args: f"🌐 {_(_NOTES.get(name, N_('acting in Chrome')))}",
        result_note="🌐 Chrome",
    )


def _build(server: Any) -> None:
    """Register our tools once the server is up: only those whose means it lists."""
    listed = {t.name for t in server.tools}
    missing = {"list_pages", "take_snapshot"} - listed
    if missing:
        print(f"⚠️  Chrome: the server does not offer {', '.join(sorted(missing))}")
        return
    for name, spec in _READING.items():
        register(_plugin(name, *spec, acting=False))
    if config_module.CFG.CHROME_ACCESS == "act":
        for name, spec in _ACTING.items():
            register(_plugin(name, *spec, acting=True))


# --- Settings -----------------------------------------------------------------

def connection() -> str:
    """One line for the Settings card: where the connection stands."""
    cfg = config_module.CFG
    if not cfg.CHROME:
        return _("○ Off.")
    if cfg.CHROME_SITES == "blocked" and _unreadable(cfg.CHROME_BLOCKED):
        return _("⚠️ A blocked entry is not a site ({entry}): every page is hidden until it "
                 "is fixed.").format(entry=_unreadable(cfg.CHROME_BLOCKED)[0])
    state, error = mcp_tools.state_of(SERVER)
    if state == "failed":
        return _("❌ The Chrome server did not start: {error}").format(error=error)
    if state != "up":
        return _("… The Chrome server is starting (the first time, it is downloaded).")
    if not reachable():
        return _("⚠️ Chrome is closed, or remote debugging is not turned on.")
    if _last == "refused":
        return _("⚠️ Chrome did not accept the last connection: accept its permission prompt.")
    if _last == "ok":
        return _("✓ Connected to Chrome.")
    return _("✓ Chrome is ready: it asks your permission at the first reading.")


def _lines(view: Any) -> List[str]:
    buf = view.get_buffer()
    text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
    return [x for x in (p.strip() for p in text.replace(",", "\n").splitlines()) if x]


def _settings(dialog, vbox, labels) -> None:
    """The « Chrome » card, Settings → Tools → Chrome."""
    from gi.repository import GLib, Gtk

    cfg = config_module.CFG
    body = dialog._group(
        vbox, _("Chrome"),
        _("In chat mode, the companion reads the pages open in your Chrome and, if you let "
          "it, acts in them. It can reach every window of your Chrome profile, private ones "
          "included, but only the sites allowed below. Needs Node.js."))
    check = Gtk.CheckButton(label=_("Let the conversation use my Chrome"))
    check.set_active(bool(cfg.CHROME))
    dialog._field(body, _("Chrome access"), check, labels)
    state = Gtk.Label(xalign=0, wrap=True, selectable=True, max_width_chars=60)
    dialog._field(body, _("Connection"), state, labels)
    dialog._note(body, _(
        "To allow it: in Chrome (144 or later), open <tt>chrome://inspect/#remote-debugging</tt>, "
        "turn on remote debugging, then accept the prompt Chrome shows at the first reading."))

    access = Gtk.ComboBoxText()
    access.append("read", _("Read only"))
    access.append("act", _("Read and act (click, type, open pages)"))
    access.set_active_id(cfg.CHROME_ACCESS)
    dialog._field(body, _("It may"), access, labels)
    confirm = Gtk.ComboBoxText()
    for value, sentence in (("auto", N_("Only when in doubt")), ("always", N_("Before every action")),
                            ("never", N_("Never ask"))):
        confirm.append(value, _(sentence))
    confirm.set_active_id(consent.policy_of(cfg.CHROME_CONFIRM))
    dialog._field(body, _("Ask before acting in Chrome"), confirm, labels)

    sites = dialog._group(
        vbox, _("Sites"),
        _("One site per line, such as <tt>example.com</tt>: its subdomains go with it. An "
          "excluded page is neither read nor listed. Local files and Chrome's own pages are "
          "always excluded."))
    mode = Gtk.ComboBoxText()
    mode.append("blocked", _("All sites except the blocked ones"))
    mode.append("allowed", _("Only the allowed sites"))
    mode.set_active_id(cfg.CHROME_SITES)
    dialog._field(sites, _("Visible sites"), mode, labels)
    views = {}
    for key, label, values in (("blocked", N_("Blocked sites"), cfg.CHROME_BLOCKED),
                               ("allowed", N_("Allowed sites"), cfg.CHROME_ALLOWED)):
        view = Gtk.TextView(monospace=True, accepts_tab=False)
        view.get_buffer().set_text("\n".join(values))
        frame = Gtk.ScrolledWindow(min_content_height=80, shadow_type=Gtk.ShadowType.IN)
        frame.add(view)
        dialog._field(sites, _(label), frame, labels)
        views[key] = view

    def greyed(*_a) -> None:
        confirm.set_sensitive(access.get_active_id() == "act")
        views["blocked"].get_parent().set_sensitive(mode.get_active_id() == "blocked")
        views["allowed"].get_parent().set_sensitive(mode.get_active_id() == "allowed")

    access.connect("changed", greyed)
    mode.connect("changed", greyed)
    greyed()

    closed = False

    def refresh() -> bool:
        if not closed:
            state.set_text(connection())
        return not closed

    def _closed(_w) -> None:
        nonlocal closed
        closed = True

    body.connect("destroy", _closed)
    refresh()
    GLib.timeout_add_seconds(2, refresh)
    status = Gtk.Label()

    def _apply(_btn=None) -> None:
        from loquivox.config_io import ConfigWriteError, update_section

        wanted = {name: _lines(view) for name, view in views.items()}
        unread = [e for entries in wanted.values() for e in _unreadable(tuple(entries))]
        if unread:
            status.set_markup("<small>{}</small>".format(GLib.markup_escape_text(
                _("❌ Not a site: {entry}").format(entry=unread[0]))))
            return
        try:
            update_section("chrome", {
                "enabled": check.get_active(), "access": access.get_active_id(),
                "confirm": confirm.get_active_id(), "sites": mode.get_active_id(), **wanted})
        except ConfigWriteError as e:
            status.set_markup(f"<small>❌ {GLib.markup_escape_text(str(e))}</small>")
            return
        config_module.reload_config()
        threading.Thread(target=mcp_tools.sync, daemon=True, name="chrome-sync").start()
        status.set_markup(_("<small>✓ Saved.</small>"))

    dialog._actions(body, _apply, status)


mcp_tools.manage(SERVER, declare, _build)
# A card, no tool: not enabled, so no session ever offers it.
register(Plugin(name=SERVER, enabled=lambda: False, settings=_settings, tab="tools/chrome"))
mcp_tools.sync(0.0)     # start it if it is on, without waiting


if __name__ == "__main__":
    assert _host_port("https://WWW.Exemple.fr./a?b") == ("www.exemple.fr", None)
    assert _host_port("*.bank.com") == ("bank.com", None) and _host_port("localhost:8765")[1] == 8765
    assert _host_port("") == ("", None) and _host_port("a*b.com")[0] == ""
    assert site_allowed("https://example.com/x") and not site_allowed("file:///etc/passwd")
    assert not site_allowed("chrome://settings") and not site_allowed("about:blank")
    assert parts("a\nbb\nccc\n", 4) == ["a\n", "bb\n", "ccc\n"] and parts("") == [""]
    assert "".join(parts("x" * 25 + "\ny", 10)) == "x" * 25 + "\ny"
    print("✓ chrome: the site filter and the parts hold")
