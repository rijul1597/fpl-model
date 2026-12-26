"""Self-test for reading the FPL Scout's articles. Run: python tests/test_scout.py"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fplmodel import scout, teams  # noqa: E402

clubs = {"ARS": "Arsenal", "MCI": "Man City", "MUN": "Man Utd", "HUL": "Hull City", "NFO": "Nott'm Forest", "BOU": "Bournemouth"}
people = [  # id, first, second, web name, team, price, the article's name and club
    (1, "Đorđe", "Petrović", "Petrović", "BOU", 4.5, "Djordje Petrovic", "AFC Bournemouth"),
    (2, "Gabriel", "Magalhães", "Gabriel", "ARS", 8.0, "Gabriel", "Arsenal"),
    (3, "Player", "Three", "Three", "NFO", 5.0, "Player Three", "Nott’m Forest"),
    (4, "Player", "Four", "Four", "NFO", 5.0, "Player Four", "Nottingham Forest"),
    (5, "Bruno", "Borges Fernandes", "B.Fernandes", "MUN", 11.6, "Bruno Fernandes", "Man Utd"),
    (6, "Martin", "Ødegaard", "Ødegaard", "ARS", 6.7, "Martin Odegaard", "Arsenal"),
    (7, "Player", "Seven", "Seven", "HUL", 5.0, "Player Seven", "Hull City"),
    (8, "Player", "Eight", "Eight", "HUL", 5.0, "Player Eight", "Hull"),
    (9, "Player", "Nine", "Nine", "BOU", 5.0, "Player Nine", "Bournemouth"),
    (10, "Erling", "Haaland", "Haaland", "MCI", 15.8, "Erling Haaland", "Man City"),
    (11, "Player", "Eleven", "Eleven", "MCI", 5.0, "Player Eleven", "Man City"),
]
others = [(12, "Gabriel", "Martinelli", "Martinelli", "ARS", 6.5), (13, "Other", "Haaland", "O.Haaland", "HUL", 15.8)]
bootstrap = {"teams": [{"short_name": k, "name": v} for k, v in clubs.items()],
             "elements": [{"id": p[0], "first_name": p[1], "second_name": p[2], "web_name": p[3]} for p in people + others]}
snapshot = pd.DataFrame([{"id": p[0], "team": p[4], "price": p[5], "app_model": 1.0} for p in people + others])
heads = "".join(f"<h3><strong>{p[6]} ({p[7]}) &pound;{p[5]}m</strong></h3><p>Text.</p>" for p in people)


def captain(sentence):
    players, c = scout.parse(f"<p>Gabriel (£8.0m) is in. {sentence}</p><h3>Watch the live stream back</h3>{heads}")
    assert scout.match(players, snapshot, bootstrap) == list(range(1, 12))
    return players[c][0]


assert captain("<a>Erling Haaland</a> (£15.8m) and Bruno Fernandes (£11.6m) are named captain and vice-captain respectively.") == "Erling Haaland"
assert captain("Fernandes is picked as captain, with Haaland named as vice-captain.") == "Bruno Fernandes"
assert captain("Bruno Fernandes (£11.6m) gets the captain’s armband, while Erling Haaland (£15.8m) is vice-captain.") == "Bruno Fernandes"
for bad in ("Nobody is mentioned here.", "The captain is a surprise."):
    try:
        captain(bad)
    except ValueError:
        continue
    raise AssertionError("an unclear captain must be an error, not a guess")

players, c = scout.parse(f"<p>Nobody is mentioned here.</p>{heads}", "Erling Haaland")
assert players[c][0] == "Erling Haaland", "a captain named elsewhere in the article can be given"

t = teams.scout_pick(snapshot, list(range(1, 12)), 10, {"id": 5, "date": "2026-11-05T10:00:00Z"})
assert t["captain"] == 10 and len(t["xi"]) == 11 and t["xi"][0] == [1, 1.0, 4.5] and t["article"] == 5
print("scout self-test passed")
