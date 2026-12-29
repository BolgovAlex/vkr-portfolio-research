"""Области победы, точные пороги и исключение блоков исходной очереди."""

from collections import Counter
from fractions import Fraction as Q
from itertools import combinations

from geometry import METHODS, cells, partition, sensitivity, winners
from inputs import KEY, Case, require

GROUPS = ("ALL", "CASH_ONLY", "UNKNOWN")


def join(items):
    return "|".join(sorted(items))


def error(case, method):
    return 10000 * abs(case.estimates[method] / case.candidate - 1)


def outcome(values):
    best = min(values.values())
    return tuple(sorted(k for k, v in values.items() if v == best))


def interval(cell, prefix, reason):
    if cell is None or cell.first is None:
        state, lo, hi = "EMPTY", None, None
        if cell is not None:
            reason = cell.reason
    else:
        state, lo, hi = cell.state, cell.first, cell.last
        reason = "NO_UPPER_LIMIT" if hi is None else "OK"
    return {prefix + "_state": state, prefix + "_first_cent": lo,
            prefix + "_last_cent": hi, prefix + "_reason": reason}


def pairs(case):
    for a, b in combinations(sorted(case.estimates), 2):
        subset = {name: case.estimates[name] for name in (a, b)}
        catalog = cells(subset)
        regs = partition(catalog)
        levels = {cell.names: cell for cell in catalog}
        x, y = subset[a], subset[b]
        current = winners(regs, case.candidate)
        yield dict(case.fields(), method_a=a, method_b=b, a_cents=x, b_cents=y,
                   midpoint_cents=(x+y)/2 if x != y else None,
                   relation="COINCIDENT" if x == y else "DISTINCT",
                   **interval(levels.get((a,)), "a", "COINCIDENT"),
                   **interval(levels.get((a, b)), "tie", "BETWEEN_CENTS"),
                   **interval(levels.get((b,)), "b", "COINCIDENT"),
                   candidate_cents=case.candidate, winners=join(current))


def method_rows(case, catalog, old):
    sole = {cell.names[0]: cell for cell in catalog if len(cell.names) == 1}
    for method in METHODS:
        available = method in case.estimates
        row = dict(case.fields(), method=method, estimate_cents=case.estimates.get(method),
                   price_status=case.status, candidate_cents=case.candidate,
                   available=int(available), reason="OK" if available else "NO_FIVE_PRICES",
                   candidate_error_bp=error(case, method) if available else None,
                   candidate_winner=int(method in old) if available else None)
        if available:
            row.update(interval(sole.get(method), "sole", "COINCIDENT"))
        else:
            row.update(sole_state="UNAVAILABLE", sole_first_cent=None,
                       sole_last_cent=None, sole_reason="NO_FIVE_PRICES")
        yield row


def witnesses(case, scope, old, targets):
    """Минимум по всем допустимым целым ценам, оба свидетеля при симметрии."""
    c = case.candidate
    for kind in sorted(targets):
        if scope != "ALL" and kind not in ("CHANGE", "TIE", "STRICT"):
            continue
        hits = targets[kind]
        common = dict(case.fields(), scope=scope, criterion=kind, candidate_cents=c,
                      original=join(old))
        if not hits:
            yield dict(common, status="EMPTY", target_cent=None, target_winners="",
                       signed_cents=None, distance_cents=None, distance_pct=None,
                       reason="NO_SUCH_POSITIVE_CENT")
        for hit in hits:
            d = hit.cent - c
            yield dict(common, status="OK", target_cent=hit.cent, target_winners=join(hit.winners),
                       signed_cents=d, distance_cents=abs(d), distance_pct=Q(100*abs(d), c),
                       reason="AT_CANDIDATE" if d == 0 else "REACHED")


def sensitivity_row(case, old, targets):
    row: dict = dict(case.fields(), price_status=case.status, candidate_cents=case.candidate,
               available=join(case.estimates), winners=join(old))
    for kind, hits in targets.items():
        name = kind.lower()
        distance = abs(hits[0].cent-case.candidate) if hits else None
        row[name+"_cents"] = distance
        row[name+"_pct"] = Q(100*distance, case.candidate) if distance is not None else None
        row[name+"_reason"] = "OK" if hits else "NO_SUCH_POSITIVE_CENT"
    return row


