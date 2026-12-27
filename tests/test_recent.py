"""Self-test for recent minutes. Run: python tests/test_recent.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fplmodel import recent  # noqa: E402

fx = [{"event": 1, "finished": True}, {"event": 2, "finished": False, "finished_provisional": True},
      {"event": 3, "finished": False, "finished_provisional": True}, {"event": 3, "finished": False},
      {"event": None, "finished": False}]
assert recent.played(fx) == {1: True, 2: False}  # week 3 is still being played
calls = []


def get(g):
    calls.append(g)
    return [{"id": 7, "stats": {"starts": 1, "minutes": 90 * (g == 1) + 60 * (g == 2)}},
            {"id": 8, "stats": {"starts": 0, "minutes": 0}}]


s = recent.update(None, fx, get)
s = recent.update(s, fx, get)
assert calls == [1, 2, 2]  # a final week is fetched once
r = recent.summarise(s)
w = 0.5 ** (1 / recent.HALF_LIFE)
assert r["through_gw"] == 2 and abs(r["games"] - (1 + w)) < 1e-3
assert r["players"] == {"7": [round(1 + w, 3), round(60 + 90 * w, 1)]}
assert recent.summarise({"gameweeks": {}}) is None
print("recent ok")
