"""Self-test for the news check, through the real model. Run: python tests/test_news.py (needs Node)"""

import datetime as dt
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fplmodel import appmodel, history, news, teams  # noqa: E402

# ---- checking a draft
now = dt.datetime(2026, 12, 29, 6, 5, tzinfo=dt.UTC)
coming = {"next_gw": 18, "deadline": "2026-12-29T18:00:00Z", "last_match": {"CHE": "2026-12-27T14:00:00Z"}}
players = {"1": {"web_name": "Fit", "team": "CHE", "chance": "", "status": "a"},
           "2": {"web_name": "Knock", "team": "CHE", "chance": "75.0", "status": "d"},
           "3": {"web_name": "Out", "team": "CHE", "chance": "0.0", "status": "i"}}


def e(**k):
    return {"chance": 40, "strength": "confirmed", "reason": "Rested", "source": "Club", "url": "https://x.example/a",
            "published": "2026-12-28", **k}


def wrong(pid="1", gw=18, at=now, **k):
    return news.check({"gw": gw, "players": {pid: e(**k)}}, coming, players, at)[1]


doc, bad = news.check({"gw": 18, "summary": "s", "players": {"1": e(), "2": e(chance=100)}}, coming, players, now)
assert not bad and doc["players"]["1"]["fpl_chance"] is None and doc["players"]["2"]["fpl_chance"] == 75
assert not wrong(chance=90, strength="rumour") and not wrong(chance=100, starter=True)
for case in (dict(gw=17), dict(at=dt.datetime(2026, 12, 29, 18, 0, tzinfo=dt.UTC)), dict(pid="9"), dict(pid="3"),
             dict(chance=100), dict(chance=101), dict(chance=40.5), dict(chance=True), dict(chance=80, strength="rumour"),
             dict(chance=95, strength="rumour", starter=True), dict(strength="maybe"), dict(reason=" "), dict(url="http://x"),
             dict(published="2026-12-26"), dict(published="2026-12-30"), dict(published="soon"), dict(extra=1)):
    assert wrong(**case), case
assert not news.check({"gw": 18, "players": {}}, coming, players, now)[1]  # nothing found is fine



def item(**k):
    return {"kind": "injury", "strength": "confirmed", "text": "Knee", "source": "Club", "url": "https://x.example/a",
            "published": "2026-12-28", **k}


def clubs(c):
    return news.check({"gw": 18, "players": {}, "clubs": c}, coming, players, now)


doc, bad = clubs({"CHE": [item(), item(kind="lineup", strength="rumour")]})
assert not bad and [i["kind"] for i in doc["clubs"]["CHE"]] == ["injury", "lineup"] and doc["players"] == {}
for c in ({"XXX": [item()]}, {"CHE": [item(kind="gossip")]}, {"CHE": [item(strength="maybe")]}, {"CHE": [item(text="")]},
          {"CHE": [item(url="x")]}, {"CHE": [item(published="2026-12-26")]}, {"CHE": [item(extra=1)]}, {"CHE": [item()] * 7}):
    assert clubs(c)[1], c


fit = {**players, "4": {"web_name": "Rudoni", "team": "CHE", "chance": "100.0", "status": "a"}}
doc, bad = news.check({"gw": 18, "clubs": {"CHE": [item(about=["Rudoni"]), item()]}}, coming, fit, now)
assert not bad and doc["clubs"]["CHE"][0]["about"] == [4] and "about" not in doc["clubs"]["CHE"][1], bad
for k in (dict(about=["Nobody"]), dict(about="Rudoni"), dict(url="https://www.africasoccer.com/x")):
    assert news.check({"gw": 18, "clubs": {"CHE": [item(**k)]}}, coming, fit, now)[1], k

# ---- what a draft leaves unexplained
def row(name, p60, chance="", xp="4.0"):
    return {"web_name": name, "team": "CHE", "chance": chance, "status": "a", "app_p60": p60, "app_model": xp}


