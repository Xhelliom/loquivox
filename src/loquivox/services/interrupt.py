"""
"Stop what you are doing", said by whoever can tell: a key, the bubble, the voice.

A plugin that drives something for a while subscribes; the places that see the
user (the talk loops, the bubble, the grabbed keyboard) report to here. Nothing
in here names a plugin, and with no subscriber it all does nothing.

``subscribe(fn)``: ``fn("stop", why)`` halts now; ``fn("turn", "")`` is a new
request from the user; ``fn("spoke", "")`` says the user's voice was just heard.
A turn is written down after it is said, so it lifts a halt only if the user
spoke *after* that halt: every engine calls ``spoke()`` before its ``user_turn``.
"""
from __future__ import annotations

if __name__ == "__main__":
    import loquivox._selfcheck  # noqa: F401  (must precede the config)

from typing import Callable, List

from loquivox.services.consent import words

_subscribers: List[Callable[[str, str], None]] = []

#: one of these, alone or with the fillers below, is an order to halt
_HALT = frozenset("stop stoppe stoppez arrete arretez halte annule annulez cancel".split())
_AROUND = frozenset("ca toi tout tu vous non oh ok oui la maintenant suite de sil te plait svp "
                    "stp it that now please loquivox arrete".split())


def subscribe(fn: Callable[[str, str], None]) -> None:
    if fn not in _subscribers:
        _subscribers.append(fn)


def _emit(kind: str, why: str) -> None:
    for fn in list(_subscribers):
        try:
            fn(kind, why)
        except Exception as e:      # a subscriber must never break what reported
            print(f"⚠️  Interrupt: a subscriber failed: {e}")


def stop(why: str) -> None:
    """Halt whatever is being done. Safe from any thread, returns at once."""
    _emit("stop", why)


def spoke() -> None:
    """The user's voice, heard now: the end of an utterance, or its latest words."""
    _emit("spoke", "")


def is_halt(text: str) -> bool:
    """
    A SHORT utterance that only says to stop: « stop », « arrête ça ». A
    sentence that merely holds the word (« clique sur Stop ») is a request.
    """
    said = words(text.replace("-", " "))
    if not said or len(said) > 5:
        return False
    if all(w in _HALT | _AROUND for w in said) and any(w in _HALT for w in said):
        return True
    from loquivox.services.talk import user_said_stop   # lazy: talk imports us
    return user_said_stop(text)


def user_turn(text: str) -> None:
    """The user finished saying something."""
    if not _subscribers:
        return
    if is_halt(text):
        stop("voice")
    else:
        _emit("turn", "")


def partial(text: str) -> None:
    """Words still being said: only a halt matters, and it does not wait."""
    if _subscribers and is_halt(text):
        stop("voice")


if __name__ == "__main__":
    for said in ("stop", "Stop !", "Stop, stop.", "arrête", "Arrête-toi.", "non stop",
                 "arrête ça s'il te plaît", "tais-toi"):
        assert is_halt(said), said
    for said in ("clique sur Stop", "arrête la musique", "oui", "", "écris stop dans le titre"):
        assert not is_halt(said), said
    seen = []
    subscribe(lambda kind, why: seen.append((kind, why)))
    subscribe(lambda kind, why: 1 / 0)
    user_turn("ouvre un onglet")
    partial("ouvre")
    user_turn("stop")
    partial("arrête")
    assert seen == [("turn", ""), ("stop", "voice"), ("stop", "voice")], seen
    print("✓ interrupt OK")
