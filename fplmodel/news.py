"""The pre-deadline news check: a file of players whose chance of playing differs from FPL's flag.

Claude runs a scheduled check about 12 and 2 hours before each deadline (NEWS_CHECK.md says how) and
publishes data/news.json with this module. The pipeline and the app both read it, and the model
applies it (withPipeline in appmodel/model.ts). It changes chances of playing, never points.
The file also holds news and leaks by club for the app's News page, which the model doesn't use.

Usage: python -m fplmodel.news publish <draft.json>    check a draft and write data/news.json
       python -m fplmodel.news template                print an empty draft for the next gameweek
Standard library only, so it runs without installing anything.

Draft: {"gw": 18, "summary": "...", "players": {"<player id>": {
          "chance": 60, "starter": false, "strength": "confirmed" | "rumour",
          "reason": "...", "source": "BBC Sport", "url": "https://...", "published": "2026-12-28"}},
        "clubs": {"ARS": [{"kind": "injury", "strength": "confirmed" | "rumour", "text": "...",
          "source": "...", "url": "https://...", "published": "2026-12-28"}]}}
"""

import csv
import datetime as dt
import json
import sys

from . import DATA

FORMAT = 1
RUMOUR_LIMIT = 10  # most an unconfirmed report may move a chance, in percentage points
FIELDS = {"chance", "starter", "strength", "reason", "source", "url", "published"}
KINDS = ("injury", "return", "suspension", "rotation", "lineup")
ITEM = ("kind", "strength", "text", "source", "url", "published")
ITEMS_PER_CLUB = 6


def load() -> dict | None:
    path = DATA / "news.json"
    return json.loads(path.read_text()) if path.exists() else None