field = {"1": row("Regular", "0.9"), "2": row("Dropped", "0.8"), "3": row("Surprise", "0.1"), "4": row("Hurt", "0.8"),
         "5": row("Flagged", "0.8", "75.0"), "6": row("Mine", "0.75"), "7": row("Checked", "0.9"), "8": row("Fringe", "0.1")}
two = [{"source": s, "rows": [[1], [3, 4]]} for s in "AB"]
left = {"players": {"7": {}}, "clubs": {"CHE": [item(about=[4, 5, 7, 8]), item(strength="rumour", about=[1])]}, "lineups": {"CHE": two}}
got = news.gaps(left, field, {"6"})
assert [g.split(" (")[0] for g in got] == ["Hurt", "Mine", "Surprise", "Dropped"] and "in the squad" in got[1], got
assert news.gaps({**left, "clubs": {}, "lineups": {"CHE": two[:1]}}, field) == []

# ---- predicted line-ups
names = ["David Raya Martín", "Benjamin White", "William Saliba", "Gabriel dos Santos Magalhães", "Gabriel Martinelli Silva", "Declan Rice",
         "Martin Ødegaard", "Bukayo Saka", "Kai Havertz", "Christos Tzolis", "Piero Hincapié", "Bruno Guimarães", "Bench Keeper"]
known = ["Raya", "White", "Saliba", "Gabriel", "Martinelli", "Rice", "Ødegaard", "Saka", "Havertz", "Tzolis", "Hincapié", "Bruno G.", "Keeper"]
squad = {str(i): {"web_name": k, "full_name": f, "team": "CHE", "chance": "", "status": "a", "pos": "GKP" if i in (1, 13) else "MID"}
         for i, (f, k) in enumerate(zip(names, known), 1)}
assert news.find("Odegaard", squad) == ["7"] and news.find("P. Hincapie", squad) == ["11"] and news.find("Bruno Guimaraes", squad) == ["12"]
assert news.find("Gabriel", squad) == ["4"] and news.find("Gabriel Magalhaes", squad) == ["4"] and news.find("G. Martinelli", squad) == ["5"]
assert news.find("Ben White", squad) == ["2"] and news.find("Tom White", squad) == []
assert news.find("5", squad) == ["5"] and news.find("Zubimendi", squad) == [] and len(news.find("B", squad)) > 1
XI = "David Raya; White, Saliba, Gabriel, Hincapie; Rice, Bruno Guimaraes; Saka, Odegaard, Tzolis; Havertz"


def lineups(text=XI, club="CHE", at=now, **k):
    s = {"source": "Site", "url": "https://x.example/a", "read": "2026-12-28", "published": None, "clubs": {club: text}, **k}
    return news.check({"gw": 18, "players": {}, "lineups": [s]}, coming, squad, at)


doc, bad = lineups()
assert not bad and doc["lineups"]["CHE"][0]["rows"] == [[1], [2, 3, 4, 11], [6, 12], [8, 7, 10], [9]], bad
assert not lineups(published="2026-12-27")[1]
for case in (dict(club="XXX"), dict(text=XI.replace("; Havertz", "")), dict(text=XI.replace("Havertz", "Saka")), dict(published="2026-12-26"),
             dict(text=XI.replace("Havertz", "Nobody")), dict(text=XI.replace("Havertz", "B")), dict(text=XI.replace(";", ",")),
             dict(text=XI.replace("David Raya", "Martinelli")), dict(text=XI.replace("Havertz", "Keeper")), dict(read="2027-01-01"),
             dict(read=None), dict(url="x"), dict(source=""), dict(extra=1), dict(published="soon")):
    assert lineups(**case)[1], case

