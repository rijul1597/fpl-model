"""Recent starts and minutes for every player, which the model uses to judge who is in the team now.

data/minutes.json   starts and minutes per player per gameweek, kept so finished weeks are fetched once
data/recent.json    the weighted totals the model and the app read: a gameweek counts half as much
                    once it is HALF_LIFE gameweeks old
"""

import json

HALF_LIFE = 6


def played(fixtures: list) -> dict[int, bool]:
    """Gameweeks whose every match is over -> whether FPL has also finalised them."""
    weeks: dict[int, list] = {}
    for f in fixtures:
        if f.get("event") is not None:
            weeks.setdefault(int(f["event"]), []).append(f)
    return {g: all(f["finished"] for f in fs) for g, fs in weeks.items()
            if all(f["finished"] or f.get("finished_provisional") for f in fs)}


def update(store: dict | None, fixtures: list, get_live) -> dict:
    """Add the gameweeks the store lacks. One that isn't final yet is fetched again next time."""
    old = (store or {}).get("gameweeks", {})
    out = {}
    for g, final in sorted(played(fixtures).items()):
        known = old.get(str(g))
        if known and known["final"]:
            out[str(g)] = known
            continue
        out[str(g)] = {"final": final, "players": {
            str(e["id"]): [int(e["stats"].get("starts") or 0), int(e["stats"]["minutes"])]
            for e in get_live(g) if e["stats"]["minutes"] > 0}}
    return {"gameweeks": out}


def summarise(store: dict) -> dict | None:
    weeks = {int(g): w["players"] for g, w in store["gameweeks"].items()}
    if not weeks:
        return None
    last = max(weeks)
    weight = {g: 0.5 ** ((last - g) / HALF_LIFE) for g in weeks}
    totals: dict[str, list[float]] = {}
    for g, players in weeks.items():
        for pid, (starts, minutes) in players.items():
            t = totals.setdefault(pid, [0.0, 0.0])
            t[0] += starts * weight[g]
            t[1] += minutes * weight[g]
    return {"through_gw": last, "games": round(sum(weight.values()), 4), "half_life": HALF_LIFE,
            "players": {p: [round(s, 3), round(m, 1)] for p, (s, m) in sorted(totals.items(), key=lambda kv: int(kv[0]))}}


def dumps(doc: dict) -> str:
    return json.dumps(doc, separators=(",", ":")) + "\n"
