"""
Imported by a module's self-check, before anything that reads the config: it
runs on defaults, never the machine's config (echo_guard, MCP servers, memory
rules…). ``Path.home()`` is read at import time, so HOME/XDG move here.

    if __name__ == "__main__":
        import loquivox._selfcheck  # noqa: F401
"""
import os
import tempfile

_home = tempfile.TemporaryDirectory(prefix="loquivox-selfcheck-")
os.environ.update(HOME=_home.name, XDG_CONFIG_HOME=f"{_home.name}/.config",
                  XDG_STATE_HOME=f"{_home.name}/.local/state",
                  XDG_DATA_HOME=f"{_home.name}/.local/share",
                  XDG_CACHE_HOME=f"{_home.name}/.cache")
os.environ.pop("LOQUIVOX_LOG_FILE", None)
