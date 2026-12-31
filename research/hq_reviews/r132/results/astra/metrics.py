"""Сопоставимые горизонты и агрегаты без раскрытия отдельных выпусков"""

import csv
import json
from math import fsum, isclose, log

from r132 import feed
from .chain import ENDPOINTS, START, UNKNOWN, require

PAIRS = ("B/H", "M/H", "E/H", "B/M", "B/E", "M/E")
TIE = 0.0001
NONE = "NONE"


def sign(d):
    return int(d > TIE) - int(d < -TIE)


def first(rows, field, key):
    return next((r[key] for r in rows if r[field]), NONE)


def segment(account, end):
    return [r for r in account.rows if r["end"] <= end]


def facts(book, rows):
    n = len(rows)
    peak = START
    dd = 0.0
    for row in rows:
        peak = max(peak, row["nav"])
        dd = max(dd, 1 - row["nav"] / peak)
    nav = rows[-1]["nav"]
    positive = sum(r["missing"] > 0 for r in rows)
    # Отдельные месячные доли не выдаются
    total_weight = fsum(r["missing"] for r in rows) if positive == 0 or positive >= 3 else UNKNOWN
    invested = fsum(r["invested"] for r in rows)
    targets = sum(r["targets"] for r in rows)
    changed = sum(r["changed"] for r in rows)
    ready = sum(r["ready"] for r in rows)
    dates = sum(r["changed"] > 0 for r in rows)
    return dict(book=book, end=rows[-1]["end"], status=rows[-1]["status"], months=n,
                nav=nav, cagr=(nav / START) ** (12/n) - 1, drawdown=dd,
                fees=fsum(r["fees"] for r in rows), turnover=fsum(r["turnover"] for r in rows),
                gap=max(r["gap"] for r in rows), cash_rule=n-ready,
                substitutions=positive, first_flat=first(rows, "missing", "end"),
                sum_missing_weight=total_weight,
                missing_share=total_weight / invested if invested and total_weight != UNKNOWN else UNKNOWN,
                targets=targets, changed=changed, changed_share=changed/targets if targets else UNKNOWN,
                first_difference=first(rows, "changed", "day"), ready=ready, changed_dates=dates,
                date_share=dates/ready if ready else UNKNOWN,
                l1_per_signal=fsum(r["l1"] for r in rows) / ready if ready else UNKNOWN)


def endpoints(run):
    result = {}
    for end in ENDPOINTS:
        for book, account in run.books.items():
            rows = segment(account, end)
            if rows and rows[-1]["end"] == end:
                result[end, book] = facts(book, rows)
    return result


def control_rows(result):
    fields = ("months", "nav", "substitutions")
    return [dict(book=b, end=end, **{k: result.get((end, b), {}).get(k, UNKNOWN) for k in fields})
            for end in ENDPOINTS for b in feed.BOOKS]


def check_control(run, folder):
    require(not run.stops(), "CONTROL_STOP")
    with (folder / "calendar.csv").open(encoding="utf-8", newline="") as stream:
        calendar = list(csv.DictReader(stream))
    actual = [dict(book=b, day=r["day"], end=r["end"], ready=str(bool(r["ready"])),
                   prior=r["prior"], status=r["status"], missing=str(int(r["missing"] > 0)))
              for b, account in run.books.items() for r in account.rows]
    require(actual == calendar, "CONTROL_CALENDAR")
    original = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    results = endpoints(run)
    nav_errors = []
    for end, name in zip(ENDPOINTS, ("strict", "flat"), strict=True):
        expected = original[name]
        for b in feed.BOOKS:
            ref, fact = expected["books"][b], results[end, b]
            require(ref["last"] == end and ref["months"] == expected["months"] == fact["months"],
                    "HORIZON")
            for key in ("nav", "cagr", "drawdown", "fees", "turnover", "gap", "cash_rule", "substitutions"):
                require(isclose(fact[key], ref[key], rel_tol=1e-9, abs_tol=1e-12), "CONTROL_" + key)
            nav_errors.append(abs(fact["nav"] / ref["nav"] - 1))
    rows = [r for acc in run.books.values() for r in acc.rows]
    return dict(checked=len(rows), max_relative_open=max(r["nav_error"] for r in rows),
                max_relative_end=max(nav_errors), max_share_error=max(r["weight_error"] for r in rows),
                max_balance_error=max(r["balance"] for r in rows))


def summaries(control, variant):
    base, tail = endpoints(control), endpoints(variant)
    records = []
    for (end, book), ref in base.items():
        records.append(dict(version="R131", **ref))
        item = tail.get((end, book))
        if item is None:
            item = dict.fromkeys(ref, UNKNOWN)
            item.update(book=book, end=end, status="STOP")
        records.append(dict(version="LIMIT", **item))
    for item in records:
        ref = base[item["end"], item["book"]]
        for key in ("nav", "cagr", "drawdown", "fees", "turnover"):
            item["delta_" + key] = item[key] - ref[key] if item[key] != UNKNOWN else UNKNOWN
    return records


def dpath(run, pair, end):
    left, right = pair.split("/")
    a, b = [segment(run.books[book], end) for book in (left, right)]
    return [(x["end"], 10000 * log(x["nav"] / y["nav"])) for x, y in zip(a, b)]


def pair_table(control, variant):
    table = []
    for end in ENDPOINTS:
        for pair in PAIRS:
            base = dpath(control, pair, end)
            test = dpath(variant, pair, end)
            full = bool(test and test[-1][0] == end)
            changes = [day for (day, x), (_, y) in zip(base, test) if sign(x) * sign(y) == -1]
            status = "FLAT" if any(segment(run.books[b], end)[-1]["status"] == "FLAT"
                                   for b in pair.split("/") for run in (control, variant)
                                   if run.books[b].rows) else "STRICT"
            d0 = base[-1][1]
            d1 = test[-1][1] if full else UNKNOWN
            table.append(dict(end=end, pair=pair, status=status if full else "STOP",
                              variants=1, completed=int(full), stops=int(not full),
                              months_compared=len(test), control_bp=d0, limited_bp=d1,
                              effect_bp=test[-1][1]-d0 if full else UNKNOWN,
                              reversed=int(sign(d0)*sign(d1) == -1) if full else UNKNOWN,
                              reversed_closes=len(changes),
                              first_reversal=changes[0] if changes else (NONE if full else UNKNOWN)))
    return table


def scenario_table(run):
    table = []
    for end in ENDPOINTS:
        for source in ("H", "B"):
            entries = [(day, data[source]) for day, close, data in run.measures if close <= end]
            if not entries:
                continue
            count = {k:sum(r[k] for _, r in entries) for k in
                     ("cells", "low", "high", "up", "down", "columns", "pairs", "comparable")}

            def mean(key, by):
                n = count[by]
                return fsum(r[key] for _, r in entries) / n if n else UNKNOWN

            changed = count["up"] + count["down"]
            row = dict(end=end, source=source, signals=len(entries), **count,
                       changed=changed, changed_share=changed/count["cells"],
                       first_change=next((d for d, r in entries if r["up"] + r["down"]), NONE),
                       mean_abs_change=mean("absolute", "cells"),
                       mean_abs_delta_corr=mean("abs_rho", "comparable"))
            for key, by in (("value", "cells"), ("sd", "columns"), ("cov", "pairs"), ("rho", "comparable")):
                p, q = (mean(key + str(i), by) for i in (0, 1))
                row.update({key + "_base": p, key + "_limit": q,
                            key + "_delta": q - p if isinstance(q, float) and isinstance(p, float) else UNKNOWN})
            table.append(row)
    return table
