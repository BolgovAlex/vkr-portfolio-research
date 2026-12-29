"""Чтение двух готовых проекций и оценка на известной паре"""

import csv
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction as Q
from itertools import combinations
from operator import itemgetter

KEY = ("year", "signal", "i", "j", "security_i", "security_j")
pair_key = itemgetter(*KEY)
date_key = itemgetter("year", "signal")
YEARS = ("2019", "2020", "2021")
REPLACEMENT = "2021-08-31"


def check(condition, message):
    if not condition:
        raise ValueError(f"STOP: {message}")


def probability(row, method):
    wins, ties, numerator = (int(row[method + "_" + field]) for field in ("wins", "ties", "numerator"))
    check(min(wins, ties) >= 0 and wins + ties <= 60 and numerator == 2*wins + ties,
          f"{method} scenarios {pair_key(row)}")
    return Q(numerator, 120)


def projection(path):
    data = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            row["i"], row["j"] = int(row["i"]), int(row["j"])
            key = pair_key(row)
            check(key not in data and 1 <= row["i"] < row["j"] <= 16, key)
            data[key] = row
    return data


def forecasts(shared):
    return {k: (probability(r, "h"), probability(r, "b"))
            for k, r in projection(shared / "forecasts.csv").items()}


def winner(a, b):
    return "I" if a > b else "J" if a < b else "TIE"


def brier(p, result):
    if result == "I":
        return (1-p)**2
    if result == "J":
        return p**2
    if result == "TIE":
        return (p**2 + (1-p)**2) / 2
    raise ValueError(result)


def credit(p, result):
    if result == "TIE" or p == Q(1, 2):
        return Q(1, 2)
    return Q(int((p > Q(1, 2)) == (result == "I")))


def evaluate(row, h, b):
    yi, yj = (Q(row[f]) if row[f] else None for f in ("y_i", "y_j"))
    check(all(x is None or x >= -1 for x in (yi, yj)), pair_key(row))
    status, result = row["status"], row["winner"]
    hs = bs = delta = hc = bc = None
    if status == "NO_HORIZON":
        check(yi is None and yj is None and not result
              and not any(row[f] for f in ("entry", "exit", "sessions")), pair_key(row))
        reason = "NO_HORIZON"
    else:
        check(date.fromisoformat(row["signal"]) < date.fromisoformat(row["entry"])
              < date.fromisoformat(row["exit"]) and int(row["sessions"]) > 0, pair_key(row))
        if yi is None or yj is None:
            check(status == "UNKNOWN" and not result, pair_key(row))
            reason = "MISSING_Y_" + ("I" if yi is None else "") + ("J" if yj is None else "")
        else:
            check(status == "CONDITIONAL" and result == winner(yi, yj), pair_key(row))
            reason = ""
            hs, bs = brier(h, result), brier(b, result)
            delta = bs - hs
            hc, bc = credit(h, result), credit(b, result)
    return dict(zip(KEY, pair_key(row)), status=status, winner=result, h_score=hs, b_score=bs,
                delta=delta, h_credit=hc, b_credit=bc, reason=reason,
                h_spread2=(h - Q(1, 2))**2, b_spread2=(b - Q(1, 2))**2,
                entry=row["entry"], exit=row["exit"], sessions=row["sessions"],
                h_numerator=int(h*120), b_numerator=int(b*120), y_i=yi, y_j=yj)


def inventory(rows):
    by_id = {}
    for row in rows:
        for side in ("i", "j"):
            ordinal = row[side]
            value = (row["security_" + side], row["y_" + side])
            check(by_id.setdefault(ordinal, value) == value, f"inconsistent {ordinal}")
    check(len({s for s, _ in by_id.values()}) == len(by_id), "duplicate issue")
    return dict(sorted(by_id.items()))


def load(shared):
    predictions = forecasts(shared)
    outcomes = projection(shared / "outcomes.csv")
    check(predictions.keys() == outcomes.keys(), "forecast/outcome keys")
    groups = defaultdict(list)
    for k in sorted(predictions):
        groups[k[:2]].append(evaluate(outcomes[k], *predictions[k]))
    check(Counter(y for y, _ in groups) == {year: 12 for year in YEARS}, "calendar")
    no_horizon = set()
    for k, rows in groups.items():
        check([(r["i"], r["j"]) for r in rows] == list(combinations(range(1, 17), 2)), k)
        check(len({(r["entry"], r["exit"], r["sessions"]) for r in rows}) == 1, k)
        inventory(rows)
        if rows[0]["status"] == "NO_HORIZON":
            no_horizon.add(k)
    check(no_horizon == {max(k for k in groups if k[0] == y) for y in YEARS}, "end of year")
    check(Counter(r["status"] for group in groups.values() for r in group)
          == {"CONDITIONAL": 3752, "UNKNOWN": 208, "NO_HORIZON": 360}, "status counts")
    return dict(groups)
