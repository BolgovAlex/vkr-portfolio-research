"""Непосредственно заданные вымышленные значения закрытий и исполнений"""

from decimal import Decimal
from fractions import Fraction
from typing import Any

from adapter import DATES


MICRO = 1_000_000
FIRST = "2020-01-02"
SECOND = "2020-02-03"
THIRD = "2020-03-02"
EQUALITY = "2020-01-22"

TRADE_TOTALS = {
    "H": {FIRST: (76_000, 0), SECOND: (12_000, 14_000), THIRD: (6_000, 9_000)},
    "B": {FIRST: (76_000, 0), SECOND: (12_000, 14_000), THIRD: (6_000, 9_000)},
    "M": {FIRST: (76_000, 0), SECOND: (10_000, 12_000), THIRD: (6_000, 9_000)},
}

# NAV, акции и максимум в USD на отдельно заданных участках
NORMAL = {
    "H": (
        (100_000, "76022.80", 9_000),
        (125_000, "99030.60", 12_000),
        (125_000, "96035.10", 12_000),
    ),
    "B": (
        (100_000, "76022.80", 9_000),
        (100_000, "74030.60", 8_000),
        (100_000, "71035.10", 8_000),
    ),
    "M": (
        (80_000, "56022.80", 7_000),
        (80_000, "54029.40", 7_000),
        (80_000, "51033.90", 7_000),
    ),
}

EXCEEDING = {
    "equity": (125_000, "101022.80", 12_000),
    "issue": (100_000, "76022.80", 11_000),
    "joint": (125_000, "101022.80", 13_000),
}
BREACH_DATES = {
    "H": {"2020-01-23": "equity", "2020-01-24": "issue", **{
        f"2020-01-{day}": "joint" for day in (27, 28, 29, 30, 31)
    }},
    "B": {"2020-01-06": "equity", "2020-01-08": "issue", **{
        f"2020-01-{day:02d}": "joint" for day in (10, 14, 16, 21, 23)
    }},
    "M": {},
}


def micro(amount: str | int) -> int:
    return int(Decimal(amount) * MICRO)


def make_request(model: str) -> dict[str, Any]:
    rows = []
    for day in DATES:
        if day == FIRST:
            snapshot = ("99977.20", 76_000, 9_000)
        elif day == EQUALITY:
            snapshot = (119_886, "95908.80", "11988.60")
        elif day in BREACH_DATES[model]:
            snapshot = EXCEEDING[BREACH_DATES[model][day]]
        elif day < SECOND:
            snapshot = NORMAL[model][0]
        elif day < THIRD:
            snapshot = NORMAL[model][1]
        else:
            snapshot = NORMAL[model][2]
        buy, sell = TRADE_TOTALS[model].get(day, (0, 0))
        nav, equity, largest = map(micro, snapshot)
        rows.append(dict(date=day, nav_micro=nav, equity_micro=equity, largest_micro=largest,
                         buy_micro=micro(buy), sell_micro=micro(sell)))
    return dict(op="exposure", model=model, regime="0", complete=True, rows=rows)


def concentration_bound(row):
    nav, equity, largest = (row[key] for key in ("nav_micro", "equity_micro", "largest_micro"))
    allowed = nav // 10
    if largest <= allowed:
        minimum = maximum = 0
    else:
        minimum = 1 if allowed else (equity + largest - 1) // largest
        maximum = 1 + (equity - largest) // (allowed + 1)
    return dict(date=row["date"], nav_micro=nav, equity_micro=equity, largest_micro=largest,
                equity_fraction=str(Fraction(equity, nav)), largest_fraction=str(Fraction(largest, nav)),
                equity_breach=5 * equity > 4 * nav, issue_breach=10 * largest > nav,
                min_issues_above_10pct=minimum, max_issues_above_10pct=maximum)


def bound_examples(request):
    dates = (FIRST, EQUALITY, "2020-01-23", "2020-01-24", "2020-01-31")
    points = {row["date"]: row for row in request["rows"]}
    table = [concentration_bound(points[day]) for day in dates]
    witness = {
        "minimum": [13_000, *([12_500] * 7), "522.80"],
        "maximum": [13_000, *(["12500.01"] * 7), "522.73"],
    }
    return {
        "closing_bounds": table,
        "same_totals": [
            {"case": case, "date": dates[-1],
             "values_micro": {f"SYNTHETIC_{i:02d}": micro(value) for i, value in enumerate(values, 1)}}
            for case, values in witness.items()
        ],
    }
