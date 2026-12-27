"""Годовые границы сохраненных книг. Не достраивает отсутствующие исполнения"""

from bisect import bisect_left
from collections import Counter
from datetime import date
from fractions import Fraction as Q
from itertools import pairwise
from math import prod

from metrics import PAIRS, compare, flags, log_bp, segment, usd

METHODS = {"B": ("kelly", "boosted_market"), "H": ("kelly", "history"),
           "M": ("markowitz", "history")}
SIZES = {"2019": 253, "2020": 254, "2021": 253}


def require(ok, code):
    if not ok:
        raise ValueError(code)


def index(rows, field):
    result = {}
    for r in rows:
        key = r[field]
        require(key is not None and key != "" and key not in result, "DUPLICATE_OR_BLANK_" + field)
        result[key] = r
    return result


def first_fills(dates, signals, packets, fills):
    """Связь по окну после сигнала и проверка ближайшей сессии по календарю книги"""
    packet = index(packets, "date")
    require(sorted(packet) == signals and all(d in dates[:-1] for d in signals), "PACKET_SIGNAL")
    observed = {s: Counter() for s in signals}
    for r in fills:
        d = r["date"]
        j = bisect_left(signals, d) - 1
        require(j >= 0 and d in dates and int(r["field_3"]) != 0, "FILL_WINDOW")
        observed[signals[j]][d] += 1
    results = []
    for s in signals:
        rows = observed[s]
        expected = dates[dates.index(s)+1]
        actual = min(rows, default="")
        reason = ""
        if not actual:
            reason = "NO_FILL"
        elif actual != expected:
            reason = "NOT_NEXT_SESSION"
        elif len(rows) != 1:
            reason = "MULTIPLE_DATES"
        else:
            require(sum(rows.values()) <= int(packet[s]["lines"]), "FILL_COUNT")
        results.append(dict(signal=s, next_session=expected, first_fill=actual,
                            last_fill=max(rows, default=""), fills=sum(rows.values()),
                            status="UNKNOWN" if reason else "OK", reason=reason))
    return results


def validate_year(tables, year):
    start, end = f"{int(year)-1}-12-31", year + "-12-31"
    data = {name: [r for r in rows if r["year"] == year] for name, rows in tables.items()}
    for rows in data.values():
        require({r["model"] for r in rows} == set(METHODS), "BOOK_SET")
    books = index(data["books"], "model")
    fields = index(data["fields"], "model")
    nav, executions, audit = {}, {}, []
    for model, choice in METHODS.items():
        one = {k: [r for r in v if r["model"] == model] for k, v in data.items()}
        book, field = books[model], fields[model]
        require((book["method"], book["forecast"]) == choice and book["order_policy"] == "standard",
                "POLICY_" + model)
        status = book["status"]
        require(status == field["source_status"] and status == ("ABSENT" if year == "2020" else "complete"),
                "SOURCE_STATUS_" + model)
        require(field["paired_fields"] == "MATCH", "FIELDS_" + model)
        daily = index(one["daily"], "date")
        dates = sorted(daily)
        require(len(dates) == SIZES[year] and dates[0] == start and dates[-1] == end and
                all(date.fromisoformat(d).isoformat() == d for d in dates), "INCOMPLETE_YEAR_" + model)
        require((field["first"], field["last"]) == (start, end) and
                len(dates) == int(field["dates"]) == int(book["summary_sessions"]) ==
                int(book["accounting_independent_daily_nav_marks"]), "DATE_COUNT_" + model)
        values = {d: Q(daily[d]["nav_usd"]) for d in dates}
        require(min(values.values()) > 0 and values[start] == 100_000, "NAV_START_" + model)
        require(values[end] == Q(book["summary_terminal_nav_usd"]) == Q(book["accounting_terminal_nav_usd"]),
                "NAV_END_" + model)
        growth = log_bp(values[end] / values[start])
        require(abs(Q(growth) - 10_000 * Q(book["summary_log_growth"])) <= Q(51, 10**10),
                "SUMMARY_LOG_" + model)
        nav[model] = values
        sig = index(one["signals"], "signal")
        require(len(sig) == int(field["signals"]) == int(book["accounting_independent_signal_batches"]) == 12
                and min(sig) == start and all(s in values and Q(sig[s]["nav_usd"]) == values[s] for s in sig),
                "SIGNAL_GRID_" + model)
        require(len(one["fills"]) == int(field["fills"]) == int(book["summary_filled_lines"]),
                "FILL_COUNT_" + model)
        found = first_fills(dates, sorted(sig), one["packets"], one["fills"])
        executions[model] = found
        audit.append(dict(year=year, model=model, source_status=status, field_status=field["paired_fields"],
                          archive_nav="OK", observations=len(dates), start=start, end=end,
                          start_usd=usd(values[start]), end_usd=usd(values[end]), log_bp=growth,
                          signals=len(sig), fills=len(one["fills"]), valid_boundaries=sum(
                              r["status"] == "OK" for r in found),
                          admission_new_version=field["admission_new_version"]))
    require(all(list(v) == list(nav["B"]) for v in nav.values()), "DIFFERENT_DAILY_DATES")
    return nav, executions, audit


