"""
Where the time of a desktop order goes, for ``bench_desktop.py --profile``.

The stages are wrapped around the plugin from outside, so the same file measures
any version of it. Time is EXCLUSIVE: a stage inside another one counts for the
inner one only, except inside « vérification », which keeps all of its own (its
reading of the screen and its completion are the price of checking).

``FakeCursor`` stands for the companion's cursor, which the bench cannot draw
(no GTK loop): it takes the time of the real flight (``companion_cursor``'s own
motion) and lets the plugin look for the window as it does for real.
"""
from __future__ import annotations

import contextlib
import threading
import time
from types import SimpleNamespace as NS
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

#: in the order of a gesture
STAGES = ("modèle", "vérification", "lecture AT-SPI", "pilote", "recherche fenêtre", "curseur",
          "images", "niri", "attentes", "autre")


class Profile:
    """Seconds and calls per stage."""

    def __init__(self) -> None:
        self.seconds: Dict[str, float] = {}
        self.calls: Dict[str, int] = {}
        #: one stack for all threads: the plugin's calls are one after the other
        #: (the search of a window runs on a thread its caller waits for)
        self._stack: List[List[Any]] = []       # [stage, sticky, since]
        self._lock = threading.Lock()

    @contextlib.contextmanager
    def stage(self, name: str, sticky: bool = False) -> Iterator[None]:
        with self._lock:
            if self._stack and self._stack[-1][1]:
                name = None                     # inside a sticky stage: its own time
            else:
                now = time.monotonic()
                if self._stack:
                    self._add(self._stack[-1][0], now - self._stack[-1][2])
                self._stack.append([name, sticky, now])
                self.calls[name] = self.calls.get(name, 0) + 1
        try:
            yield
        finally:
            if name is not None:
                with self._lock:
                    now = time.monotonic()
                    done, _sticky, since = self._stack.pop()
                    self._add(done, now - since)
                    if self._stack:
                        self._stack[-1][2] = now

    def _add(self, name: str, seconds: float) -> None:
        self.seconds[name] = self.seconds.get(name, 0.0) + seconds

    def wrapped(self, fn: Callable[..., Any], name: Any, sticky: bool = False) -> Callable[..., Any]:
        def run(*a: Any, **k: Any) -> Any:
            with self.stage(name(*a, **k) if callable(name) else name, sticky):
                return fn(*a, **k)
        return run

    def closed(self, total: float) -> Tuple[Dict[str, float], Dict[str, int]]:
        """The stages of a run of ``total`` seconds; what no stage holds is « autre »."""
        seconds = dict(self.seconds)
        seconds["autre"] = max(0.0, total - sum(seconds.values()))
        return {k: round(v, 3) for k, v in seconds.items()}, dict(self.calls)


@contextlib.contextmanager
def measured(profile: Profile) -> Iterator[None]:
    """The plugin with its stages timed."""
    from loquivox.services import desktop, desktop_eyes
    from loquivox.services.ai import AIService

    # a niri call made while the window is searched belongs to the search
    wraps: List[Tuple[Any, str, Any, bool]] = [
        (desktop, "probe", "lecture AT-SPI", False),
        (desktop, "niri", "niri", False),
        (desktop, "window_origin", "recherche fenêtre", True),
        (desktop.Driver, "__init__", "pilote", False),
        (desktop.Driver, "call", "pilote", False),
        (desktop.Pilot, "_show", "curseur", False),
        (desktop.Pilot, "_announce", "curseur", False),
        (desktop.Pilot, "unverified", "vérification", True),
        (desktop_eyes, "capture", "images", False),
        (desktop_eyes, "ask", "images", False),
    ]
    kept = [(owner, attr, owner.__dict__[attr]) for owner, attr, _n, _s in wraps]
    for owner, attr, name, sticky in wraps:
        setattr(owner, attr, profile.wrapped(getattr(owner, attr), name, sticky))
    complete, clock = AIService.__dict__["complete"], desktop.time
    AIService.complete = staticmethod(profile.wrapped(AIService.complete, "modèle"))
    desktop.time = NS(monotonic=time.monotonic, sleep=profile.wrapped(time.sleep, "attentes"))
    try:
        yield
    finally:
        for owner, attr, fn in kept:
            setattr(owner, attr, fn)
        AIService.complete, desktop.time = complete, clock


class FakeCursor:
    """The time the real cursor takes, and nothing drawn."""

    def __init__(self) -> None:
        self.at: Optional[Tuple[float, float]] = None

    def act(self, position: Tuple[float, float], gesture: str = "click", text: str = "", hold: float = 0.0) -> Any:
        from loquivox.ui import companion_cursor as cc
        start = self.at or (position[0] - cc.ENTRY[0], position[1] - cc.ENTRY[1])
        motion, seconds = cc.aim(cc.Motion.at(start), position), 0.0
        while not motion.done:
            motion, seconds = cc.advance(motion, 1 / 60), seconds + 1 / 60
        self.at = position

        def wait(timeout: float = 2.0) -> str:
            time.sleep(seconds + cc.PRESS)
            return "posed"
        return NS(wait=wait)

    def rest(self, text: str = "", keep: float = 0.0) -> None:
        pass

    def finish(self, linger: float = 0.0) -> None:
        pass

    def erase(self, timeout: float = 1.0) -> bool:
        return True

    def stop(self) -> None:
        pass
