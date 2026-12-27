"""Границы допуска следующего закрытия для 192 пар рыночных цен"""

from collections import defaultdict
from datetime import date
from fractions import Fraction


BUFFERS_BP = (0, 100, 200, 500)
SIDES = ("buy", "sell")
BP_SCALE = 10_000


def _ceil_ratio(numerator, denominator):
    return -(-numerator // denominator)


def limit_cents(mark_cents, side, buffer_bp):
    """Цена лимита с округлением в консервативную сторону"""
    if side == "buy":
        return mark_cents * (BP_SCALE + buffer_bp) // BP_SCALE
    if side == "sell":
        return _ceil_ratio(mark_cents * (BP_SCALE - buffer_bp), BP_SCALE)
    raise ValueError(f"Unknown side {side}")


def _allows(close_cents, side, limit):
    return close_cents <= limit if side == "buy" else close_cents >= limit


def _adverse_bp(mark_cents, close_cents, side):
    difference = close_cents - mark_cents
    return Fraction(BP_SCALE * (difference if side == "buy" else -difference), mark_cents)


def _rational(value):
    if value.denominator == 1:
        return value.numerator
    return str(value)


def _limit_evidence(mark_cents, close_cents, side):
    adverse = _adverse_bp(mark_cents, close_cents, side)
    minimum = max(0, _ceil_ratio(adverse.numerator, adverse.denominator))
    at_minimum = limit_cents(mark_cents, side, minimum)
    preceding = limit_cents(mark_cents, side, minimum - 1) if minimum else None
    return {
        "adverse_bp": _rational(adverse),
        "min_buffer_bp": minimum,
        "limit_at_min_cents": at_minimum,
        "allows_at_min": _allows(close_cents, side, at_minimum),
        "preceding_buffer_bp": minimum - 1 if minimum else None,
        "preceding_limit_cents": preceding,
        "allows_at_preceding": _allows(close_cents, side, preceding) if preceding is not None else None,
    }


def _is_iso_date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _positive_integer(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        integer = int(value)
        if integer > 0:
            return integer
    return None


def _is_missing(value):
    return value in (None, "", "UNKNOWN")


def _index(rows, table):
    by_key, duplicates, issues = {}, set(), []
    for number, row in enumerate(rows, start=1):
        signal, security_id = row.get("signal"), row.get("security_id")
        if not _is_iso_date(signal) or not isinstance(security_id, str) or not security_id or security_id.strip() != security_id:
            issues.append({"key": f"{table}/{number}", "reason": "INVALID_PANEL_KEY"})
            continue
        key = (signal, security_id)
        if key in by_key:
            duplicates.add(key)
        else:
            by_key[key] = row
    return by_key, duplicates, issues


def _pair(key, before, after):
    pair = {
        "signal": key[0], "security_id": key[1],
        "ordinal": None, "date": None, "mark_cents": None, "close_cents": None,
        "source_next_status": None, "status": "OK", "reason": None,
    }
    problems = []
    if before is None:
        problems.append(("UNKNOWN", "SIGNAL_MARK_MISSING"))
    else:
        raw_ordinal = before.get("ordinal")
        pair["ordinal"] = _positive_integer(raw_ordinal)
        if pair["ordinal"] is None or pair["ordinal"] > 16:
            problems.append(("UNKNOWN", "SIGNAL_ORDINAL_UNKNOWN") if _is_missing(raw_ordinal)
                            else ("STOP", "INVALID_SIGNAL_ORDINAL"))
        raw_mark = before.get("mark_cents")
        pair["mark_cents"] = _positive_integer(raw_mark)
        if pair["mark_cents"] is None:
            problems.append(("UNKNOWN", "MARK_PRICE_UNKNOWN") if _is_missing(raw_mark)
                            else ("STOP", "INVALID_MARK_PRICE"))
    if after is None:
        problems.append(("UNKNOWN", "NEXT_CLOSE_ROW_MISSING"))
    else:
        next_date, next_status = after.get("date"), after.get("status")
        pair["source_next_status"] = next_status
        if _is_iso_date(next_date) and next_date > key[0]:
            pair["date"] = next_date
        elif _is_missing(next_date):
            problems.append(("UNKNOWN", "NEXT_CLOSE_DATE_UNKNOWN"))
        else:
            problems.append(("STOP", "INVALID_NEXT_CLOSE_DATE"))
        if next_status == "OK":
            raw_price = after.get("close_cents")
            pair["close_cents"] = _positive_integer(raw_price)
            if pair["close_cents"] is None:
                problems.append(("UNKNOWN", "NEXT_CLOSE_PRICE_UNKNOWN") if _is_missing(raw_price)
                                else ("STOP", "INVALID_NEXT_CLOSE_PRICE"))
        elif next_status == "UNKNOWN" or _is_missing(next_status):
            problems.append(("UNKNOWN", "NEXT_CLOSE_PRICE_UNKNOWN"))
        else:
            problems.append(("STOP", "NEXT_CLOSE_STATUS_STOP" if next_status == "STOP"
                             else "INVALID_NEXT_CLOSE_STATUS"))
    if problems:
        pair["status"], pair["reason"] = next((p for p in problems if p[0] == "STOP"), problems[0])
    return pair


def _coverage(observations):
    coverage = []
    by_signal = defaultdict(list)
    for row in observations:
        by_signal[row["signal"]].append(row)
    for scope, signal, group in [("ALL", None, observations),
                                 *(("SIGNAL", signal, rows) for signal, rows in sorted(by_signal.items()))]:
        for side in SIDES:
            side_rows = [row for row in group if row["side"] == side]
            known = [row for row in side_rows if row["status"] == "OK"]
            unknown = sum(row["status"] == "UNKNOWN" for row in side_rows)
            stopped = len(side_rows) - len(known) - unknown
            for buffer_bp in BUFFERS_BP:
                passed = sum(row["min_buffer_bp"] <= buffer_bp for row in known)
                coverage.append({
                    "scope": scope, "signal": signal, "side": side, "buffer_bp": buffer_bp,
                    "pairs": len(side_rows), "known_pairs": len(known), "unknown_pairs": unknown,
                    "stop_pairs": stopped, "admitted": passed, "rejected_known": len(known) - passed,
                    "admitted_share_known": _rational(Fraction(passed, len(known))) if known else None,
                })
    return coverage


def buffer_panel(signal_rows, next_rows):
    """Сводит цены по дате сигнала и выпуску без расчета сделок"""
    marks, duplicate_marks, mark_issues = _index(signal_rows, "signals.csv")
    closes, duplicate_closes, close_issues = _index(next_rows, "next.csv")
    issues = mark_issues + close_issues
    structurally_stopped = bool(issues)
    pairs = [_pair(key, marks.get(key), closes.get(key)) for key in sorted(marks.keys() | closes.keys())]

    by_ordinal, dates_by_signal = defaultdict(list), defaultdict(set)
    for pair in pairs:
        ordinal = pair["ordinal"]
        if ordinal is not None:
            by_ordinal[pair["signal"], ordinal].append(pair)
        if pair["date"] is not None:
            dates_by_signal[pair["signal"]].add(pair["date"])

    duplicate_ordinals = {key for key, group in by_ordinal.items() if len(group) > 1}
    pairs.sort(key=lambda pair: (pair["signal"], pair["ordinal"] or 17, pair["security_id"]))
    observations = []
    for pair in pairs:
        signal, security_id = pair["signal"], pair["security_id"]
        key = (signal, security_id)
        if key in duplicate_marks or key in duplicate_closes:
            pair["status"], pair["reason"] = "STOP", "DUPLICATE_SIGNAL_SECURITY"
        elif (signal, pair["ordinal"]) in duplicate_ordinals:
            pair["status"], pair["reason"] = "STOP", "DUPLICATE_SIGNAL_ORDINAL"
        elif len(dates_by_signal[signal]) > 1:
            pair["status"], pair["reason"] = "STOP", "NEXT_CLOSE_DATE_CONFLICT"

        if pair["status"] != "OK":
            issues.append({"key": "/".join(key), "reason": pair["reason"]})
        for side in SIDES:
            if pair["status"] == "OK":
                evidence = _limit_evidence(pair["mark_cents"], pair["close_cents"], side)
            else:
                evidence = {
                    "adverse_bp": None, "min_buffer_bp": None, "limit_at_min_cents": None,
                    "allows_at_min": None, "preceding_buffer_bp": None,
                    "preceding_limit_cents": None, "allows_at_preceding": None,
                }
            observations.append({**pair, "side": side, **evidence})

    if not pairs and not structurally_stopped:
        issues.append({"key": "panel", "reason": "EMPTY_PANEL"})
    known = sum(pair["status"] == "OK" for pair in pairs)
    stopped = sum(pair["status"] == "STOP" for pair in pairs)
    status = "STOP" if structurally_stopped or stopped else ("UNKNOWN" if issues else "OK")
    counts_by_signal = {signal: sum(pair["signal"] == signal for pair in pairs)
                        for signal in sorted({pair["signal"] for pair in pairs})}
    coverage = _coverage(observations)
    return {
        "status": status, "issues": issues, "observations": observations,
        "summary": {
            "signals": len(counts_by_signal), "pairs": len(pairs), "known_pairs": known,
            "unknown_pairs": len(pairs) - known - stopped, "stop_pairs": stopped,
            "pairs_by_signal": counts_by_signal,
            "coverage_all": [row for row in coverage if row["scope"] == "ALL"],
        },
        "rows": {"buffer_observations.csv": observations, "buffer_coverage.csv": coverage},
    }
