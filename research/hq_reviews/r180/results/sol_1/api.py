"""Ограничения S01 и проверки фиксированных позиций из M03 R2"""

from collections import Counter
from fractions import Fraction

from r180 import feed


PASSED = "passed_design_and_independent_checks"
REDUCE_ONLY = (
    "no_supported_order_batch_reduce_only",
    "independent_check_failed_reduce_only",
)


def limits(p):
    refs = p.stats["s01_observed_guardrail_references"]
    h = p.stats["execution"]["kelly"]
    m = p.stats["execution"]["markowitz"]
    drawdown = 100 * (
        Fraction(h["maximum_daily_drawdown"]) - Fraction(m["maximum_daily_drawdown"])
    )
    turnover = 100 * (
        Fraction(h["annualized_normalized_turnover"])
        - Fraction(m["annualized_normalized_turnover"])
    )
    drawdown_limit = Fraction(refs["drawdown_excess_limit_pp"])
    turnover_limit = Fraction(refs["annual_turnover_excess_limit_pp"])
    drawdown_slack = drawdown_limit - drawdown
    turnover_slack = turnover_limit - turnover
    drawdown_ok = drawdown_slack >= 0
    turnover_ok = turnover_slack >= 0
    feed.require(
        drawdown_ok == refs["candidate_drawdown_excess_within_reference"]
        and turnover_ok == refs["candidate_annual_turnover_excess_within_reference"],
        "Расхождение чисел и признаков ограничения",
    )
    drawdown_relaxation = max(Fraction(0), -drawdown_slack)
    turnover_relaxation = max(Fraction(0), -turnover_slack)
    return {
        "drawdown_diff_pp": feed.fmt(drawdown),
        "turnover_diff_pp": feed.fmt(turnover),
        "drawdown_limit_pp": feed.fmt(drawdown_limit),
        "turnover_limit_pp": feed.fmt(turnover_limit),
        "drawdown_slack_pp": feed.fmt(drawdown_slack),
        "turnover_slack_pp": feed.fmt(turnover_slack),
        "drawdown_relaxation_pp": feed.fmt(drawdown_relaxation),
        "turnover_relaxation_pp": feed.fmt(turnover_relaxation),
        "relaxation_exact_pp": {
            "drawdown": feed.exact(drawdown_relaxation),
            "turnover": feed.exact(turnover_relaxation),
        },
        "observed_ok": drawdown_ok and turnover_ok,
        "adaptive_var": "UNKNOWN",
        "adaptive_var_reason": "fixed_position_path_risk_only",
    }


def _fixed_risk(raw):
    values = raw or {}
    missing = sorted(values.get("missing_held_history", ()))
    var, upper = values.get("var"), values.get("var_upper_95")
    if missing:
        reason = "missing_held_history"
        var = upper = None
    elif var is None or upper is None:
        reason = "fixed_risk_unavailable"
    else:
        reason = None
    return {
        "status": "AVAILABLE" if reason is None else "UNKNOWN",
        "reason": reason,
        "missing_held_history": missing,
        "var_pp": None if var is None else feed.fmt(100 * Fraction(var)),
        "var_upper_95_pp": None if upper is None else feed.fmt(100 * Fraction(upper)),
    }


def _after_risk(execution):
    result = _fixed_risk(execution["independent_risk"])
    passed = execution["fixed_target_passed"]
    if result["status"] == "UNKNOWN":
        feed.require(passed is not True, "Подтверждение при неполном риске")
    elif passed is True:
        result["status"] = "PASS"
    elif passed is False:
        result.update(status="FAIL", reason="fixed_target_check_failed")
    else:
        result.update(status="UNKNOWN", reason="fixed_target_check_unavailable")
    return result


def risk(book):
    rows = []
    by_status = dict.fromkeys((PASSED, *REDUCE_ONLY), 0)
    by_after_status = dict.fromkeys(("PASS", "UNKNOWN", "FAIL"), 0)
    by_transition = Counter()
    missing_before = reduced_fraction = 0

    for signal, decision in sorted(book.decisions.items()):
        status = decision["status"]
        fraction = Fraction(decision["submitted_fraction"])
        feed.require(status in by_status and 0 <= fraction <= 1, "Статус пакета")
        before = _fixed_risk(decision["before_trade_risk"])
        execution = decision["after_trade"]
        after = _after_risk(execution)
        missing_before += bool(before["missing_held_history"])
        reduced_fraction += fraction < 1
        by_status[status] += 1
        by_after_status[after["status"]] += 1
        by_transition[before["status"], status, after["status"]] += 1
        rows.append(
            {
                "signal": signal,
                "execution": execution["execution_session"],
                "decision_status": status,
                "submitted_fraction": feed.exact(fraction),
                "before_fixed_risk": before,
                "after_fixed_risk": after,
            }
        )

    signals = len(rows)
    feed.require(signals > 0, "Пустая книга решений")
    return {
        "signals": signals,
        "missing_before": missing_before,
        "missing_before_pct": feed.fmt(Fraction(100 * missing_before, signals)),
        "unverified_after": by_after_status["UNKNOWN"] + by_after_status["FAIL"],
        "by_status": by_status,
        "reduce_only": sum(by_status[key] for key in REDUCE_ONLY),
        "fraction_below_one": reduced_fraction,
        "by_after_status": by_after_status,
        "by_transition": [
            {"before": before, "decision": decision, "after": after, "signals": count}
            for (before, decision, after), count in sorted(by_transition.items())
        ],
        "rows": rows,
    }


def study():
    cases = [{"pair": pair.key, "result": limits(pair)} for pair in feed.cases()]
    books = {key: risk(feed.book(key)) for key in feed.KEYS}
    signals = [row["signal"] for row in books["H"]["rows"]]
    feed.require(
        all([row["signal"] for row in book["rows"]] == signals for book in books.values()),
        "Несопоставимые даты решений",
    )
    return {"cases": cases, "books": books}
