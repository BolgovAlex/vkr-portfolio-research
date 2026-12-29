"""Месячный выход, пары и проверка ошибочного накопления расходов"""

from fractions import Fraction

from r100_sol4_inputs import MONTHS, PAIRS, Issue, Month, amount, check, iso
from r100_sol4_math import BP, START, band, liquidate, log_bp, ratio, text


def _control(month: Month, control: dict | None, amounts: dict) -> tuple[str, str]:
    if control is None:
        return "UNKNOWN", "MISSING_YEAR_END_CONTROL"
    if iso(control.get("date"), "date") != month.date:
        return "STOP", "YEAR_END_DATE_CONFLICT"
    absent = False
    for field, local in amounts.items():
        remote = amount(control, field)
        if remote is None or local is None:
            absent = True
        elif remote != local:
            return "STOP", f"YEAR_END_CONFLICT/{field}"
    return ("UNKNOWN", "YEAR_END_CONTROL_INCOMPLETE") if absent else ("PASS", "")


def close_row(key: tuple, month: Month | None, control: dict | None, failure: Issue | None = None) -> dict:
    y, model, number, b, f = key
    base = {"year": y, "month": number, "model": model, "b": b, "f": f}
    if month is None:
        return {**base, "status": failure.status if failure else "UNKNOWN",
                "reason": failure.reason if failure else "MISSING_MONTH"}
    e = liquidate(month.stocks, b, f) if month.stocks is not None else None
    W = month.nav - e.loss if month.nav is not None and e is not None else None
    all_sales_cash = month.cash + month.sales + e.net if month.cash is not None and month.sales is not None and e else None
    verification, issue = "NOT_APPLICABLE", ""
    if number == 12:
        try:
            verification, issue = _control(month, control, {
                "nav_micro": month.nav, "cash_micro": month.cash, "sales_micro": month.sales,
                "rights_micro": month.rights, "stocks_micro": month.stocks, "gross_micro": e.gross if e else None,
                "fee_micro": e.fee if e else None, "net_micro": e.net if e else None, "value_micro": W,
            })
        except Issue as error:
            verification, issue = error.status, error.reason
    if verification == "STOP":
        W = None
    if W is None:
        status = "STOP" if verification == "STOP" else "UNKNOWN"
        reason = issue if verification == "STOP" else "MISSING_STOCKS" if e is None else "MISSING_NAV"
    else:
        status, reason = "OK", ""
    return {
        **base, "status": status, "reason": reason, "date": month.date, "prev_date": month.previous_date,
        "nav_micro": text(month.nav), "cash_micro": text(month.cash), "sales_micro": text(month.sales),
        "rights_micro": text(month.rights), "stocks_micro": text(month.stocks),
        "slip_micro": text(e.slip if e else None), "gross_micro": text(e.gross if e else None),
        "fee_micro": text(e.fee if e else None), "net_micro": text(e.net if e else None),
        "overstatement_micro": text(e.overstatement if e else None), "loss_micro": text(e.loss if e else None),
        "value_micro": text(W), "value_delta_micro": text(W - month.nav if W is not None and month.nav is not None else None),
        "cash_if_sales_paid_micro": text(all_sales_cash), "actual_spendable_cash": "UNKNOWN",
        "year_end_check": verification, "year_end_reason": issue,
    }


def value(row: dict, key: str) -> Fraction | None:
    raw = row.get(key)
    return Fraction(raw) if raw not in ("", None) else None


def _gap(a: Fraction | None, b: Fraction | None) -> str:
    return text(a - b) if a is not None and b is not None else ""


def _sign(r: Fraction | None) -> str:
    if r is None:
        return ""
    return "+" if r > 1 else "-" if r < 1 else "0"


def pairs(year: str, month: int, focus: dict) -> list[dict]:
    out = []
    for left, right in PAIRS:
        l, r = focus[year, left, month], focus[year, right, month]
        key = {"year": year, "month": month, "pair": f"{left}-{right}", "date": l.get("date") or r.get("date", "")}
        if l.get("date") and r.get("date") and l["date"] != r["date"]:
            out.append({**key, "status": "STOP", "reason": "DIFFERENT_COMPARISON_DATES"})
            continue
        v, u = value(l, "nav_micro"), value(r, "nav_micro")
        w, z = value(l, "value_micro"), value(r, "value_micro")
        base, adjusted = ratio(v, u), ratio(w, z)
        change = adjusted / base if adjusted is not None and base is not None else None
        before_sign, after_sign = _sign(base), _sign(adjusted)
        status = "STOP" if "STOP" in {l["status"], r["status"]} else "OK" if change is not None else "UNKNOWN"
        out.append({
            **key, "status": status, "reason": "" if status == "OK" else "MISSING_OR_UNUSABLE_COMPARABLE_VALUE",
            "mark_gap_micro": _gap(v, u), "exit_gap_micro": _gap(w, z), "mark_ratio_q": text(base),
            "exit_ratio_q": text(adjusted), "correction_ratio_q": text(change),
            "mark_log_diff_bp": log_bp(base), "exit_log_diff_bp": log_bp(adjusted), "change_log_bp": log_bp(change),
            "left_mark_growth_log_bp": log_bp(ratio(v, START)), "right_mark_growth_log_bp": log_bp(ratio(u, START)),
            "left_exit_growth_log_bp": log_bp(ratio(w, START)), "right_exit_growth_log_bp": log_bp(ratio(z, START)),
            "left_correction_bp": log_bp(ratio(w, v)), "right_correction_bp": log_bp(ratio(z, u)),
            "mark_band": band(base), "exit_band": band(adjusted), "mark_sign": before_sign, "exit_sign": after_sign,
            "changed_sign": int(before_sign != after_sign) if change is not None else "",
        })
    return out


