"""Extra files for the app: what was predicted against what happened, and how each plan changed.

Nothing here feeds the model, the grades or the solver.

data/results.json              every graded gameweek's frozen prediction beside the actual result
data/plans/history/<team>.json one entry per distinct plan, oldest first
"""

import datetime as dt
import json

import pandas as pd

RESULT_FIELDS = ["predicted", "points", "minutes", "games", "status"]
KEEP_DAYS = 60  # plan history older than this is dropped so the file stays small


def gameweek_results(snapshot: pd.DataFrame, live: list[dict]) -> dict[str, list]:
    """{player id: [predicted, points, minutes, games, status before the deadline]}"""
    actual = {e["id"]: e for e in live}
    out = {}
    for r in snapshot.itertuples():
        e = actual.get(r.id)
        if e is None:
            continue
        out[str(r.id)] = [round(float(r.app_model), 2), e["stats"]["total_points"], e["stats"]["minutes"],
                          len(e.get("explain", [])), str(r.status)]
    return out


def add_results(doc: dict | None, gw: int, frozen_at: str, snapshot: pd.DataFrame, live: list[dict]) -> dict:
    doc = doc or {"format": 1, "fields": RESULT_FIELDS, "gameweeks": {}, "positions": {}}
    doc["gameweeks"][str(gw)] = {"frozen_at": frozen_at, "players": gameweek_results(snapshot, live)}
    doc["gameweeks"] = dict(sorted(doc["gameweeks"].items(), key=lambda kv: int(kv[0])))
    doc["positions"].update({str(r.id): r.pos for r in snapshot.itertuples()})
    return doc


def dumps_results(doc: dict) -> str:
    """Compact, but with one gameweek per line so the git diffs stay readable."""
    c = {"separators": (",", ":")}
    weeks = ",\n".join(f'"{g}":{json.dumps(v, **c)}' for g, v in doc["gameweeks"].items())
    return (f'{{"format":{doc["format"]},"fields":{json.dumps(doc["fields"], **c)},\n'
            f'"positions":{json.dumps(doc["positions"], **c)},\n"gameweeks":{{\n{weeks}\n}}}}\n')


def _entry(plan: dict, players: pd.DataFrame | None) -> dict:
    """`players` is indexed by id with optional `price`, `status` and `news` columns."""
    w = plan["weeks"][0]
    ins, outs = w["transfers_in"], w["transfers_out"]
    bought = {p["id"] for p in ins}
    squad = {p["id"]: p for p in [*w["lineup"], *w["bench"], *outs, *ins]}

    def describe(p: dict) -> dict:
        d = {"id": p["id"], "name": p["name"], "xp": p["xp"]}
        if players is not None and p["id"] in players.index:
            row = players.loc[p["id"]]
            d.update({k: row[k].item() if hasattr(row[k], "item") else row[k]
                      for k in ("price", "status", "news") if k in players.columns})
        if p["id"] in bought:
            d["new"] = True
        return d

    return {
        "gw": plan["next_gw"],
        "first_solved": plan["solved_at"],
        "last_solved": plan["solved_at"],
        "solves": 1,
        "chip": w["chip"],
        "out": [p["id"] for p in outs],
        "in": [p["id"] for p in ins],
        "captain": w.get("captain_id"),
        "vice": w.get("vice_captain_id"),
        "squad": [describe(p) for p in squad.values()],
    }


def _decision(e: dict) -> tuple:
    return e["gw"], e["chip"], sorted(e["out"]), sorted(e["in"]), e["captain"], e["vice"]


def add_plan(doc: dict | None, plan: dict, players: pd.DataFrame | None = None) -> dict:
    """Record a new plan. The same decision again updates when it was last seen and `latest`, the
    squad's numbers at that point, so the next change is compared with the solve just before it."""
    doc = doc or {"format": 1, "team_id": plan["team_id"], "entries": []}
    new = _entry(plan, players)
    last = doc["entries"][-1] if doc["entries"] else None
    if last and _decision(last) == _decision(new):
        if last["last_solved"] != new["last_solved"]:
            last["last_solved"] = new["last_solved"]
            last["solves"] += 1
            last["latest"] = new["squad"]
    else:
        doc["entries"].append(new)
    cutoff = dt.datetime.fromisoformat(plan["solved_at"].replace("Z", "+00:00")) - dt.timedelta(days=KEEP_DAYS)
    doc["entries"] = [e for e in doc["entries"]
                      if dt.datetime.fromisoformat(e["last_solved"].replace("Z", "+00:00")) >= cutoff]
    return doc


def dumps_history(doc: dict) -> str:
    c = {"separators": (",", ":"), "ensure_ascii": False}
    rows = ",\n".join(json.dumps(e, **c) for e in doc["entries"])
    return f'{{"format":{doc["format"]},"team_id":{doc["team_id"]},"entries":[\n{rows}\n]}}\n'
