"""The team each forecast would have picked every gameweek, for the app. Nothing here feeds the model.

data/teams.json, per gameweek:
  model, fpl   the eleven with the highest total prediction by the app's model and by FPL's own
               forecast (ep_next), from the same snapshot frozen before the deadline
  scout        the official FPL Scout's eleven for the week, from the article premierleague.com
               publishes a day or two before the deadline, with this model's predictions for them
  best         FPL's official Team of the Week, chosen after the matches (graded weeks only)

Both forecasts follow the same rules: one goalkeeper, a legal formation, at most three players from
a club, and the captain's prediction counted twice. No budget and no bench. Equal totals go to the
more expensive eleven, because ep_next has one decimal and often ties.
"""

import json

import highspy
import numpy as np
import pandas as pd

SOURCES = {"model": "app_model", "fpl": "fpl_ep_next"}
FORMATION = {"GKP": (1, 1), "DEF": (3, 5), "MID": (2, 5), "FWD": (1, 3)}
TIE = 1e-5  # far below the 0.001 the predictions are rounded to, even times a whole team's price


def pick(snapshot: pd.DataFrame, source: str) -> dict:
    """{"xi": [[player id, prediction, price], ...], "captain": player id}, goalkeeper first."""
    d = snapshot.reset_index(drop=True)
    n = len(d)
    value = d[source].to_numpy(float)
    worth = value + TIE * d["price"].to_numpy(float)
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("mip_rel_gap", 0.0)
    h.setOptionValue("mip_abs_gap", 0.0)
    for i in range(2 * n):  # first n: in the eleven; last n: captain
        h.addVar(0, 1)
        h.changeColIntegrality(i, highspy.HighsVarType.kInteger)
        h.changeColCost(i, -worth[i % n])

    def row(low, high, idx, coef=None):
        idx = np.array(list(idx), dtype=np.int32)
        h.addRow(low, high, len(idx), idx, np.ones(len(idx)) if coef is None else np.array(coef, dtype=float))

    row(11, 11, range(n))
    row(1, 1, range(n, 2 * n))
    for i in range(n):
        row(-1, 0, [i, n + i], [-1, 1])  # the captain must be in the eleven
    for pos, (low, high) in FORMATION.items():
        row(low, high, np.flatnonzero(d["pos"] == pos))
    for team in d["team"].unique():
        row(0, 3, np.flatnonzero(d["team"] == team))
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        raise RuntimeError(f"no team found for {source}")
    x = np.array(h.getSolution().col_value)
    order = {p: i for i, p in enumerate(FORMATION)}
    chosen = sorted(np.flatnonzero(x[:n] > 0.5), key=lambda i: (order[d["pos"][i]], -value[i], d["id"][i]))
    return {"xi": [[int(d["id"][i]), round(float(value[i]), 2), float(d["price"][i])] for i in chosen],
            "captain": int(d["id"][int(np.argmax(x[n:]))])}


def scout_pick(snapshot: pd.DataFrame, ids: list[int], captain: int | None, article: dict) -> dict:
    """The Scout's eleven in the same shape as pick()."""
    d = snapshot.set_index("id")
    return {"xi": [[i, round(float(d.at[i, "app_model"]), 2), float(d.at[i, "price"])] for i in ids],
            "captain": captain, "article": article["id"], "published": article["date"]}


def gameweek(snapshot: pd.DataFrame, dream: dict | None = None, scout: dict | None = None) -> dict:
    out = {name: pick(snapshot, source) for name, source in SOURCES.items()}
    if scout:
        out["scout"] = scout
    if dream:
        out["best"] = [[p["element"], p["points"]] for p in sorted(dream["team"], key=lambda p: p["position"])]
    return out


def dumps(doc: dict) -> str:
    """Compact, one gameweek per line."""
    weeks = ",\n".join(f'"{g}":{json.dumps(v, separators=(",", ":"))}'
                       for g, v in sorted(doc["gameweeks"].items(), key=lambda kv: int(kv[0])))
    return f'{{"format":1,"gameweeks":{{\n{weeks}\n}}}}\n'
