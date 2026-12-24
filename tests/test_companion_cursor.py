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


GOALS = ((40, 0), (31, 20), (-60, 25), (400, 300), (-300, 300), (0, -700), (-1500, 40), (3000, 1800))
HEADINGS = [cc.REST + k * math.pi / 4 for k in range(8)] + [0.3, -2.9]


def slip(m: cc.Motion) -> float:
    """How far the nose is from the way it is going, in degrees."""
    return abs(math.degrees(cc._wrap(math.atan2(m.vy, m.vx) - m.heading)))


def cruising(m: cc.Motion) -> bool:
    """Neither turning on the spot to leave, nor in the last pixels of the landing."""
    return (not m.pivoting and not m.done and math.dist((m.x, m.y), m.goal) > 6
            and math.hypot(m.vx, m.vy) > 5)


def trips(arms=(cc.ARM, 0.0)):
    for goal in GOALS:
        for heading in HEADINGS:
            for arm in arms:
                yield goal, heading, cc.aim(cc.Motion.at((0, 0), heading), goal, arm=arm)


def test_arrival() -> None:
    """On the target whatever the heading, without going past it, in time."""
    for goal, heading, start in trips():
        for frame in (1 / 144, FRAME, 0.05):
            path = fly(start, frame=frame)
            end = path[-1]
            assert end.done and (end.x, end.y) == goal and end.vx == end.vy == 0, end
            assert 0.35 < end.t < 0.9 and len(path) * frame < 0.9 + 2 * frame, (goal, heading, end.t)
            if frame == 0.05:
                continue
            assert math.dist((path[-2].x, path[-2].y), goal) < 1, (goal, heading, "it snaps there")
            left = [math.dist((m.x, m.y), goal) for m in path]
            tail = left[len(left) * 2 // 3:]
            assert all(b <= a + 1e-6 for a, b in zip(tail, tail[1:])), (goal, heading, tail)
            nose = (math.cos(end.heading), math.sin(end.heading))
            past = max((m.x - goal[0]) * nose[0] + (m.y - goal[1]) * nose[1] for m in path[len(path) // 2:])
            assert past < 0.5, (goal, heading, past, "went past the target")


def test_it_goes_where_its_nose_points() -> None:
    for goal, heading, start in trips(arms=(cc.ARM, 0.0, 28.0)):
        for m in fly(start, frame=1 / 240):
            if cruising(m):
                assert slip(m) < 20, (goal, heading, start.arm, m.t, slip(m))


def test_it_turns_then_pushes() -> None:
    """A target behind: most of the turn is made before it has gone anywhere, and the rest
    in a curve, not a straight line."""
    path = fly(cc.aim(cc.Motion.at((0, 0), 0.0), (-900, 0)), frame=1 / 240)
    turned = next(m for m in path if abs(cc._wrap(m.heading)) > math.radians(90))
    assert math.hypot(turned.x, turned.y) < 45, (turned.x, turned.y)
    assert turned.t > 0.06, "the turn must be seen"
    for a, b in zip(path, path[1:]):
        assert abs(cc._wrap(b.heading - a.heading)) < 0.16, "heading jumped"
    aside = fly(cc.aim(cc.Motion.at((0, 0), 0.0), (0, 700)), frame=1 / 240)
    assert max(m.x for m in aside) > 60, "a target abeam is reached in a curve"
    ahead = fly(cc.aim(cc.Motion.at((0, 0), 0.0), (700, 0)))
    assert max(abs(m.y) for m in ahead) < 1 and not any(m.pivoting for m in ahead)


def test_momentum() -> None:
    path = fly(cc.aim(cc.Motion.at((0, 0), 0.0), (900, 0)), frame=1 / 240)
    speed = [math.hypot(m.vx, m.vy) for m in path]
    peak = speed.index(max(speed))
    assert 0.25 < peak / len(speed) < 0.6, (peak, len(speed))
    assert all(b >= a - 1e-6 for a, b in zip(speed[:peak], speed[1:peak + 1])), "one push"
    assert all(b <= a + 1e-6 for a, b in zip(speed[peak:], speed[peak + 1:])), "one long braking"
    assert speed[-2] < 0.02 * speed[peak], "it lands softly"


def test_it_keeps_its_heading() -> None:
    """Nothing turns it upright: the next trip leaves from the heading it landed with."""
    m = cc.Motion.at((0, 0))
    for goal in ((600, 100), (650, 600), (100, 700)):
        landed = fly(cc.aim(m, goal))[-1]
        before = fly(cc.aim(m, goal), frame=1 / 480)[-2]
        assert abs(cc._wrap(landed.heading - before.heading)) < 0.02, "turned on landing"
        assert abs(cc._wrap(landed.heading - cc.REST)) > 0.2
        assert cc.advance(landed, 1.0) == landed
        m = cc.aim(landed, (goal[0] - 200, goal[1] - 50))
        assert m.heading == landed.heading and (m.x, m.y) == goal
        m = landed


def test_change_of_goal() -> None:
    """At any moment of any flight, wherever the new target is, nothing jumps."""
    tiny = 1e-5
    for goal, heading, start in trips():
        whole = fly(start, frame=1 / 480)[-1].t
        for share in (0.02, 0.08, 0.15, 0.25, 0.4, 0.6, 0.8, 0.95):
            m = cc.advance(start, share * whole)
            for new in ((100, 600), (-800, -200), (m.x + 5, m.y), goal):
                n = cc.aim(m, new, arm=start.arm)
                assert (n.x, n.y, n.vx, n.vy, n.heading) == (m.x, m.y, m.vx, m.vy, m.heading)
                on, off = cc.advance(m, tiny), cc.advance(n, tiny)
                where = (goal, heading, share, new)
                assert math.dist((on.x, on.y), (off.x, off.y)) < 0.01, where
                assert math.dist((on.vx, on.vy), (off.vx, off.vy)) < 12, (where, on, off)
                assert abs(cc._wrap(on.heading - off.heading)) < 1e-3, where
                assert abs(on.spin - off.spin) < 0.5, (where, on.spin, off.spin)
                end = fly(n)[-1]
                assert end.done and (end.x, end.y) == new and end.t < 0.9, (where, end)


def test_diverted_it_still_follows_its_nose() -> None:
    m = cc.Motion.at((0, 0), 0.0)
    for new in ((100, 600), (-800, -200), (900, 500), (300, 0)):
        for t in (0.15, 0.25, 0.35):
            path = fly(cc.aim(cc.advance(cc.aim(m, (1200, 0)), t), new), frame=1 / 240)
            assert all(slip(p) < 20 for p in path if cruising(p)), (new, t, max(map(slip, filter(cruising, path))))
            left = [math.dist((p.x, p.y), new) for p in path]
            assert left.index(min(left)) >= len(left) - 2, (new, t, "went over it")


def test_it_stays_on_the_screen() -> None:
    """Near an edge the curve flattens; elsewhere it is what it would have been."""
    screen = (0, 0, 1920, 1080)
    for start, goal in (((1300, 700), (1917, 2)), ((1917, 1077), (1917, 2)), ((2, 2), (600, 3)), ((900, 5), (40, 1))):
        for heading in HEADINGS:
            path = fly(cc.aim(cc.Motion.at(start, heading), goal, within=screen), frame=1 / 240)
            assert (path[-1].x, path[-1].y) == goal and path[-1].t < 0.9
            for m in path:                     # its nose, turning on the spot, may show past the edge
                assert -30 < m.x < 1950 and -30 < m.y < 1110, (start, goal, heading, m)
    free = cc.aim(cc.Motion.at((900, 500), 0.0), (300, 500))
    assert free == cc.aim(cc.Motion.at((900, 500), 0.0), (300, 500), within=screen)


def test_reduced_motion() -> None:
    path = fly(cc.aim(cc.Motion.at((0, 0)), (600, 200), plain=True))
    assert all(m.heading == cc.REST for m in path)
    assert all(abs(m.y - m.x / 3) < 1e-6 for m in path), "straight"
    assert len(path) * FRAME < 0.2 and path[-1].done
    turned = fly(cc.aim(cc.Motion.at((0, 0), 1.0), (600, 200), plain=True))
    assert all(m.heading == 1.0 and cc.lean(m) == 0 for m in turned), "it only slides"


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
             if p.name != "companion_cursor.py" and "CompanionCursor(" in p.read_text()]
    assert users == ["desktop.py"], users


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