def _players() -> dict[str, dict]:
    with open(DATA / "projections" / "next.csv", newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def _flag(row: dict) -> int | None:
    return int(float(row["chance"])) if row["chance"] else None


def _sourced(e: dict, text: str, club: str, coming: dict, now: dt.datetime) -> list[str]:
    """What's wrong with an entry's text, source and date."""
    wrong = []
    for k in (text, "source"):
        if not isinstance(e.get(k), str) or not e[k].strip() or len(e[k]) > 240:
            wrong.append(f"{k} is missing or longer than 240 characters")
    if not str(e.get("url", "")).startswith("https://"):
        wrong.append("url must start with https://")
    try:
        day = dt.date.fromisoformat(str(e.get("published")))
        last = coming["last_match"].get(club)
        if day > now.date():
            wrong.append("published in the future")
        if last and day < dt.date.fromisoformat(last[:10]):
            wrong.append(f"published {day}, before {club}'s last match on {last[:10]}")
    except ValueError:
        wrong.append("published must be a date like 2026-12-28")
    return wrong


def _clubs(draft: dict, coming: dict, now: dt.datetime) -> tuple[dict, list[str]]:
    out, wrong = {}, []
    for club, items in draft.get("clubs", {}).items():
        if club not in coming["last_match"]:
            wrong.append(f"{club}: no such club")
            continue
        if len(items) > ITEMS_PER_CLUB:
            wrong.append(f"{club}: more than {ITEMS_PER_CLUB} items")
        for n, e in enumerate(items, 1):
            bad = _sourced(e, "text", club, coming, now)
            if e.get("kind") not in KINDS:
                bad.append(f"kind must be one of {', '.join(KINDS)}")
            if e.get("strength") not in ("confirmed", "rumour"):
                bad.append('strength must be "confirmed" or "rumour"')
            if unknown := set(e) - set(ITEM):
                bad.append(f"unknown fields {sorted(unknown)}")
            wrong += [f"{club} item {n}: {b}" for b in bad]
        if items:
            out[club] = [{k: e.get(k) for k in ITEM} for e in items]
    return dict(sorted(out.items())), wrong


def check(draft: dict, coming: dict, players: dict[str, dict], now: dt.datetime) -> tuple[dict, list[str]]:
    """The file to publish, and everything wrong with the draft."""
    wrong = []
    if draft.get("gw") != coming["next_gw"]:
        wrong.append(f"the next gameweek is {coming['next_gw']}, not {draft.get('gw')}")
    if now >= dt.datetime.fromisoformat(coming["deadline"].replace("Z", "+00:00")):
        wrong.append("the deadline has passed")
    out = {}
    for pid, e in draft.get("players", {}).items():
        row = players.get(pid)
        if row is None:
            wrong.append(f"{pid}: no such player")
            continue
        who, flag = f"{row['web_name']} ({pid})", _flag(row)
        if unknown := set(e) - FIELDS:
            wrong.append(f"{who}: unknown fields {sorted(unknown)}")
        chance = e.get("chance")
        if isinstance(chance, bool) or not isinstance(chance, int) or not 0 <= chance <= 100:
            wrong.append(f"{who}: chance must be a whole number from 0 to 100")
            continue
        starter = e.get("starter", False)
        if not isinstance(starter, bool):
            wrong.append(f"{who}: starter must be true or false")
        usual = 100 if flag is None else flag
        if usual == 0 or row["status"] == "u":
            wrong.append(f"{who}: FPL already has him out, which news can't change")
        if chance == usual and not starter:
            wrong.append(f"{who}: this is what FPL already says, so leave him out")
        strength = e.get("strength")
        if strength not in ("confirmed", "rumour"):
            wrong.append(f'{who}: strength must be "confirmed" or "rumour"')
        elif strength == "rumour" and (abs(chance - usual) > RUMOUR_LIMIT or starter):
            wrong.append(f"{who}: a rumour can move him {RUMOUR_LIMIT} points at most, and can't make him a starter")
        wrong += [f"{who}: {w}" for w in _sourced(e, "reason", row["team"], coming, now)]
        out[pid] = {**{k: e.get(k) for k in ("chance", "strength", "reason", "source", "url", "published")},
                    "starter": starter, "fpl_chance": flag, "name": row["web_name"], "team": row["team"]}
    clubs, bad_clubs = _clubs(draft, coming, now)
    doc = {"format": FORMAT, "gw": coming["next_gw"], "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "summary": str(draft.get("summary", ""))[:400], "players": out,
           "clubs": clubs}
    return doc, wrong + bad_clubs


def compare(frame, pick) -> dict | None:
    """With the results in: did the news help? frame has points, minutes and both predictions."""
    if "app_model_no_news" not in frame or not (frame["news_chance"].notna()).any():
        return None
    moved = frame[frame["news_chance"].notna()]
    points = frame.set_index("id")["points"]

    def eleven(col):
        t = pick(frame, col)
        return int(sum(points[p[0]] for p in t["xi"]) + points[t["captain"]])

    return {"players": int(len(moved)),
            "miss_with": round(float((moved["app_model"] - moved["points"]).abs().mean()), 3),
            "miss_without": round(float((moved["app_model_no_news"] - moved["points"]).abs().mean()), 3),
            "eleven_with": eleven("app_model"), "eleven_without": eleven("app_model_no_news")}


def main(argv: list[str]) -> int:
    coming = json.loads((DATA / "next.json").read_text())
    if argv[:1] == ["template"]:
        print(json.dumps({"gw": coming["next_gw"], "summary": "", "players": {}, "clubs": {}}, indent=2))
        return 0
    if len(argv) != 2 or argv[0] != "publish":
        print(__doc__)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        draft = json.load(f)
    doc, wrong = check(draft, coming, _players(), dt.datetime.now(dt.UTC))
    if wrong:
        print("Not published:\n- " + "\n- ".join(wrong))
        return 1
    (DATA / "news.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote data/news.json for gameweek {doc['gw']}: {len(doc['players'])} players changed, "
          f"{sum(map(len, doc['clubs'].values()))} items for {len(doc['clubs'])} clubs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
