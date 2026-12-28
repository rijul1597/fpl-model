"""The pre-deadline news check: a file of players whose chance of playing differs from FPL's flag.

Claude runs a scheduled check about 12 and 2 hours before each deadline (NEWS_CHECK.md says how) and
publishes data/news.json with this module. The pipeline and the app both read it, and the model
applies it (withPipeline in appmodel/model.ts). It changes chances of playing, never points.
The file also holds news and leaks by club for the app's News page, and predicted line-ups for its
Line-ups page. The model doesn't use either.

Usage: python -m fplmodel.news gaps <draft.json>       list what the draft leaves unexplained, before publishing
       python -m fplmodel.news publish <draft.json>    check a draft and write data/news.json
       python -m fplmodel.news template                print an empty draft for the next gameweek
Standard library only, so it runs without installing anything.

Draft: {"gw": 18, "summary": "...", "players": {"<player id>": {
          "chance": 60, "starter": false, "strength": "confirmed" | "rumour",
          "reason": "...", "source": "BBC Sport", "url": "https://...", "published": "2026-12-28"}},
        "clubs": {"ARS": [{"kind": "injury", "strength": "confirmed" | "rumour", "text": "...",
          "source": "...", "url": "https://...", "published": "2026-12-28", "about": ["Saka"]}]},
        "lineups": [{"source": "...", "url": "https://...", "read": "2026-12-28", "published": "2026-12-27",
          "clubs": {"ARS": "Raya; White, Saliba, Gabriel, Hincapie; Rice, Zubimendi; Saka, Odegaard, Eze; Havertz"}}]}
"""

import csv
import datetime as dt
import json
import sys
import unicodedata
from urllib.parse import urlsplit

from . import DATA

FORMAT = 1
RUMOUR_LIMIT = 10  # most an unconfirmed report may move a chance, in percentage points
FIELDS = {"chance", "starter", "strength", "reason", "source", "url", "published"}
KINDS = ("injury", "return", "suspension", "rotation", "lineup")
ITEM = ("kind", "strength", "text", "source", "url", "published")
ABSENCES = ("injury", "suspension", "rotation")  # kinds that lower a chance of playing
ITEMS_PER_CLUB = 6
WEAK = ("1001rss.com", "africasoccer.com", "britbrief.co.uk")  # copies or unsourced previews: find the original
CLASH = (0.7, 0.3)  # a clash: no site starts a player above the first, or every site starts one below the second
GAPS_SHOWN = 8
LINEUP = {"source", "url", "read", "published", "clubs"}
LETTERS = str.maketrans({"ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "đ": "d", "Đ": "d", "ı": "i", "ß": "ss", "æ": "ae", "Æ": "ae",
                         "œ": "oe", "ð": "d", "þ": "th", "-": " ", ".": " ", "'": "", "’": ""})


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


def _clubs(draft: dict, coming: dict, players: dict[str, dict], now: dt.datetime) -> tuple[dict, list[str]]:
    out, wrong = {}, []
    squads = _squads(players)
    for club, items in draft.get("clubs", {}).items():
        if club not in coming["last_match"]:
            wrong.append(f"{club}: no such club")
            continue
        if len(items) > ITEMS_PER_CLUB:
            wrong.append(f"{club}: more than {ITEMS_PER_CLUB} items")
        named = []
        for n, e in enumerate(items, 1):
            bad = _sourced(e, "text", club, coming, now)
            if e.get("kind") not in KINDS:
                bad.append(f"kind must be one of {', '.join(KINDS)}")
            if e.get("strength") not in ("confirmed", "rumour"):
                bad.append('strength must be "confirmed" or "rumour"')
            host = (urlsplit(str(e.get("url", ""))).hostname or "").lower()
            if any(host == w or host.endswith("." + w) for w in WEAK):
                bad.append(f"{host} is too weak a source: link the original report or leave it out")
            about, ids = e.get("about", []), []
            if not isinstance(about, list):
                bad.append("about must be a list of player names or ids")
                about = []
            for name in about:
                hits = find(str(name), squads.get(club, {}))
                if len(hits) == 1:
                    ids.append(int(hits[0]))
                else:
                    bad.append(f"about: {name} matches {len(hits)} players; use the id, or leave it out if FPL doesn't have him")
            named.append(ids)
            if unknown := set(e) - set(ITEM) - {"about"}:
                bad.append(f"unknown fields {sorted(unknown)}")
            wrong += [f"{club} item {n}: {b}" for b in bad]
        if items:
            out[club] = [{**{k: e.get(k) for k in ITEM}, **({"about": ids} if ids else {})} for e, ids in zip(items, named)]
    return dict(sorted(out.items())), wrong


