"""One pipeline run (the scheduled GitHub Action calls this every hour).

1. Projections: run the app's model on live FPL data -> data/projections/latest.csv
2. Freeze: inside the window before a deadline, save every source's projection for that gameweek
   -> data/snapshots/gwNN.csv (+ .json). Each run overwrites it until the deadline passes, so the
   graded snapshot is the last one made before the deadline.
3. Grade: once FPL marks a frozen gameweek finished and checked, score each source against the
   actual points -> data/grades/gwNN.json and data/SCOREBOARD.md
4. Plan: run the multi-week solver for the team in config.json -> data/plans/latest.{json,md}
Alongside 3 and 4 it keeps three files for the app (see record.py and teams.py): data/results.json,
data/teams.json and data/plans/history/<team id>.json.

Usage: python -m fplmodel.pipeline [--no-solve]
"""

import argparse
import datetime as dt
import json

import pandas as pd

from . import DATA, ROOT, appmodel, fpl, live, metrics, record, scoreboard, scout, solve, teams

CONFIG = ROOT / "config.json"


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _write(path, text: str) -> bool:
    """Write only if the content changed, so unchanged runs make no commit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() == text:
        return False
    path.write_text(text)
    return True


def run(now: dt.datetime | None = None, solve_plan: bool = True) -> dict:
    cfg = json.loads(CONFIG.read_text())
    now = now or dt.datetime.now(dt.UTC)
    bootstrap = fpl.get("bootstrap-static/")
    fixtures = fpl.get("fixtures/")
    log, errors, changed = [], [], False

    nxt = next((e for e in bootstrap["events"] if e["is_next"]), None)
    if nxt is None:
        return {"log": ["No next gameweek: the season is over."], "changed": False}
    gw, deadline = nxt["id"], _parse(nxt["deadline_time"])
    hours_left = (deadline - now).total_seconds() / 3600

    # 1. Projections for the app and the solver
    next_gw, gws, snap, solver_csv = live.build(bootstrap, fixtures, cfg["horizon_projection"])
    changed |= _write(DATA / "projections" / "latest.csv", solver_csv.to_csv(index=False))

    # 2. Freeze inside the window before the deadline
    if 0 < hours_left <= cfg["freeze_window_hours"]:
        name = f"gw{gw:02d}"
        if _write(DATA / "snapshots" / f"{name}.csv", snap.to_csv(index=False)):
            changed = True
            manifest = {
                "gw": gw,
                "deadline": nxt["deadline_time"],
                "frozen_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "hours_before_deadline": round(hours_left, 2),
                "model_version": appmodel.model_version(),
                "sources": live.SOURCES,
            }
            _write(DATA / "snapshots" / f"{name}.json", json.dumps(manifest, indent=2) + "\n")
            log.append(f"Froze GW{gw} projections, {hours_left:.1f}h before the deadline.")
        else:
            log.append(f"GW{gw} snapshot unchanged.")
    else:
        log.append(f"GW{gw} deadline in {hours_left:.1f}h; snapshots start {cfg['freeze_window_hours']}h before it.")

    # 3. Grade frozen gameweeks that FPL has finished and checked
    events = {e["id"]: e for e in bootstrap["events"]}
    for f in sorted((DATA / "snapshots").glob("gw*.csv")):
        g = int(f.stem[2:])
        out = DATA / "grades" / f"{f.stem}.json"
        ev = events.get(g, {})
        if out.exists() or not (ev.get("finished") and ev.get("data_checked")):
            continue
        try:
            result = _grade(f, g)
        except Exception as e:  # one bad gameweek must not stop projections, freezing or the plan
            errors.append(f"Grading GW{g} failed: {e!r}")
            continue
        _write(out, json.dumps(result, indent=2) + "\n")
        changed = True
        best = min(result["sources"], key=lambda s: result["sources"][s]["mae60"])
        log.append(f"Graded GW{g}: lowest miss {best} ({result['sources'][best]['mae60']:.2f}).")
    changed |= _write(DATA / "SCOREBOARD.md", scoreboard.render())
    changed |= _write(DATA / "scoreboard.json", json.dumps(scoreboard.render_json(), indent=2) + "\n")

    # Predictions beside results, for every graded gameweek the file doesn't have yet
    changed |= _record_results(errors)
    changed |= _record_teams(errors)

    # 4. Transfer plan
    team_ids = list(dict.fromkeys(cfg.get("team_ids") or ([cfg["team_id"]] if cfg.get("team_id") else [])))
    plans_dir = DATA / "plans"
    for i, team_id in enumerate(team_ids if solve_plan else []):
        plan_file = plans_dir / f"{team_id}.json"
        old = json.loads(plan_file.read_text()) if plan_file.exists() else None
        stale = (old is None or old.get("format") != solve.PLAN_FORMAT or old.get("next_gw") != gw
                 or (now - _parse(old["solved_at"])).total_seconds() > cfg["solve_every_hours"] * 3600)
        if not stale:
            continue
        try:
            p = solve.plan(solver_csv, team_id=team_id, horizon=cfg["horizon_solver"],
                           settings=cfg.get("solver_settings"))
        except Exception as e:  # keep the previous plan rather than failing the whole run
            errors.append(f"Planning team {team_id} failed: {e!r}")
            continue
        _write(plan_file, json.dumps(p, indent=2) + "\n")
        _write(plans_dir / f"{team_id}.md", solve.to_markdown(p))
        if i == 0:  # the first team also keeps the old latest.* paths
            _write(plans_dir / "latest.json", json.dumps(p, indent=2) + "\n")
            _write(plans_dir / "latest.md", solve.to_markdown(p))
        try:
            history = plans_dir / "history" / f"{team_id}.json"
            doc = json.loads(history.read_text()) if history.exists() else None
            _write(history, record.dumps_history(record.add_plan(doc, p, snap.set_index("id"))))
        except Exception as e:  # the plan itself is already saved
            errors.append(f"Recording team {team_id}'s plan history failed: {e!r}")
        changed = True
        first = p["weeks"][0]
        move = ", ".join(x["name"] for x in first["transfers_out"]) or "roll"
        log.append(f"Planned team {team_id}: GW{first['gw']} {move} -> "
                   f"{', '.join(x['name'] for x in first['transfers_in']) or '-'}; captain {first['captain']}.")
    if solve_plan:
        changed |= _write(plans_dir / "index.json", json.dumps({"team_ids": team_ids}) + "\n")

    status = {"next_gw": gw, "deadline": nxt["deadline_time"], "model_version": appmodel.model_version(),
              "solver_commit": solve.SOLVER_COMMIT, "log": log, "errors": errors}
    if changed or errors:
        status["last_change"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        _write(DATA / "status.json", json.dumps(status, indent=2) + "\n")
    return {"log": log, "errors": errors, "changed": changed}


def _record_results(errors: list[str]) -> bool:
    path = DATA / "results.json"
    try:
        doc = json.loads(path.read_text()) if path.exists() else None
        for f in sorted((DATA / "grades").glob("gw*.json")):
            g = int(f.stem[2:])
            if doc and str(g) in doc["gameweeks"]:
                continue
            snapshot = pd.read_csv(DATA / "snapshots" / f"{f.stem}.csv")
            frozen_at = json.loads(f.read_text())["frozen_at"]
            doc = record.add_results(doc, g, frozen_at, snapshot, fpl.get(f"event/{g}/live/")["elements"])
        return _write(path, record.dumps_results(doc)) if doc else False
    except Exception as e:  # extra file: never stop the run for it
        errors.append(f"Recording results failed: {e!r}")
        return False


def _record_teams(errors: list[str]) -> bool:
    """The eleven each forecast would pick. A graded week is final; one still to be graded is redone,
    because its snapshot can change until the deadline."""
    path = DATA / "teams.json"
    try:
        doc = json.loads(path.read_text()) if path.exists() else {"format": 1, "gameweeks": {}}
        for f in sorted((DATA / "snapshots").glob("gw*.csv")):
            g = int(f.stem[2:])
            if "best" in doc["gameweeks"].get(str(g), {}):
                continue
            graded = (DATA / "grades" / f"{f.stem}.json").exists()
            old = doc["gameweeks"].get(str(g), {})
            doc["gameweeks"][str(g)] = teams.gameweek(
                pd.read_csv(f), fpl.get(f"dream-team/{g}/") if graded else None, old.get("scout"))
        _add_scout(doc["gameweeks"], errors)
        return _write(path, teams.dumps(doc))
    except Exception as e:  # extra file: never stop the run for it
        errors.append(f"Recording weekly teams failed: {e!r}")
        return False


def _add_scout(weeks: dict, errors: list[str]) -> None:
    """Add the FPL Scout's team to any week that doesn't have one yet."""
    missing = [g for g in weeks if "scout" not in weeks[g]]
    if not missing:
        return
    try:
        bootstrap = fpl.get("bootstrap-static/")
        found = scout.articles(since=bootstrap["events"][0]["deadline_time"][:4] + "-07")
    except Exception as e:
        errors.append(f"Reading the FPL Scout's teams failed: {e!r}")
        return
    deadlines = {str(e["id"]): e["deadline_time"] for e in bootstrap["events"]}
    for g in missing:
        a = found.get(int(g))
        if not a or a["date"] >= deadlines[g]:  # not out yet, or too late to be a prediction
            continue
        try:
            snapshot = pd.read_csv(DATA / "snapshots" / f"gw{int(g):02d}.csv")
            players, captain = scout.parse(a["body"])
            ids = scout.match(players, snapshot, bootstrap)
            weeks[g]["scout"] = teams.scout_pick(snapshot, ids, ids[captain], a)
        except Exception as e:
            errors.append(f"Reading the FPL Scout's team for gameweek {g} failed: {e!r}")


def _grade(f, g: int) -> dict:
    played = fpl.get(f"event/{g}/live/")["elements"]
    actual = pd.DataFrame([{"id": e["id"], "points": e["stats"]["total_points"],
                            "minutes": e["stats"]["minutes"]} for e in played])
    frame = pd.read_csv(f).merge(actual, on="id", how="inner")
    result = metrics.grade(frame, live.SOURCES)
    manifest = json.loads((DATA / "snapshots" / f"{f.stem}.json").read_text())
    return {"gw": g, "frozen_at": manifest["frozen_at"], "model_version": manifest["model_version"], **result}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-solve", action="store_true")
    args = ap.parse_args()
    res = run(solve_plan=not args.no_solve)
    print("\n".join(res["log"]))
    print("outputs changed" if res["changed"] else "no output changes")
    if res["errors"]:
        print("\n".join("ERROR: " + e for e in res["errors"]))
        raise SystemExit(1)  # outputs are still committed (the workflow commits on failure too)


if __name__ == "__main__":
    main()
