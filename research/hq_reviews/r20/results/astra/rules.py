"""Exact cell and common input invariants for the R20 prefix only."""
import csv
import json
import re
from fractions import Fraction as Q
from itertools import product

DATES = ("2019-12-31", "2020-01-31")
MODELS = ("H", "B", "M")
MODES = tuple(product(("separate", "once"), ("exact", "binary64")))
FEE = Q(3, 10000)
V, U = Q(4, 5), Q(1, 10)
OUTPUT = "expected_targets.csv"
HEADER = ("model", "signal", "security_id", "rule_status", "target_shares")
SCHEMAS = {
    "instruments": "model signal security_id held_shares mark_usd",
    "balances": "model signal nav_usd settled_usd",
    "kelly_evidence": ("model signal security_id classification face margin_min shares_lower "
                       "shares_upper sep_exact_lots sep_binary_lots once_exact_lots once_binary_lots"),
    "markowitz_evidence": ("signal security_id interpolation current_representation status "
                           "classification face_label hold_slack exact_target_fraction"),
}


class Rejected(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.detail = {"status": status, "key": list(key), "reason": reason}
        super().__init__(str(self.detail))


def need(ok, key, reason, status="STOP"):
    if not ok:
        raise Rejected(key, reason, status)


def number(value, key):
    need(type(value) in (str, int), key, "expected rational or decimal")
    try:
        return Q(value)
    except (ValueError, ZeroDivisionError, OverflowError) as err:
        raise Rejected(key, "invalid rational or decimal") from err


def whole(value, key):
    n = number(value, key)
    need(n.denominator == 1 and n >= 0, key, "expected nonnegative integer")
    return n.numerator


def current(held, price, nav, mode):
    c = held*price/nav
    return c if mode == "exact" else Q.from_float(float(c))


def choice(key, held, price, nav, cases):
    """Cases map (interpolation, representation) to (lo, hi, margin or None)."""
    need(set(cases) == set(MODES), key, "missing or extra representation", "UNKNOWN")
    need(type(held) is int and held >= 0 and price > 0 and nav > 0, key, "invalid state")
    intervals, margins = [], []
    for mode in MODES:
        l, h, slack = cases[mode]
        need(0 <= l <= h, key+mode, "negative or inverted certificate")
        if slack is not None:
            c = current(held, price, nav, mode[1])
            need(held > 0 and l <= c <= h, key+mode, "HOLD not at current position")
            need(slack > 0, key+mode, "no strict HOLD margin", "UNKNOWN")
            l = h = c  # Certified kink is stronger than its decimal enclosure.
            margins.append(slack)
        intervals.append((l*nav/price, h*nav/price))
    need(len(margins) in (0, 4), key, "contradictory HOLD claims", "UNKNOWN")
    low = min(a for a, _ in intervals)
    high = max(b for _, b in intervals)
    floors = [a//1 for a, _ in intervals]
    if margins:
        need(all(intervals[j] == (held, held) for j in (0, 2)), key, "exact HOLD mismatch")
        status, target = "HOLD", held
    else:
        target = low//1
        need(high < target+1, key, "no common half-open cell", "UNKNOWN")
        status = "CELL"
    proof = dict(low=low, high=high, margin=min(margins) if margins else None, floors=floors)
    return status, target, proof


def same_keys(key, actual, expected, what):
    a, b = set(actual), set(expected)
    if a != b:
        missing = b-a
        item = sorted(missing or a-b)[0]
        suffix = item if isinstance(item, tuple) else (item,)
        raise Rejected(key+suffix, ("missing " if missing else "unexpected ")+what,
                       "UNKNOWN" if missing and "evidence" in what else "STOP")


def table(directory, stem):
    name = stem+".csv"
    index = {}
    with (directory/name).open(encoding="utf-8", newline="") as stream:
        r = csv.reader(stream, strict=True)
        header = next(r, [])
        need(header == SCHEMAS[stem].split(), (name,), "header or duplicate field")
        for record in r:
            key = (name, r.line_num)
            need(len(record) == len(header), key, "field count")
            row = dict(zip(header, record))
            model, day = row.get("model", "M"), row["signal"]
            key = (model, day)
            if "security_id" in row:
                key += (row["security_id"],)
                need(re.fullmatch(r"CUSIP\.[0-9A-Z]{9}", key[2]), key, "CUSIP")
            if stem == "markowitz_evidence":
                key += (row["interpolation"], row["current_representation"])
            need(key not in index, key, "duplicate "+stem)
            index[key] = row
    return index


def document(directory, name):
    def unique(pairs):
        obj = {}
        for label, item in pairs:
            need(label not in obj, (name, label), "duplicate JSON key")
            obj[label] = item
        return obj

    def invalid(value):
        raise Rejected((name,), "nonfinite "+value)

    return json.loads((directory/name).read_bytes(), object_pairs_hook=unique, parse_constant=invalid)


def state_rows(tables):
    instruments, balances = tables["instruments"], tables["balances"]
    expected = [(p, day) for day in DATES for p in MODELS]
    same_keys((), balances, expected, "balance")
    same_keys((), (k[:2] for k in instruments), expected, "instrument state")
    same_keys((), tables["kelly_evidence"], (k for k in instruments if k[0] in "HB"), "Kelly evidence")
    same_keys((), tables["markowitz_evidence"],
              (k+mode for k in instruments if k[0] == "M" for mode in MODES), "M evidence")
    for key in expected:
        balance = balances[key]
        nav, cash = (number(balance[f], key) for f in ("nav_usd", "settled_usd"))
        need(nav > 0 and cash >= 0, key, "NAV or cash")
        positions = {}
        for k, row in instruments.items():
            if k[:2] == key:
                held = whole(row["held_shares"], k)
                price = number(row["mark_usd"], k)
                need(price > 0, k, "nonpositive mark")
                positions[k[2]] = (held, price)
        yield key, nav, cash, positions
