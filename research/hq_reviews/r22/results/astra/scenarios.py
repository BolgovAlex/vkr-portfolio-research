"""Восстановление совместных сценариев на момент решения"""
import math
import struct
from datetime import date
from fractions import Fraction as Q

from common import (HERE, DAYS, HOLDINGS, MARKS, MODELS, NEXT, STATE, amount, digest,
                    issue_map, read_json, require, rows, same_keys)


def interpolate(u, quantiles, rounding):
    a, b, d = quantiles
    knots = (0., .05, .5, .95, 1.)
    values = (max(-1., a-(b-a)/6), a, b, d, d+(d-b)/6)
    if u in knots:
        return values[knots.index(u)]
    i = next(i for i in range(4) if knots[i] < u < knots[i+1])
    slope = (values[i+1]-values[i])/(knots[i+1]-knots[i])
    delta = u-knots[i]
    if rounding == "separate":
        product = slope*delta
        return values[i]+product
    return float(Q(values[i])+Q(slope)*Q(delta))


def matrices(key, forecast):
    model, day = key
    ids = forecast["ids"]
    require(forecast["signal"] == day and len(ids) == len(set(ids)) == 16, key, "ordered universe")
    method = MODELS[model]
    require(list(forecast["forecasts"]) == [method],
            key, "wrong or extra forecast")
    dates, end = forecast["training_dates"], forecast["last_train_exit"]
    spans, ranks = forecast["intervals"], forecast["ranks"]
    require(len(dates) == 2 and dates[0] <= dates[1] < end < day, key, "training cutoff")
    require(len(spans) == len(ranks) == 60 and amount(forecast["weight"], key) == Q(1, 60),
            key, "scenario count or weight")
    require(len({t[0] for t in spans}) == 60 and spans == sorted(spans) and
            max(t[2] for t in spans) == end, key, "rank order or horizon")
    for j, (d, a, b) in enumerate(spans):
        require(d < a < b < day, key+(j,), "rank exit not before signal")
        for t in (d, a, b, dates[0], dates[1], end):
            require(date.fromisoformat(t).isoformat() == t, key+(j,), "invalid date")
    valid = lambda x: type(x) in (float, int) and math.isfinite(x)
    require(all(len(row) == len(ids) and all(valid(u) for u in row) for row in ranks),
            key, "rank shape")
    params = forecast["forecasts"][method]
    require(len(params) == 16, key, "forecast length")
    for j, col in enumerate(zip(*ranks)):
        require(sorted(col) == [(k+.5)/60 for k in range(60)], key+(ids[j],), "rank grid")
        triple = params[j]
        require(len(triple) == 3 and all(valid(x) for x in triple)
                and -1 <= triple[0] <= triple[1] <= triple[2], key+(ids[j],), "simple-return quantiles")
    result = {}
    for mode in ("separate", "once"):
        matrix = [[interpolate(u, q, mode) for u, q in zip(row, params)] for row in ranks]
        require(all(math.isfinite(x) and x >= -1 for row in matrix for x in row), key, "return units")
        raw = struct.pack("<960d", *(x for row in matrix for x in row))
        result[mode] = dict(sha256=digest(raw), rows=matrix)
    return result


def state(folder, key, balance, ids):
    model, day = key
    marks = issue_map(rows(folder/"marks.csv", MARKS), key)
    held = issue_map(rows(folder/"holdings.csv", HOLDINGS), key)
    for k, row in marks.items():
        require(row["signal"] == day and row["signal_at_utc"] == day+"T23:00:00+00:00" and
                row["next_session"] == NEXT[day] and row["active"] in ("0", "1")
                and amount(row["mark_usd"], key+(k,)) > 0, key+(k,), "mark or session")
    active = {k for k, row in marks.items() if row["active"] == "1"}
    same_keys(key, active, ids, "active issue")
    outside = sorted(set(held)-active)
    same_keys(key, held, active.union(outside), "holding")
    positions = {}
    for k in ids+outside:
        row, item = held[k], key+(k,)
        require((row["model"], row["signal"]) == key, item, "holding identity")
        n, p = amount(row["held_shares"], item), amount(row["mark_usd"], item)
        require(n >= 0 and n.denominator == 1 and (k in active or n > 0), item, "quantity or exit")
        require(k in marks and p == amount(marks[k]["mark_usd"], item), item, "dated price")
        positions[k] = (int(n), p)
    nav, cash, unsettled, rights = [amount(balance[k], key) for k in STATE[2:]]
    require(nav > 0 and min(cash, unsettled, rights) >= 0 and
            nav == cash+unsettled+rights+sum(n*p for n, p in positions.values()), key, "NAV identity")
    require(day != DAYS[0] or (nav, cash, unsettled, rights) == (100000, 100000, 0, 0),
            key, "initial balance")
    return positions, nav


def load(folder):
    expected = ("forecast.json", "holdings.csv", "marks.csv", "state.csv")
    same_keys((folder.name,), [p.name for p in folder.iterdir()], expected, "input", "UNKNOWN")
    for p in folder.iterdir():
        require(p.is_file() and not p.is_symlink(), (p.name,), "not a regular input")
    balances = list(rows(folder/"state.csv", STATE))
    require(len(balances) == 1, (folder.name,), "single balance")
    balance = balances[0]
    key = balance["model"], balance["signal"]
    require(key[0] in MODELS and key[1] in DAYS, key, "book or signal")
    f = read_json(folder/"forecast.json")
    positions, nav = state(folder, key, balance, f["ids"])
    mats = matrices(key, f)
    hashes = {name: digest((folder/name).read_bytes()) for name in expected}
    # Только хеши входов, никаких данных о решении
    kit = read_json(HERE/"inputs.json")["kit_sha256"]
    for name in expected:
        require(hashes[name] == kit["_".join(key)+"/"+name], key+(name,), "input SHA-256")
    return key, f["ids"], positions, nav, mats, hashes


def problem(ids, positions, nav, matrix, current):
    fractions = [n*p/nav for n, p in positions.values()]
    if current == "binary64":
        fractions = [Q(float(v)) for v in fractions]
    return [[Q(v) for v in row] for row in matrix], fractions[:len(ids)], sum(fractions[len(ids):], Q(0))
