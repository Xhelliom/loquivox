"""
The companion cursor's physics (no screen needed): arrival, orientation, change of
goal; then what needs none either: unknown position and stop.

    python tests/test_companion_cursor.py
"""
from __future__ import annotations

import _hermetic  # noqa: F401  (must precede any loquivox import)

import math
import sys
import threading
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from loquivox.ui import companion_cursor as cc

FRAME = 1 / 60


def fly(m: cc.Motion, seconds: float = 2.0, frame: float = FRAME):
    """Every frame until arrival (or ``seconds``)."""
    path = [m]
    while not path[-1].done and len(path) * frame < seconds:
        path.append(cc.advance(path[-1], frame))
    return path


def test_from_the_bubble() -> None:
    """The trial: off by default, hidden over the bubble, and the bubble's gaze."""
    from loquivox.config import Config
    from loquivox.ui import companion_bubble as cb
    assert not Config().COMPANION_CURSOR_FROM_BUBBLE
    r = cb.DROP / 2
    assert cc.clear_of(0, r) == 0 and cc.clear_of(r + 5, r) == 0, "over the bubble: not drawn"
    assert cc.clear_of(r + cc.SHOWN_PAST, r) == 1 and 0 < cc.clear_of(r + 18, r) < 1
    assert cb.gaze_toward((100, 100), (100, 100), r) == (0, 0)
    x, y = cb.gaze_toward((100, 100), (-500, 100), r)
    assert abs(x + 1) < 1e-9 and abs(y) < 1e-9, (x, y)
    assert cb.home() is None, "no bubble: the cursor comes and goes as before"
    cb.look_at((0, 0))              # and nobody to tell


def test_arrival() -> None:
    for goal in ((31, 20), (400, 300), (-1500, 40), (3000, 1800)):
        for frame in (1 / 144, FRAME, 0.05):
            path = fly(cc.aim(cc.Motion.at((0, 0)), goal), frame=frame)
            end = path[-1]
            assert end.done and (end.x, end.y) == goal, end
            assert len(path) * frame <= cc.MAX_TRAVEL + 2 * frame, (goal, len(path) * frame)
            # no bounce: the last stretch only closes in, and the final snap is tiny
            left = [math.dist((m.x, m.y), goal) for m in path]
            tail = left[len(left) // 2:]
            assert all(b <= a + 0.5 for a, b in zip(tail, tail[1:])), (goal, frame, tail)
            assert left[-2] < 5, (goal, frame, left[-2])


def test_speed_up_then_brake() -> None:
    path = fly(cc.aim(cc.Motion.at((0, 0)), (900, 0)), frame=1 / 120)
    speed = [math.hypot(m.vx, m.vy) for m in path[:-1]]
    peak = speed.index(max(speed))
    assert 3 < peak < len(speed) - 3, (peak, len(speed))
    assert speed[1] < 0.25 * speed[peak] and speed[-1] < 0.25 * speed[peak], speed
    assert max(abs(m.y) for m in path) > 15, "the path should bulge"


def test_orientation() -> None:
    path = fly(cc.aim(cc.Motion.at((0, 0)), (900, 0)), frame=1 / 120)
    assert path[0].heading == cc.REST and path[-1].heading == cc.REST
    mid = path[len(path) // 3]
    course = math.atan2(mid.vy, mid.vx)
    assert abs(cc._wrap(mid.heading - course)) < 0.6, (mid.heading, course)
    # it lags behind: not on the course at the first frames
    assert abs(cc._wrap(path[1].heading - cc.REST)) < 0.4, path[1].heading
    # upright before the last pixels, not snapped there at arrival
    assert abs(cc._wrap(path[-2].heading - cc.REST)) < 0.25, path[-2].heading
    for a, b in zip(path, path[1:]):
        assert abs(cc._wrap(b.heading - a.heading)) < 0.9, "heading jumped"


def test_change_of_goal() -> None:
    m = cc.aim(cc.Motion.at((0, 0)), (900, 0))
    for _ in range(8):
        m = cc.advance(m, FRAME)
    before = (m.x, m.y, m.vx, m.vy, m.heading)
    n = cc.aim(m, (100, 600))
    assert (n.x, n.y, n.vx, n.vy, n.heading) == before, "position and speed carry over"
    assert math.dist(n.chased(), m.chased()) < 1e-6, "the pull must not jump"
    after = cc.advance(n, 1 / 480)
    assert math.hypot(after.vx - m.vx, after.vy - m.vy) < 400, "bends, does not cut"
    path = fly(n)
    assert path[-1].done and (path[-1].x, path[-1].y) == (100, 600)
    top = max(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(path, path[1:]))
    assert top < 150, top
    # aimed again after arrival: starts from the target, at rest
    again = cc.aim(path[-1], (500, 500))
    assert not again.done and again.chased() == (100, 600)


def test_reduced_motion() -> None:
    path = fly(cc.aim(cc.Motion.at((0, 0)), (600, 200), plain=True))
    assert all(m.heading == cc.REST for m in path)
    assert all(abs(m.y - m.x / 3) < 1e-6 for m in path), "straight"
    assert len(path) * FRAME < 0.2 and path[-1].done


def test_pure_and_press() -> None:
    m = cc.aim(cc.Motion.at((0, 0)), (300, 300))
    assert cc.advance(m, FRAME) == cc.advance(m, FRAME) and m.t == 0.0
    assert cc.press_depth(0, False) == 0 and cc.press_depth(cc.PRESS, False) == 1
    assert cc.press_depth(cc.DOUBLE_GAP + cc.PRESS, True) == 1


def test_unknown_and_stop() -> None:
    cursor = cc.CompanionCursor()
    run = []
    cursor._on_main = run.append          # no main loop here: queued, run by hand
    for position in (None, (float("nan"), 3), ("x", 1)):
        handle = cursor.act(position, "click", on_posed=lambda: (_ for _ in ()).throw(AssertionError))
        run.pop()()
        assert handle.wait(0.1) == "absent", (position, handle.outcome)
        assert cursor._win is None and cursor._timer == 0
    posed = []
    handle = cursor.act((10, 10), on_posed=lambda: posed.append(1))
    waited = []
    thread = threading.Thread(target=lambda: waited.append(handle.wait(5)))
    thread.start()
    began = time.monotonic()
    cursor.stop()
    thread.join()
    assert waited == ["stopped"] and time.monotonic() - began < 0.05
    for fn in run:                        # the queued start must now be ignored
        fn()
    assert not posed and cursor._win is None
    first = cursor.act((10, 10))
    cursor.act((20, 20))
    assert first.outcome == "stopped"


def test_only_the_desktop_plugin_calls_it() -> None:
    users = [p.name for p in SRC.rglob("*.py")
             if p.name != "companion_cursor.py" and "companion_cursor" in p.read_text()]
    assert users == ["desktop.py"], users


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
