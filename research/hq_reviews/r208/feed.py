"""R208. Переходы по трем сохраненным книгам в целых акциях"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVIEWS = "research/hq_reviews/"
NOMINAL = REVIEWS + "r67/year3/record/record/nominal/"
INPUTS = tuple(
    [
        REVIEWS + "r203/shared/" + name + ".json"
        for name in ("plans", "replies", "endings")
    ]
    + [NOMINAL + f"journal.jsonl.part{i:04d}" for i in range(7)]
)
BOOKS = ("H", "B", "M")
PAIRS = ("B-H", "B-M", "H-M")
EARLY = "MODEL"
LATE = "PLAN_CLOSE_3"
ALL = "ALL"
WINDOWS = (EARLY, LATE, ALL)
FIRST_SCENARIO = "2020-06-12"
USD = 1000000
CENT = 10000


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    rows = json.loads((HERE / "shared/days.json").read_bytes())
    require(len(rows) == 756, "дни")
    yield from rows


def matched(pair, window=ALL):
    require(pair in PAIRS and window in WINDOWS, "пара или интервал")
    l, r = pair.split("-")
    by_date = {}
    for c in cases():
        if window == ALL or c["phase"] == window:
            group = by_date.setdefault(c["date"], {})
            require(c["book"] not in group, "повтор счета")
            group[c["book"]] = c
    for date in sorted(by_date):
        g = by_date[date]
        require(
            g.keys() == set(BOOKS) and g[l]["previous"] == g[r]["previous"], "календарь"
        )
        yield g[l], g[r]
