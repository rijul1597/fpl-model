"""The official FPL Scout's eleven for each gameweek, read from premierleague.com's "Scout Selection"
articles. Nothing here feeds the model.

Only the facts are kept: who was picked, who was captain, and which article it came from.
"""

import html
import re
import unicodedata

import requests

FEED = "https://footballapi.pulselive.com/content/PremierLeague/text/EN/"
TAG = 12361  # franchise:fpl-scout-picks
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; fpl-model pipeline)", "Origin": "https://www.premierleague.com"}
TITLE = re.compile(r"Scout Selection\b.*\bGameweek (\d+)\b")
PLAYER = re.compile(r"^(.+?) \((.+?)\) £(\d+\.\d)m$")


def _words(s: str) -> set[str]:
    s = s.translate(str.maketrans({"ø": "o", "Ø": "O", "đ": "d", "ł": "l", "ß": "ss", "æ": "ae"}))
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return set(re.findall(r"[a-z]+", s.lower()))


def _text(fragment: str) -> str:
    fragment = re.sub(r"<(script|style).*?</\1>", "", fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def articles(since: str, pages: int = 3) -> dict[int, dict]:
    """{gameweek: article} for Scout Selections published on or after a date."""
    out: dict[int, dict] = {}
    for page in range(pages):
        r = requests.get(FEED, params={"pageSize": 50, "page": page, "tagIds": TAG}, headers=HEADERS, timeout=30)
        r.raise_for_status()
        for a in r.json()["content"]:
            m = TITLE.search(a["title"])
            if m and a["date"] >= since and a["date"] > out.get(int(m[1]), {"date": ""})["date"]:
                out[int(m[1])] = a
    return out


def parse(body: str, captain: str | None = None) -> tuple[list[tuple[str, str, float]], int]:
    """The eleven as (name, club, price), and the captain's place in that list. Give the captain's name
    only for an article that names him somewhere other than its introduction."""
    heads = [(m, PLAYER.match(_text(m[1]))) for m in re.finditer(r"<h\d[^>]*>(.*?)</h\d>", body, flags=re.S)]
    heads = [(m, p) for m, p in heads if p]
    players = [(p[1], p[2], float(p[3])) for _, p in heads]
    if len(players) != 11:
        raise ValueError(f"expected 11 players, found {len(players)}")
    if captain:
        return players, [p[0] for p in players].index(captain)
    intro = _text(body[: heads[0][0].start()])
    # A sentence ends at a full stop before a space, so prices like £15.8m stay whole.
    said = next((s for s in re.split(r"(?<=[.!?])\s+", intro)
                 if re.search(r"(?<!vice-)\b(captain|armband)", s)), "")
    before = said[: re.search(r"(?<!vice-)\b(captain|armband)", said).start()] if said else ""
    named = []
    for i, (name, _, _) in enumerate(players):
        at = max(before.rfind(name), before.rfind(name.split()[-1]))
        if at >= 0:
            named.append((at, i))
    if not named:
        raise ValueError("couldn't tell who was captain")
    # "X and Y are named captain and vice-captain respectively", otherwise the name nearest the word.
    return players, (min(named) if "respectively" in said else max(named))[1]


def match(players, snapshot, bootstrap) -> list[int]:
    """Player ids for the article's names, by name, club and price on the saved predictions."""
    full = {e["id"]: _words(f'{e["first_name"]} {e["second_name"]} {e["web_name"]}') for e in bootstrap["elements"]}
    # "Man" alone would mix up the two Manchester clubs, and "City" or "Town" would mix up more.
    clubs = {t["short_name"]: _words(t["name"]) - {"man", "city", "town"} or {t["short_name"].lower()} for t in bootstrap["teams"]}
    clubs["MCI"] = {"mci"}
    ids = []
    for name, club, price in players:
        club = {"Man City": "mci", "Manchester City": "mci", "Manchester United": "utd"}.get(club, club)
        at_club = [r for r in snapshot.itertuples() if clubs.get(r.team, set()) & _words(club)]
        rows = []
        for want in (_words(name), _words(name.split()[-1])):  # first names are sometimes spelt differently
            rows = rows or sorted((round(abs(r.price - price), 1), r.id) for r in at_club if want <= full.get(r.id, set()))
        if not rows or rows[0][0] > 0.35 or (len(rows) > 1 and rows[0][0] == rows[1][0]):
            raise ValueError(f"no single match for {name} ({club}) £{price}m")
        ids.append(int(rows[0][1]))
    if len(set(ids)) != 11:
        raise ValueError("the same player matched twice")
    return ids
