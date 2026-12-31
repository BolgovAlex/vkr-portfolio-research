"""Счетчики общей истории, обучения и фактического допуска"""

import json
from collections.abc import Iterator
from itertools import groupby
from math import isclose

from .api import describe, failures, month, require, ym

CASES = ("READY", "J16_ONLY", "B_ONLY", "BOTH")
NONE = "NONE"


def inspect_day(job, orders, nodes, books):
    """Сформировать только открытые строки, проверив и локальные ответы"""
    signals, public = [], {}
    historical = None
    for book in books:
        answer = describe(job, orders[book], nodes, book)
        json.dumps(answer, allow_nan=False)
        row, private = answer["public"], answer["private"]
        items = private["items"]
        require([i["key"] for i in items] == list(job["keys"]), "ORDER_OF_ITEMS")
        require([i["x"] for i in items] == list(orders[book]["x"]), "WEIGHTS")
        if book == "H" and row["ready"]:
            historical = [i["scenarios"] for i in items]
        if book == "M" and row["ready"]:
            require([i["scenarios"] for i in items] == historical, "SHARED_MATRIX")
        if book == "E" and row["ready"]:
            require(all(isclose(i["y"], .8 / row["eligible"], rel_tol=0, abs_tol=1e-10)
                        for i in items), "EQUAL")
        public[book] = row
        prior = orders[book]["prior"]
        require(prior in ("STRICT", "FLAT"), "PRIOR")
        signals.append(dict(day=job["day"], book=book, ready=int(row["ready"]),
                            eligible=row["eligible"], positive=row["positive"], prior=prior))

    h = public["H"]
    flags = failures(h["size"], h["common"], h["good"])
    joint_fail = flags["small"] or flags["short"]
    case = CASES[int(joint_fail) + 2 * int(flags["training"])]
    require(h["ready"] == (case == "READY"), "BREAKDOWN")
    counts = dict(day=job["day"], end=job["end"], size=h["size"], common=h["common"],
                  good=h["good"], ready=int(h["ready"]), eligible=h["eligible"],
                  empty=int(h["size"] == 0), small=int(flags["small"]), short=int(flags["short"]),
                  training=int(flags["training"]), reason=case,
                  any_stock=int(any(item["positive"] > 0 for item in signals)),
                  all_stock=int(all(item["positive"] > 0 for item in signals)))
    return signals, counts


def stats(group) -> dict:
    used = [r for r in group if r["ready"]]
    return dict(months=len(group), ready=len(used), cash=len(group)-len(used),
                j16_pass=sum(r["reason"] in ("READY", "B_ONLY") for r in group),
                b_pass=sum(not r["training"] for r in group),
                empty=sum(r["empty"] for r in group), small=sum(r["small"] for r in group),
                short_nonempty=sum(r["short"] for r in group),
                raw_common_below36=sum(r["common"] < 36 for r in group),
                j16_only=sum(r["reason"] == "J16_ONLY" for r in group),
                b_only=sum(r["reason"] == "B_ONLY" for r in group),
                both=sum(r["reason"] == "BOTH" for r in group),
                common_all=sum(r["common"] for r in group),
                common_used=sum(r["common"] for r in used),
                common_min=min((r["common"] for r in used), default=None),
                common_max=max((r["common"] for r in used), default=None),
                good_all=sum(r["good"] for r in group), good_used=sum(r["good"] for r in used),
                feature_rows=sum(r["eligible"] for r in used),
                any_stock=sum(r["any_stock"] for r in group), all_stock=sum(r["all_stock"] for r in group))


def years(rows) -> Iterator[dict]:
    for year, source in groupby(rows, lambda r:r["end"][:4]):
        group = list(source)
        first = next((r for r in group if r["ready"]), None)
        left, right = month(group[0]["day"]), month(group[-1]["day"])
        values = stats(group)
        yield dict(year=int(year), first_signal=group[0]["day"], last_signal=group[-1]["day"],
                   first_ready=first["day"] if first else NONE,
                   first_ready_close=first["end"] if first else NONE,
                   feature_lookback_ym=ym(left-73), first_pair_start_ym=ym(left-61),
                   first_pair_end_ym=ym(left-60), last_pair_end_ym=ym(right-1),
                   full_ready=int(values["ready"] == 12), **values)


def runs(rows, by_reason=False) -> Iterator[dict]:
    """Разбить по смежным сигналам, не склеивая через месяцы с допуском"""
    def label(r):
        if by_reason:
            return r["reason"]
        return "READY" if r["ready"] else "CASH"

    for label_value, source in groupby(rows, label):
        group = list(source)
        if label_value == "READY":
            continue
        yield dict(start=group[0]["day"], last=group[-1]["day"],
                   first_close=group[0]["end"], end=group[-1]["end"],
                   reason=label_value, **stats(group))


def phases(rows, block):
    """Показать, как менялась одна и та же причина при появлении первых кандидатов"""
    group = [r for r in rows if block["start"] <= r["day"] <= block["last"]]
    result = []
    for (reason, empty), dates in groupby(group, lambda r: (r["reason"], r["empty"])):
        dates = list(dates)
        part: dict = dict(first=dates[0]["day"], last=dates[-1]["day"], months=len(dates),
                          reason=reason, empty=empty)
        for key in ("size", "common", "good"):
            part[key + "_min"] = min(d[key] for d in dates)
            part[key + "_max"] = max(d[key] for d in dates)
        result.append(part)
    return result


def calendar_counts(rows, observed):
    """Календарные месяцы считаются однократно даже при пересечении окон"""
    t = [month(r["day"]) for r in rows]
    possible_ends = {s-k for s in t for k in range(1, 61)}
    possible_starts = {s-1 for s in possible_ends}
    feature_months = {s-k for s in possible_starts for k in range(13)}
    actual = {month(day) for day in observed}
    require(actual <= possible_ends, "HISTORY_RANGE")
    for year in range(min(feature_months)//12, month(rows[-1]["end"])//12 + 1):
        block = set(range(year*12, year*12+12))
        closes = [r for r in rows if int(r["end"][:4]) == year]
        yield dict(year=year, feature_calendar=len(block & feature_months),
                   pair_starts=len(block & possible_starts), pair_ends=len(block & possible_ends),
                   used_common_ends=len(block & actual), signals=len(block.intersection(t)),
                   transitions=len(closes), active=sum(r["ready"] for r in closes),
                   full_active=int(sum(r["ready"] for r in closes) == 12))
