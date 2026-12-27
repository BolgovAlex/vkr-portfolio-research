"""Покрытие отметок и ценовая возможность выхода без формирования пакетов"""

from collections import defaultdict
import csv
from fractions import Fraction

from adapter import policy, signal_slice, usd_cents


UNIVERSE = "research/hq_reviews/r25/inputs/universe.csv"
MARKS = "research/hq_reviews/r25/results/sol_1/output/marks.csv"
EXECUTION = "research/hq_reviews/r25/results/terra_a/execution.csv"
WINDOWS = "research/hq_reviews/r25/inputs/windows.csv"
SID = "CUSIP.717081103"
FINAL_SIGNAL = "2020-11-30"


def read_rows(root, relative):
    with (root / relative).open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, strict=True))


def coverage(universe, marks, calendar):
    per_signal, by_issue, slices = [], [], {}
    old_active, previous = set(), set()
    for window in calendar:
        signal = window["signal"]
        result = signal_slice(signal, universe, marks)
        if "status" in result:
            issue = result["issues"][0]
            raise policy.Refusal(result["status"], issue["key"], issue["reason"])
        roster, quotes = result["universe"], result["marks_cents"]
        current = {row["security_id"] for row in roster if row["active"] == "1"}
        known = {row["security_id"] for row in roster}
        possible = old_active & known
        inactive = possible - current
        reentered = (current & old_active) - previous
        policy.require(len(known) == int(window["known"]) and len(current) == int(window["active"]),
                       f"universe/{signal}", "состав расходится с календарем")
        policy.require(old_active <= known, f"universe/{signal}", "потерян ранее активный выпуск")
        expected = {row["security_id"]: row for row in marks if row["signal"] == signal}
        for sid in sorted(known):
            prior, returned = sid in possible, sid in reentered
            recorded = expected.get(sid)
            if recorded is not None:
                policy.require((recorded["possible_prior_holding"], recorded["reentered"]) == (str(int(prior)), str(int(returned))),
                               f"marks/{signal}/{sid}", "история состава расходится с флагами описи")
            by_issue.append(dict(
                signal=signal, security_id=sid, active=sid in current, possible_prior_holding=prior,
                inactive_prior_holding=sid in inactive, reentered=returned,
                status="CONDITIONAL" if sid in quotes else "UNKNOWN",
                reason="" if sid in quotes else recorded["mark_status"] if recorded is not None else "MISSING_MARK_ROW",
            ))
        per_signal.append(dict(
            signal=signal, known=len(known), active=len(current), admitted=len(quotes), missing=len(known - quotes.keys()),
            active_admitted=len(current & quotes.keys()), active_missing=len(current - quotes.keys()),
            possible_prior_holding=len(possible), possible_prior_holding_admitted=len(possible & quotes.keys()),
            possible_prior_holding_missing=len(possible - quotes.keys()),
            inactive_prior_holding=len(inactive), inactive_prior_holding_admitted=len(inactive & quotes.keys()),
            inactive_prior_holding_missing=len(inactive - quotes.keys()),
            reentered=len(reentered), reentered_admitted=len(reentered & quotes.keys()),
            reentered_missing=len(reentered - quotes.keys()),
        ))
        slices[signal] = result
        old_active |= current
        previous = current
    return per_signal, by_issue, slices


def execution_price(row, signal, date, sid):
    key = f"execution/{signal}/{sid}"
    if row is None:
        return None, "MISSING_EXECUTION_ROW"
    policy.require(row["date"] == date, key, "дата цены расходится с календарем исполнения")
    if row["admissible"] != "OK":
        return None, row["reason"] or "EXECUTION_PRICE_UNKNOWN"
    try:
        factor = Fraction(row["share_factor_from_anchor"])
    except (ValueError, TypeError, ZeroDivisionError):
        raise policy.Refusal("STOP", key, "неверный множитель единицы исполнения") from None
    policy.require(row["source_rows"] == "1" and row["unit"] == "USD"
                   and row["cash_failure"] == row["basis_failure"] == "false" and factor == 1,
                   key, "допуск цены расходится с единицей или состоянием источника")
    return usd_cents(row["admissible_close_usd"], f"{key}/admissible_close_usd"), ""


def exit_conditions(slices, calendar, execution, sid=SID, final=FINAL_SIGNAL):
    """Условие P_e >= ceil(0,95 M_s) для ранее активного выпуска"""
    dates = [window for window in calendar if window["signal"] <= final]
    active_dates = [window["signal"] for window in dates
                    if any(row["security_id"] == sid and row["active"] == "1"
                           for row in slices[window["signal"]]["universe"])]
    policy.require(bool(active_dates), f"universe/{sid}", "нет предшествующего активного сигнала", "UNKNOWN")
    first = max(active_dates)
    observed = defaultdict(list)
    for row in execution:
        if row["security_id"] == sid and first <= row["signal"] <= final:
            observed[row["signal"]].append(row)
    result = []
    for window in dates:
        signal = window["signal"]
        if signal < first:
            continue
        expected = window["execution"]
        entries = observed[signal]
        policy.require(len(entries) <= 1, f"execution/{signal}/{sid}", "повтор цены исполнения")
        close, absent_close = execution_price(entries[0] if entries else None, signal, expected, sid)
        mark = slices[signal]["marks_cents"].get(sid)
        limit = policy.limit_cents(mark, -1) if mark is not None else None
        if limit is None or close is None:
            condition = "UNKNOWN"
        else:
            condition = "PASS" if close >= limit else "FAIL"
        result.append(dict(
            signal=signal, security_id=sid, execution=expected, active=signal == first,
            purpose="VOLUNTARY_IF_SENT" if signal == first else "REQUIRED_IF_HELD",
            mark_cents=mark, sell_limit_cents=limit, close_cents=close, price_condition=condition,
            headroom_cents=close - limit if close is not None and limit is not None else None,
            mark_status="CONDITIONAL" if mark is not None else "UNKNOWN",
            close_status="CONDITIONAL" if close is not None else "UNKNOWN",
            close_reason=absent_close, confirmed_sale="UNKNOWN",
        ))
    return result


def study(root):
    universe, marks, calendar = (read_rows(root, path) for path in (UNIVERSE, MARKS, WINDOWS))
    signals, keys, slices = coverage(universe, marks, calendar)
    return signals, keys, exit_conditions(slices, calendar, read_rows(root, EXECUTION))
