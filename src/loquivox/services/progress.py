"""
"I am doing this", said by the code that is doing it, while a task runs.

Anything long calls ``step(phrase)`` at the moment it really acts; an engine
that can speak mid-task polls its session's ``Narrator`` and hands ``due()`` to
the voice. Nothing is queued: only the latest step is kept, so a sentence the
voice had no room for is replaced, or dropped with the task.

A phrase is built by code, in the present tense (« J'ouvre Fichiers »): never a
model's account of the task, never a tool's name, a path or what was typed, and
never that something is done. Nothing in here names a plugin.
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

import threading
import time
from typing import Callable, Optional, Union

from loquivox.services import interrupt

#: a task over in less says nothing but its result
FIRST_AFTER = 4.0
#: then at most one sentence in this long
EVERY = 9.0
#: a step the voice could not say for this long is no longer « now »
STALE = 12.0


class Narrator:
    """The latest step of one task, and whether it is time to say it."""

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._lock = threading.Lock()
        self.started = now()
        self._not_before = self.started + FIRST_AFTER
        self._step = ""
        self._at = 0.0
        self._said = ""
        self.closed = False

    def step(self, phrase: str) -> None:
        with self._lock:
            self._step, self._at = phrase, self._now()

    def hush(self) -> None:
        """The user spoke, or halted: what was about to be said is not."""
        with self._lock:
            self._step = ""
            self._not_before = max(self._not_before, self._now() + EVERY)

    def close(self) -> None:
        with self._lock:
            self.closed, self._step = True, ""

    def due(self) -> Optional[str]:
        """The sentence to say now, handed over once; None when there is none."""
        with self._lock:
            now = self._now()
            if self.closed or not self._step or now < self._not_before:
                return None
            if now - self._at > STALE or self._step == self._said:
                return None
            self._said, self._step = self._step, ""
            self._not_before = now + EVERY
            return self._said


#: the narrator of the one task running; ``step`` reaches it from any thread
_current: Optional[Narrator] = None


def bind(narrator: Optional[Narrator]) -> None:
    global _current
    _current = narrator


def step(phrase: Union[str, Callable[[], str]]) -> None:
    """
    Say what is being done right now. A callable is only run when somebody
    listens. Never raises and never waits: the action does not depend on it.
    """
    narrator = _current
    if narrator is None:
        return
    try:
        text = phrase() if callable(phrase) else phrase
        if text:
            narrator.step(text)
    except Exception as e:
        print(f"⚠️  Progress: a step could not be worded ({type(e).__name__})")


def _on_interrupt(kind: str, _why: str) -> None:
    if kind == "stop" and _current is not None:
        _current.hush()


interrupt.subscribe(_on_interrupt)


if __name__ == "__main__":
    clock = [0.0]
    n = Narrator(lambda: clock[0])
    bind(n)
    step("a")
    assert n.due() is None, "said before the task was long"
    clock[0] = FIRST_AFTER
    assert n.due() == "a" and n.due() is None
    step("b")
    clock[0] += EVERY - 1
    assert n.due() is None, "too close to the last sentence"
    clock[0] += 1
    assert n.due() == "b"
    clock[0] += EVERY
    step("b")
    assert n.due() is None, "the same sentence twice"
    step("c")
    clock[0] += STALE + 1
    assert n.due() is None, "a stale step was said"
    step("d")
    interrupt.stop("key")
    assert n.due() is None, "a halt did not silence it"
    n.close()
    step(lambda: 1 / 0)
    step("e")
    assert n.due() is None
    bind(None)
    step("f")
    print("✓ progress OK")
