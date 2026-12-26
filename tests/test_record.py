"""Self-test for the app's results and plan history files. Run: python tests/test_record.py"""

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fplmodel import record  # noqa: E402

snap = pd.DataFrame({"id": [1, 2, 3], "pos": ["GKP", "MID", "FWD"], "status": ["a", "i", "a"],
                     "app_model": [3.456, 0.0, 9.0]})
live = [{"id": 1, "stats": {"total_points": 6, "minutes": 90}, "explain": [{}]},
        {"id": 2, "stats": {"total_points": 0, "minutes": 0}, "explain": []}]  # player 3 has left the game
doc = record.add_results(None, 11, "t", snap, live)
doc = record.add_results(doc, 9, "t", snap, live)
assert list(doc["gameweeks"]) == ["9", "11"]
assert doc["gameweeks"]["11"]["players"] == {"1": [3.46, 6, 90, 1, "a"], "2": [0.0, 0, 0, 0, "i"]}
assert json.loads(record.dumps_results(doc)) == doc


def plan(at, captain=1, gw=17, chip=None):
    def p(i):
        return {"id": i, "name": f"P{i}", "pos": "MID", "team": "AAA", "xp": 4.0}
    return {"team_id": 5, "next_gw": gw, "solved_at": at, "weeks": [{
        "chip": chip, "transfers_out": [p(3)], "transfers_in": [p(2)], "captain_id": captain,
        "vice_captain_id": 2, "lineup": [p(1), p(2)], "bench": []}]}


info = pd.DataFrame({"id": [1, 2], "price": [10.1, 5.0], "status": ["a", "d"], "news": ["", "Knock"]}).set_index("id")
h = record.add_plan(None, plan("2026-12-20T00:00:00Z"), info)
h = record.add_plan(h, plan("2026-12-20T12:00:00Z"), info)  # same decision
assert len(h["entries"]) == 1 and h["entries"][0]["solves"] == 2
assert h["entries"][0]["first_solved"] < h["entries"][0]["last_solved"]
again = record.dumps_history(record.add_plan(json.loads(record.dumps_history(h)), plan("2026-12-20T12:00:00Z"), info))
assert again == record.dumps_history(h), "recording the same solve twice must change nothing"
assert h["entries"][0]["latest"] == h["entries"][0]["squad"]
squad = {p["id"]: p for p in h["entries"][0]["squad"]}
assert squad[2] == {"id": 2, "name": "P2", "xp": 4.0, "price": 5.0, "status": "d", "news": "Knock", "new": True}
assert squad[3] == {"id": 3, "name": "P3", "xp": 4.0}, "unknown details are left out, not guessed"
h = record.add_plan(h, plan("2026-12-21T00:00:00Z", captain=2), info)
h = record.add_plan(h, plan("2026-12-22T00:00:00Z", captain=2, gw=18), info)
assert [e["gw"] for e in h["entries"]] == [17, 17, 18]
h = record.add_plan(h, plan("2027-03-01T00:00:00Z", gw=28), info)
assert len(h["entries"]) == 1, "old plans are dropped"
print("record self-test passed")