def evaluate(case: Case):
    catalog = cells(case.estimates)
    regs = partition(catalog)
    old, targets = sensitivity(regs, case.candidate)
    direct = {m: error(case, m) for m in case.estimates}
    require(outcome(direct) == old, case.key, "REGION_DISAGREEMENT")
    result = {
        "regions": [dict(case.fields(), first_cent=cell.first, last_cent=cell.last,
                         winners=join(cell.names), kind=cell.kind, state=cell.state) for cell in regs],
        "cells": [dict(case.fields(), sequence=i, kind=cell.kind, methods=join(cell.names),
                       first_cent=cell.first, last_cent=cell.last, state=cell.state,
                       reason=cell.reason or ("NO_UPPER_LIMIT" if cell.last is None else "OK"),
                       level_or_midpoint_cents=(cell.middle if cell.kind == "MIDPOINT"
                                                else case.estimates[cell.names[0]]))
                  for i, cell in enumerate(catalog, 1)],
        "pairs": list(pairs(case)),
        "methods": list(method_rows(case, catalog, old)),
        "sensitivity": [sensitivity_row(case, old, targets)],
        "shifts": list(witnesses(case, "ALL", old, targets)),
    }
    for a, b in combinations(sorted(case.estimates), 2):
        pair = partition(cells({m:case.estimates[m] for m in (a, b)}))
        result["shifts"].extend(witnesses(case, join((a, b)), *sensitivity(pair, case.candidate)))
    return result


def compare(group):
    errors = [(error(c, "PREV"), error(c, "PEERS")) for c in group]
    n = len(group)
    if not n:
        return dict(n=0, prev_mae_bp=None, peers_mae_bp=None, gain_bp=None,
                    wins=0, ties=0, losses=0, leader="UNKNOWN", reason="NO_KEYS")
    prev, peers = (sum(seq, Q(0))/n for seq in zip(*errors))
    return dict(n=n, prev_mae_bp=prev, peers_mae_bp=peers, gain_bp=prev-peers,
                wins=sum(p < b for b, p in errors), ties=sum(p == b for b, p in errors),
                losses=sum(p > b for b, p in errors),
                leader="PEERS" if prev > peers else "PREV" if prev < peers else "TIE",
                reason="CANDIDATE_ONLY")


def omissions(group, scope):
    """Дата удаляется со всеми кодами, код со всеми его появлениями."""
    original = compare(group)
    for kind, index in (("DATE", 2), ("SECURITY", 3)):
        for value in sorted({c.key[index] for c in group}):
            dropped = [c for c in group if c.key[index] == value]
            remaining = [c for c in group if c.key[index] != value]
            if kind == "DATE":
                fields: dict = dict(zip(KEY, (*dropped[0].key[:3], ""), strict=True))
            else:
                fields = dict(zip(KEY, ("", "", "", value), strict=True))
            result = compare(remaining)
            yield dict(fields, scope=scope, omitted=kind, block=value, full_n=len(group),
                       removed=len(dropped), dropped_codes=join({c.key[3] for c in dropped}),
                       **result, changed=int(result["leader"] != original["leader"]))


def block_result(rows):
    low = min(r["gain_bp"] for r in rows)
    high = max(r["gain_bp"] for r in rows)
    return dict(blocks=len(rows), minimum_bp=low, maximum_bp=high,
                minimum_at=[r["block"] for r in rows if r["gain_bp"] == low],
                maximum_at=[r["block"] for r in rows if r["gain_bp"] == high],
                changed_at=[r["block"] for r in rows if r["changed"]])


def analyze(cases):
    tables = {}
    for case in sorted(cases, key=lambda x: x.key):
        for name, rows in evaluate(case).items():
            tables.setdefault(name, []).extend(rows)
    summary = {}
    removed = []
    for scope in GROUPS:
        group = [c for c in cases if scope == "ALL" or scope == c.status]
        sub = [r for r in tables["sensitivity"] if scope == "ALL" or r["price_status"] == scope]
        drops = list(omissions(group, scope))
        removed.extend(drops)
        summary[scope] = dict(compare(group), dates=len({c.key[2] for c in group}),
            securities=len({c.key[3] for c in group}), closest=Counter(r["winners"] for r in sub),
            by_date=block_result([r for r in drops if r["omitted"] == "DATE"]),
            by_security=block_result([r for r in drops if r["omitted"] == "SECURITY"]))
    tables["omissions"] = sorted(removed, key=lambda r: tuple(r[k] for k in (*KEY, "scope")))
    tables["comparison"] = [dict(dict.fromkeys(KEY, ""), scope=scope, **compare(
        [c for c in cases if scope in ("ALL", c.status)])) for scope in GROUPS]
    return tables, summary