def _link(prior: Month | None, now: Month | None, m: int) -> str:
    if now is None or now.previous_date is None or (prior is None and m > 1):
        return "UNKNOWN"
    old = prior.nav if prior is not None else START
    if now.previous_nav is not None and old is not None and now.previous_nav != old:
        return "STOP"
    if prior is not None and now.previous_date != prior.date:
        return "STOP"
    return "OK"


def bridge(year: str, model: str, months: dict, focus: dict) -> tuple[dict, list[dict]]:
    """Ошибочный путь - произведение W_t/V_(t-1); правильный телескопируется"""

    previous: Month | None = None
    previous_v: Fraction | None = START
    previous_w: Fraction | None = START
    cumulative_wrong: Fraction | None = Fraction(1)
    cumulative_adjacent: Fraction | None = Fraction(1)
    cumulative_mark: Fraction | None = Fraction(1)
    cumulative_delta_steps: Fraction | None = Fraction(1)
    once: Fraction | None = None
    running_error: Fraction | None = None
    prior_delta: Fraction | None = Fraction(1)
    detail, first_issue, stopped = [], "", False
    for m in MONTHS:
        frame, row = months.get((year, model, m)), focus[year, model, m]
        v, w = value(row, "nav_micro"), value(row, "value_micro")
        link = _link(previous, frame, m)
        stopped = stopped or link == "STOP" or row["status"] == "STOP"
        delta = ratio(w, v)
        v_step = ratio(v, previous_v) if link == "OK" else None
        w_step = ratio(w, previous_w) if link == "OK" else None
        wrong = ratio(w, previous_v) if link == "OK" else None
        delta_step = ratio(delta, prior_delta) if link == "OK" else None
        if w_step is not None and v_step is not None and delta_step is not None:
            check(w_step == v_step * delta_step, "ADJACENT_DECOMPOSITION_CONFLICT")
        if wrong is None or w_step is None:
            error = link if link != "OK" else row["reason"] or "MISSING_OR_NONPOSITIVE_VALUE"
            first_issue = first_issue or f"{m:02d}/{error}"
        cumulative_wrong = cumulative_wrong * wrong if cumulative_wrong is not None and wrong is not None else None
        cumulative_adjacent = cumulative_adjacent * w_step if cumulative_adjacent is not None and w_step is not None else None
        cumulative_mark = cumulative_mark * v_step if cumulative_mark is not None and v_step is not None else None
        cumulative_delta_steps = (cumulative_delta_steps * delta_step
                                  if cumulative_delta_steps is not None and delta_step is not None else None)
        once = ratio(w, START)
        running_error = ratio(cumulative_wrong, once)
        detail.append({
            "year": year, "model": model, "month": m, "date": row.get("date", ""),
            "link_status": link, "month_status": row["status"],
            "mark_step_q": text(v_step), "exit_adjacent_step_q": text(w_step), "mistaken_step_q": text(wrong),
            "correction_q": text(delta), "correction_log_bp": log_bp(delta), "adjacent_correction_q": text(delta_step),
            "adjacent_correction_log_bp": log_bp(delta_step), "cumulative_once_log_bp": log_bp(once),
            "cumulative_repeated_log_bp": log_bp(cumulative_wrong), "cumulative_error_bp": log_bp(running_error),
        })
        previous, previous_v, previous_w, prior_delta = frame, v, w, delta
    if cumulative_adjacent is not None:
        check(cumulative_adjacent == once, "TELESCOPING_CONFLICT")
    if cumulative_mark is not None and cumulative_delta_steps is not None:
        check(cumulative_mark * cumulative_delta_steps == once, "LOG_BRIDGE_CONFLICT")
    status = "STOP" if stopped else "OK" if running_error is not None else "UNKNOWN"
    summary = {
        "year": year, "model": model, "status": status, "reason": first_issue,
        "once_log_bp": log_bp(once), "repeated_log_bp": log_bp(cumulative_wrong), "error_bp": log_bp(running_error),
        "adjacent_log_bp": log_bp(cumulative_adjacent), "archive_log_bp": log_bp(cumulative_mark),
        "adjacent_corrections_bp": log_bp(cumulative_delta_steps), "once_growth_q": text(once),
        "repeated_growth_q": text(cumulative_wrong), "error_ratio_q": text(running_error),
        "once_value_micro": text(START * once if once is not None else None),
        "repeated_value_micro": text(START * cumulative_wrong if cumulative_wrong is not None else None),
        "implied_value_error_micro": text(START * (cumulative_wrong - once) if running_error is not None
                                          and cumulative_wrong is not None and once is not None else None),
    }
    return summary, detail