def boundaries(executions, pair):
    x, y = pair.split("-")
    result = []
    for i, (a, b) in enumerate(zip(executions[x], executions[y], strict=True), 1):
        reasons = []
        if a["signal"] != b["signal"]:
            reasons.append("SIGNAL_MISMATCH")
        for model, item in ((x, a), (y, b)):
            if item["status"] != "OK":
                reasons.append(model + "_" + item["reason"])
        if a["first_fill"] != b["first_fill"]:
            reasons.append("FILL_DATE_MISMATCH")
        result.append(dict(packet=i, x_signal=a["signal"], y_signal=b["signal"],
                           x_first=a["first_fill"], y_first=b["first_fill"],
                           status="UNKNOWN" if reasons else "OK", reason=" ".join(reasons)))
    return result


def decompose(nav, pair, matches):
    dates = sorted(nav["B"])
    year = segment(nav, pair, dates[0], dates[-1])
    year.update(flags(year["ratio"]))
    for b in matches:
        if b["status"] != "OK":
            year.update(split_status="UNKNOWN", first_bad_packet=b["packet"], split_reason=b["reason"])
            return year, []
    cuts = [b["x_first"] for b in matches]
    require(len(cuts) == 12 and cuts == sorted(set(cuts)), "EXECUTION_ORDER")
    outer = [dates[0], *cuts, dates[-1]]
    parts = []
    for i, (s, t) in enumerate(pairwise(outer)):
        kind = "opening" if i == 0 else "closing" if i == 12 else "complete"
        part = segment(nav, pair, s, t)
        parts.append(dict(i=i, kind=kind, sessions=dates.index(t)-dates.index(s),
                          sign=compare(part["ratio"], 1), **part))
    inner = segment(nav, pair, cuts[0], cuts[-1])
    require(prod(r["ratio"] for r in parts[1:-1]) == inner["ratio"] and
            prod(r["ratio"] for r in parts) == year["ratio"] and
            sum(Q(r["gap_change_usd"]) for r in parts) == Q(year["gap_change_usd"]),
            "SEGMENT_IDENTITY")
    residual = sum(Q(r["log_gap_bp"]) for r in parts) - Q(year["log_gap_bp"])
    require(abs(residual) <= Q(14, 10**15), "LOG_IDENTITY")
    edge = parts[0]["ratio"] * parts[-1]["ratio"]
    before_last = parts[0]["ratio"] * inner["ratio"]
    after_first = inner["ratio"] * parts[-1]["ratio"]
    inner_sign = compare(inner["ratio"], 1)
    year.update(split_status="OK", first_bad_packet="", split_reason="",
                first_fill=cuts[0], last_fill=cuts[-1], opening_bp=parts[0]["log_gap_bp"],
                inner_bp=inner["log_gap_bp"], inner_mean_bp=log_bp(inner["ratio"], 11),
                inner_ratio=inner["ratio"], inner_sign=inner_sign, inner_positive=sum(
                    r["sign"] > 0 for r in parts[1:-1]), closing_bp=parts[-1]["log_gap_bp"],
                edges_bp=log_bp(edge), excluding_opening_bp=log_bp(after_first),
                excluding_closing_bp=log_bp(before_last), edges_change_sign=inner_sign != year["sign"],
                product_identity=True, printed_residual_bp=format(residual, ".15f"))
    return year, parts
