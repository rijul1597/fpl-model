"""Self-test for the weekly teams file. Run: python tests/test_teams.py"""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fplmodel import teams  # noqa: E402

# Club A has the five best defenders, so only three of them can be picked.
rows = []
def add(pos, team, value, price=5.0):
    rows.append({"id": len(rows) + 1, "pos": pos, "team": team, "price": price,
                 "app_model": value, "fpl_ep_next": 1.0})
for k in range(2):
    add("GKP", f"G{k}", 5 - k)
for k in range(5):
    add("DEF", "A", 9 - k / 10)
for k in range(5):
    add("DEF", f"D{k}", 2 + k / 10)
for k in range(6):
    add("MID", f"M{k}", 6 + k / 10, price=5 + k)
for k in range(4):
    add("FWD", f"F{k}", 3 + k)
d = pd.DataFrame(rows)
t = teams.pick(d, "app_model")
got = d.set_index("id").loc[[p[0] for p in t["xi"]]]
assert len(got) == 11 and got["pos"].value_counts().to_dict() == {"MID": 5, "DEF": 3, "FWD": 2, "GKP": 1}
assert (got["team"] == "A").sum() == 3
assert t["captain"] == 3, "the highest prediction is captain"
assert t["xi"][0][0] == 1, "the goalkeeper comes first"

# All equal: a legal team still comes out, and it is the more expensive one.
tie = d.set_index("id").loc[[p[0] for p in teams.pick(d, "fpl_ep_next")["xi"]]]
for pos, (low, high) in teams.FORMATION.items():
    assert low <= (tie["pos"] == pos).sum() <= high
assert tie["team"].value_counts().max() <= 3
assert set(d[d["pos"] == "MID"].nlargest(5, "price")["id"]) <= set(tie.index)

week = teams.gameweek(d, {"team": [{"element": 7, "points": 9, "position": 2}, {"element": 1, "points": 6, "position": 1}]})
assert week["best"] == [[1, 6], [7, 9]]
assert "best" not in teams.gameweek(d)
doc = {"format": 1, "gameweeks": {"11": week, "9": week}}
assert json.loads(teams.dumps(doc)) == doc and list(json.loads(teams.dumps(doc))["gameweeks"]) == ["9", "11"]
print("teams self-test passed")