# ---- using it in the model
def el(i, **k):
    return {"id": i, "web_name": f"P{i}", "first_name": "", "second_name": "", "team": 1, "element_type": 3, "now_cost": 60,
            "minutes": 90, "starts": 1, "saves": 0, "saves_per_90": 0, "bonus": 0, "form": "0", "status": "a", "news": "",
            "total_points": 0, "chance_of_playing_next_round": None, "expected_goals": "0.3", "expected_goals_conceded": "0",
            "expected_goals_per_90": 0.3, "expected_assists_per_90": 0.1, "defensive_contribution_per_90": 0, **k}


els = [el(1), el(2, chance_of_playing_next_round=75, status="d"), el(3, chance_of_playing_next_round=0, status="i"),
       el(4), el(5, chance_of_playing_next_round=50, status="d"), el(6, minutes=0, starts=0)]
boot = {"elements": els, "element_types": history.ELEMENT_TYPES, "chips": [], "game_config": {"scoring": history.SCORING},
        "teams": [{"id": t, "name": f"T{t}", "short_name": f"T{t}"} for t in (1, 2)],
        "events": [{"id": g, "deadline_time": f"2026-08-{10 + 7 * g}T10:00:00Z", "is_current": g == 1, "is_next": g == 2,
                    "finished": g == 1} for g in (1, 2, 3)]}
fx = [{"id": g, "event": g, "team_h": 1, "team_a": 2, "team_h_difficulty": 3, "team_a_difficulty": 3, "finished": g == 1,
       "kickoff_time": None, "team_h_score": 1, "team_a_score": 1} for g in (1, 2, 3)]


def run(found=None, recent=None):
    _, _, f = appmodel.project(boot, fx, 2, recent, found)
    return f.set_index(["gw", "id"]), f.attrs["news"]


def entry(chance, flag, **k):
    return {"chance": chance, "fpl_chance": flag, **k}


plain, used = run()
assert used == []
found = {"gw": 2, "checked_at": "x", "players": {
    "1": entry(50, None), "2": entry(100, 75), "3": entry(80, 0), "5": entry(90, None), "6": entry(100, None, starter=True)}}
got, used = run(found)
assert used == [1, 2, 6]  # not 3, whom FPL has out, nor 5, whose flag FPL has changed since the check
assert abs(got.pts[(2, 1)] / plain.pts[(2, 1)] - 0.5) < 1e-6 and abs(got.pts[(2, 2)] / plain.pts[(2, 2)] - 4 / 3) < 1e-6
assert got.p60[(2, 6)] == 0.85 and plain.p60[(2, 6)] == 0
for i in (3, 4, 5):
    assert got.pts[(2, i)] == plain.pts[(2, i)]
assert all(got.pts[(3, i)] == plain.pts[(3, i)] for i in range(1, 7))  # the next gameweek only
assert run({**found, "gw": 1})[1] == []  # last week's news is ignored

# recent minutes replace season minutes, unless they're too old
r = {"through_gw": 1, "games": 2.0, "players": {"1": [1.0, 90.0]}}
assert abs(run(recent=r)[0].p60[(2, 1)] - 0.5) < 1e-9 and run(recent=r)[0].p60[(2, 4)] == 0
assert run(recent={**r, "through_gw": 2})[0].p60[(2, 1)] == plain.p60[(2, 1)]

# ---- did it help?
d = pd.DataFrame([{"id": i, "pos": p, "team": f"t{i}", "price": 5.0, "app_model": 3.0 + i / 100, "app_model_no_news": 3.0 + i / 100,
                   "news_chance": None, "points": 2} for i, p in enumerate(["GKP"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3)])
d["news_chance"] = d["news_chance"].astype(float)
assert news.compare(d, teams.pick) is None
d.loc[14, ["app_model", "app_model_no_news", "news_chance", "points"]] = [0.5, 5.0, 10.0, 0]
c = news.compare(d, teams.pick)
assert c == {"players": 1, "miss_with": 0.5, "miss_without": 5.0, "eleven_with": 24, "eleven_without": 20}, c
print("news ok")