def _words(name: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", name.translate(LETTERS))
    return "".join(c for c in plain if not unicodedata.combining(c)).lower().split()


def find(name: str, squad: dict[str, dict]) -> list[str]:
    """The ids in one club's squad that a printed name can mean: an id, a full or known name, or part of one."""
    if name in squad:
        return [name]
    want = _words(name)
    if not want:
        return []
    known = {i: _words(r["web_name"]) for i, r in squad.items()}
    full = {i: _words(r.get("full_name") or "") for i, r in squad.items()}

    def part(i: str) -> bool:
        have = full[i] + known[i]
        return all(w in have or (len(w) == 1 and any(h.startswith(w) for h in have)) for w in want)

    def close(i: str) -> bool:  # Ben for Benjamin: the same surname and first letter
        have = full[i] + known[i]
        return len(want) > 1 and want[-1] in have and have[0][0] == want[0][0]

    for test in (lambda i: full[i] == want, lambda i: known[i] == want, part, close):
        if hits := [i for i in squad if test(i)]:
            return hits
    return []


def _squads(players: dict[str, dict]) -> dict[str, dict]:
    """Each club's players, leaving out those who have left."""
    out: dict[str, dict] = {}
    for pid, r in players.items():
        if r["status"] != "u":
            out.setdefault(r["team"], {})[pid] = r
    return out


def _date(value, now: dt.datetime) -> dt.date | None:
    try:
        day = dt.date.fromisoformat(str(value))
    except ValueError:
        return None
    return day if day <= now.date() else None


def _lineups(draft: dict, coming: dict, players: dict[str, dict], now: dt.datetime) -> tuple[dict, list[str]]:
    """Each source's predicted elevens by club, as player ids in rows from the goalkeeper forward."""
    out, wrong, seen = {}, [], set()
    squads = _squads(players)
    for n, s in enumerate(draft.get("lineups", []), 1):
        name = s.get("source")
        who = f"line-ups {n} ({name})"
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 60 or name in seen:
            wrong.append(f"{who}: source is missing, too long or listed twice")
        seen.add(name)
        if not str(s.get("url", "")).startswith("https://"):
            wrong.append(f"{who}: url must start with https://")
        if unknown := set(s) - LINEUP:
            wrong.append(f"{who}: unknown fields {sorted(unknown)}")
        read, published = _date(s.get("read"), now), _date(s.get("published"), now)
        if read is None:
            wrong.append(f"{who}: read must be the date you read the page, like 2026-12-28")
        if published is None and s.get("published") is not None:
            wrong.append(f"{who}: published must be the date on the page, or null if it has none")
        for club, text in s.get("clubs", {}).items():
            if club not in coming["last_match"]:
                wrong.append(f"{who}: {club}: no such club")
                continue
            last, day = coming["last_match"][club], published or read
            if last and day and day < dt.date.fromisoformat(last[:10]):
                wrong.append(f"{who}: {club}: dated {day}, before its last match on {last[:10]}")
            rows, bad = [], []
            for line in str(text).split(";"):
                row = []
                for printed in filter(None, (p.strip() for p in line.split(","))):
                    hits = find(printed, squads.get(club, {}))
                    if len(hits) == 1:
                        row.append(int(hits[0]))
                    else:
                        could = ", ".join(f"{squads[club][i]['web_name']} = {i}" for i in hits)
                        bad.append(f"{printed} could be {could}; use the id" if hits else f"no player called {printed}")
                rows.append(row)
            ids = [i for row in rows for i in row]
            if not bad:
                if len(ids) != 11 or len(set(ids)) != 11:
                    bad.append(f"{len(set(ids))} different players, not 11")
                elif len(rows[0]) != 1 or [players[str(i)]["pos"] for i in ids].count("GKP") != 1 \
                        or players[str(rows[0][0])]["pos"] != "GKP":
                    bad.append("the first row must be the one goalkeeper")
                elif not 4 <= len(rows) <= 6 or max(map(len, rows)) > 6:
                    bad.append("split the players into rows with semicolons: goalkeeper; defence; midfield; attack")
            wrong += [f"{who}: {club}: {b}" for b in bad]
            out.setdefault(club, []).append({"source": name, "url": s.get("url"), "read": s.get("read"),
                                             "published": s.get("published"), "rows": rows})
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
    clubs, bad_clubs = _clubs(draft, coming, players, now)
    lineups, bad_lineups = _lineups(draft, coming, players, now)
    doc = {"format": FORMAT, "gw": coming["next_gw"], "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "summary": str(draft.get("summary", ""))[:400], "players": out,
           "clubs": clubs, "lineups": lineups}
    return doc, wrong + bad_clubs + bad_lineups


def gaps(doc: dict, players: dict[str, dict], squad: set[str] = frozenset()) -> list[str]:
    """What a checked draft leaves unexplained: confirmed absences the predictions ignore, then the
    biggest clashes between the model and the predicted line-ups. The user's squad comes first."""
    def label(pid: str) -> str:
        r = players[pid]
        return f"{r['web_name']} ({pid}, {r['team']}{', in the squad' if pid in squad else ''})"

    def fit(pid: str) -> bool:
        return pid in players and pid not in doc["players"] and _flag(players[pid]) in (None, 100)

    ignored, clashes, seen = [], [], set()
    for items in doc["clubs"].values():
        for e in items:
            if e["strength"] != "confirmed" or e["kind"] not in ABSENCES:
                continue
            for pid in map(str, e.get("about", [])):
                if fit(pid) and pid not in seen and float(players[pid]["app_p60"]) >= 0.3:
                    seen.add(pid)
                    ignored.append((pid not in squad, -float(players[pid]["app_model"]),
                                    f"{label(pid)}: confirmed {e['kind']}, but the predictions don't allow for it"))
    for pid, r in players.items():
        sources = doc["lineups"].get(r["team"], [])
        if len(sources) < 2 or not fit(pid) or pid in seen or r["status"] == "u":
            continue
        votes = sum(int(pid) in row for s in sources for row in s["rows"])
        p60 = float(r["app_p60"])
        if votes == 0 and p60 >= CLASH[0]:
            text = f"no site starts him, the model says {p60:.0%}"
        elif votes == len(sources) and p60 < CLASH[1]:
            text = f"every site starts him, the model says {p60:.0%}"
        else:
            continue
        clashes.append((pid not in squad, -abs(p60 - votes / len(sources)), f"{label(pid)}: {text}"))
    return [x[2] for x in sorted(ignored) + sorted(clashes)][:GAPS_SHOWN]


def _user_squad() -> set[str]:
    """The squad in the first configured team's plan, before its transfers."""
    try:
        week = json.loads((DATA / "plans" / "latest.json").read_text())["weeks"][0]
        return {str(p["id"]) for k in ("lineup", "bench", "transfers_out") for p in week[k]}
    except (OSError, ValueError, KeyError, IndexError):
        return set()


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
        print(json.dumps({"gw": coming["next_gw"], "summary": "", "players": {}, "clubs": {}, "lineups": []}, indent=2))
        return 0
    if len(argv) != 2 or argv[0] not in ("gaps", "publish"):
        print(__doc__)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        draft = json.load(f)
    players = _players()
    doc, wrong = check(draft, coming, players, dt.datetime.now(dt.UTC))
    if wrong:
        print(("Fix these first" if argv[0] == "gaps" else "Not published") + ":\n- " + "\n- ".join(wrong))
        return 1
    if argv[0] == "gaps":
        left = gaps(doc, players, _user_squad())
        print("Worth a search:\n- " + "\n- ".join(left) if left else "No gaps.")
        return 0
    (DATA / "news.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote data/news.json for gameweek {doc['gw']}: {len(doc['players'])} players changed, "
          f"{sum(map(len, doc['clubs'].values()))} items for {len(doc['clubs'])} clubs, "
          f"line-ups for {len(doc['lineups'])} clubs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
