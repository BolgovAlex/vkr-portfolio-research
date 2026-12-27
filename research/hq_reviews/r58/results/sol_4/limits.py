"""Лимиты одной акции и покрытие первого закрытия по сетке R25"""

from fractions import Fraction

from adapter import MarketIssue, close_cents, limits_for_mark, mark_cents

COHORTS = ("ALL", "ACTIVE", "OLD")
BASIS_POINTS = 10_000


def supported_value(parser, row, key):
    try:
        return parser(row, key), ""
    except MarketIssue as issue:
        if issue.status != "UNKNOWN":
            raise
        return None, issue.reason


def limit_row(signal, execution_date, issue, member, mark, close, execution):
    key = f"{signal}/{execution_date}/{issue}"
    signal_price, mark_issue = supported_value(mark_cents, mark, f"{signal}/{issue}/marks")
    close_price, close_issue = supported_value(close_cents, close, f"{key}/closes")
    execution_price, execution_issue = supported_value(close_cents, execution, f"{key}/execution")
    active = member["active"]
    if active not in {"0", "1"}:
        raise MarketIssue("STOP", f"{signal}/{issue}", "Некорректный признак active")
    if close_price is not None and execution_price is not None and close_price != execution_price:
        raise MarketIssue("STOP", key, "Цены closes и execution расходятся")

    buy_limit, sell_limit = limits_for_mark(signal_price) if signal_price is not None else (None, None)
    if signal_price is None or close_price is None:
        gap = gap_bp = None
    else:
        gap = close_price - signal_price
        gap_bp = Fraction(BASIS_POINTS * gap, signal_price)

    buy = sell = "UNKNOWN"
    buy_margin = sell_margin = None
    if close_price is not None and execution_price is not None and buy_limit is not None and sell_limit is not None:
        buy_margin = buy_limit - execution_price
        sell_margin = execution_price - sell_limit
        buy = "PASS" if buy_margin >= 0 else "LIMIT_FAIL"
        sell = "PASS" if sell_margin >= 0 else "LIMIT_FAIL"

    return {
        "signal": signal, "execution": execution_date, "security_id": issue,
        "symbol": mark.get("source_symbol", "") if mark is not None else "",
        "cohort": "ACTIVE" if active == "1" else "OLD",
        "status": "OK" if buy != "UNKNOWN" else "UNKNOWN",
        "mark_cents": signal_price, "close_cents": close_price, "execution_cents": execution_price,
        "gap_cents": gap, "gap_bp": gap_bp,
        "buy_limit_cents": buy_limit, "buy_margin_cents": buy_margin, "buy_status": buy,
        "sell_limit_cents": sell_limit, "sell_margin_cents": sell_margin, "sell_status": sell,
        "mark_issue": mark_issue, "close_issue": close_issue, "execution_issue": execution_issue,
    }


def ratio(count, denominator):
    return Fraction(count, denominator) if denominator else None


def distribution(rows, column):
    values = sorted(row[column] for row in rows if row[column] is not None)
    count = len(values)
    outcome = {}
    for label, part in (("min", 0), ("p25", 1), ("p50", 2), ("p75", 3), ("max", 4)):
        index = max(0, (part * count + 3) // 4 - 1)
        outcome[f"{column}_{label}"] = values[index] if values else None
    return outcome


def summary_for_cohort(rows, cohort, signal="", execution_date=""):
    if cohort != "ALL":
        rows = [row for row in rows if row["cohort"] == cohort]
    count = len(rows)
    known = sum(row["status"] == "OK" for row in rows)
    gap_signs = [row["gap_cents"] for row in rows if row["gap_cents"] is not None]
    buy_fails = sum(row["buy_status"] == "LIMIT_FAIL" for row in rows)
    sell_fails = sum(row["sell_status"] == "LIMIT_FAIL" for row in rows)

    return {
        "period": "WINDOW" if signal else "YEAR",
        "signal": signal, "execution": execution_date, "cohort": cohort,
        "keys": count, "mark_known": sum(row["mark_cents"] is not None for row in rows),
        "close_known": sum(row["close_cents"] is not None for row in rows),
        "execution_known": sum(row["execution_cents"] is not None for row in rows),
        "limit_known": known, "limit_unknown": count - known, "limit_coverage": ratio(known, count),
        "buy_limit_fail": buy_fails, "buy_limit_fail_share": ratio(buy_fails, known),
        "sell_limit_fail": sell_fails, "sell_limit_fail_share": ratio(sell_fails, known),
        "gap_known": len(gap_signs), "gap_negative": sum(value < 0 for value in gap_signs),
        "gap_zero": sum(value == 0 for value in gap_signs), "gap_positive": sum(value > 0 for value in gap_signs),
        **distribution(rows, "gap_cents"), **distribution(rows, "gap_bp"),
    }


def limit_tables(grid, universe, marks, closes, execution):
    detail, summary = [], []
    for signal, (dates, ids) in sorted(grid.items()):
        first = dates[0]
        window = []
        for issue in ids:
            signal_key = signal, issue
            close_key = signal, first, issue
            window.append(limit_row(
                signal, first, issue, universe[signal_key], marks.get(signal_key),
                closes.get(close_key), execution.get(close_key),
            ))
        detail.extend(window)
        summary.extend(summary_for_cohort(window, cohort, signal, first) for cohort in COHORTS)
    summary.extend(summary_for_cohort(detail, cohort) for cohort in COHORTS)
    return {"limits.csv": detail, "limits_summary.csv": summary}
