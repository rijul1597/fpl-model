"""Weekly teams for the gameweeks played before predictions were being saved.

The model started saving predictions in gameweek 10. For the weeks before that, this rebuilds what
FPL's data looked like at each deadline from FPL's own match-by-match history, runs the unchanged
model on it, and sets its eleven beside the FPL Scout's. It is a replay, not a forecast: injuries
known at the time aren't in the history, so every player is treated as fit.

Usage: python -m fplmodel.replay
Writes data/teams-replay.json. Finished weeks don't change, so it only needs running once.
"""

import json
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import DATA, appmodel, fpl, history, scout, teams

PAST = history.SUM_COLS
FIRST_SAVED = 10  # from here on the pipeline's own saved predictions are used

# The opening article (17 August, article 4681112) shows a squad of 15 in a picture. Its text puts the
# three £4.0m players and Kusi-Asare on the bench, which leaves these eleven. It names no captain, so
# neither team gets one in gameweek 1.
OPENING = {"id": 4681112, "date": "2026-08-17T15:00:00Z", "players": [
    ("Antonin Kinsky", "Spurs", 4.5), ("Gabriel", "Arsenal", 8.0), ("Cristhian Mosquera", "Arsenal", 5.5),
    ("Harry Maguire", "Man Utd", 5.0), ("Bruno Fernandes", "Man Utd", 12.0), ("Bryan Mbeumo", "Man Utd", 8.0),
    ("Christos Tzolis", "Arsenal", 6.5), ("Pascal Gross", "Brighton", 5.5), ("Mamadou Sangare", "Brentford", 5.5),
    ("Erling Haaland", "Man City", 15.5), ("Joao Pedro", "Chelsea", 7.5)]}
SPELLING = {5: ("Mbuemo", "Mbeumo")}  # misspelt in the article
# The introduction doesn't mention a captain. Haaland's own entry calls the captaincy "straightforward".
CAPTAIN = {9: "Erling Haaland"}


def load(bootstrap: dict, fixtures: list) -> history.Season:
    """This season in the shape history.py rebuilds deadlines from. Last season's totals are round 0,
    because that is what FPL shows until the first gameweek is played."""
    positions = {t["id"]: t["singular_name_short"] for t in bootstrap["element_types"]}
    clubs = {t["id"]: t["name"] for t in bootstrap["teams"]}
    last = f'{int(bootstrap["events"][0]["deadline_time"][:4]) - 1}/'
    with ThreadPoolExecutor(6) as pool:
        summaries = list(pool.map(lambda e: fpl.get(f'element-summary/{e["id"]}/'), bootstrap["elements"]))
    rows = []
    for e, s in zip(bootstrap["elements"], summaries):
        who = {"element": e["id"], "name": e["second_name"], "team": clubs[e["team"]], "position": positions[e["element_type"]]}
        for h in s["history"]:
            rows.append({**who, "round": h["round"], "value": h["value"], **{c: float(h[c]) for c in PAST}})
        for h in s["history_past"]:
            if h["season_name"].startswith(last):
                rows.append({**who, "round": 0, "value": 0, **{c: float(h[c]) for c in PAST}})
    return history.Season(gws=pd.DataFrame(rows), fixtures=pd.DataFrame(fixtures),
                          teams=pd.DataFrame(bootstrap["teams"]), players=pd.DataFrame(bootstrap["elements"]))


def snapshot(season: history.Season, g: int) -> pd.DataFrame:
    """The model's predictions at gameweek g's deadline, with the columns teams.py reads."""
    # Before the first gameweek only last season exists; after it, only this one counts.
    gws = season.gws[season.gws["round"] >= (0 if g == 1 else 1)]
    boot, fixtures = history.bootstrap_at(history.Season(gws, season.fixtures, season.teams, season.players), g)
    if g == 1:
        for e in boot["elements"]:
            e["form"] = "0.0"
    next_gw, _, proj = appmodel.project(boot, fixtures, horizon=1)
    assert next_gw == g, (next_gw, g)
    points = proj[proj["gw"] == g].set_index("id")["pts"]
    short = {t.id: t.short_name for t in season.teams.itertuples()}
    pos = {t["id"]: t["singular_name_short"] for t in history.ELEMENT_TYPES}
    return pd.DataFrame([{"id": e["id"], "web_name": e["web_name"], "team": short[e["team"]], "pos": pos[e["element_type"]],
                          "price": e["now_cost"] / 10, "app_model": round(float(points.get(e["id"], 0.0)), 3)}
                         for e in boot["elements"]])


def scout_team(g: int, article: dict | None, snap: pd.DataFrame, bootstrap: dict) -> dict:
    if g == 1:
        ids = scout.match(OPENING["players"], snap, bootstrap)
        return teams.scout_pick(snap, ids, None, OPENING)
    if article["date"] >= bootstrap["events"][g - 1]["deadline_time"]:
        raise ValueError(f"the article for gameweek {g} came out after the deadline")
    players, captain = scout.parse(article["body"].replace(*SPELLING.get(g, ("", ""))), CAPTAIN.get(g))
    ids = scout.match(players, snap, bootstrap)
    return teams.scout_pick(snap, ids, ids[captain], article)


def run() -> dict:
    bootstrap, fixtures = fpl.get("bootstrap-static/"), fpl.get("fixtures/")
    season = load(bootstrap, fixtures)
    found = scout.articles(since=bootstrap["events"][0]["deadline_time"][:4] + "-07", pages=6)
    weeks = {}
    for g in range(1, FIRST_SAVED):
        snap = snapshot(season, g)
        week = {"model": teams.pick(snap, "app_model"), "scout": scout_team(g, found.get(g), snap, bootstrap)}
        if g == 1:
            week["model"]["captain"] = None
        dream = sorted(fpl.get(f"dream-team/{g}/")["team"], key=lambda p: p["position"])
        week["best"] = [[p["element"], p["points"]] for p in dream]
        # What everyone shown scored, in the order results.json uses: prediction, points, minutes, games, status
        predicted = snap.set_index("id")["app_model"]
        played = season.gws[season.gws["round"] == g].groupby("element")
        shown = {p[0] for side in ("model", "scout") for p in week[side]["xi"]} | {p[0] for p in week["best"]}
        week["players"] = {str(i): [round(float(predicted.get(i, 0.0)), 2), int(rows["total_points"].sum()),
                                    int(rows["minutes"].sum()), len(rows), "a"]
                           for i in sorted(shown) for rows in [played.get_group(i)]}
        weeks[str(g)] = week
    return {"format": 1, "model_version": appmodel.model_version(), "gameweeks": weeks}


def main():
    doc = run()
    weeks = ",\n".join(f'"{g}":{json.dumps(w, separators=(",", ":"))}' for g, w in doc["gameweeks"].items())
    (DATA / "teams-replay.json").write_text(
        f'{{"format":1,"model_version":"{doc["model_version"]}","gameweeks":{{\n{weeks}\n}}}}\n')
    for g, w in doc["gameweeks"].items():
        total = {s: sum(w["players"][str(i)][1] for i in [p[0] for p in w[s]["xi"]] + [w[s]["captain"]] if i) for s in ("model", "scout")}
        print(f"GW{g}: model {total['model']}, Scout {total['scout']}")


if __name__ == "__main__":
    main()
