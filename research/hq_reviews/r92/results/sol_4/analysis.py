"""Разбор подтвержденного префикса R92 без чтения годовой истории"""

from collections import defaultdict

from r92_sol4_limits import hq_module, nominal_fields, price_fields, signal_mark, weighted

_r84 = hq_module("r92_sol4_r84_analysis", "r84/results/sol_4/analysis.py")


def _preserve_prefix(path, result):
    if "orders" in result or result.get("last_confirmed") is None:
        return result
    dates = [row["date"] for row in path["calendar"] if row["trading"] == "1"]
    count = dates.index(result["last_confirmed"])
    prefix = dict(path, status="OK", issues=[], days=path["days"][:count])
    recovered = _r84.summarize(prefix)
    if "orders" not in recovered:
        return result
    stop_date = dates[count + 1] if count + 1 < len(dates) else dates[count]
    return recovered | result | {"stop_date": stop_date, "stop_op": "analysis"}


def _dated_marks(path, result):
    prior = path["initial"]
    previous_quotes = {}
    for index, checked in enumerate(result["days"]):
        day = path["days"][index]
        if day["orders"]:
            yield checked["date"], (index, prior["marks_cents"], previous_quotes)
        prior = day["day"]["account"]
        previous_quotes = day["observation"]["prices_cents"]


def summarize(path):
    """Сохраняет поля R84 и добавляет расчет на сигнальной базе PLAN R92"""

    original = _preserve_prefix(path, _r84.summarize(path))
    if "orders" not in original:
        return original
    dated = dict(_dated_marks(path, original))
    enriched, mark_issues, exits = [], [], []
    by_date = defaultdict(list)
    signal_dates = [row["date"] for row in path["calendar"] if row["signal"] == "1"]
    for row in original["orders"]:
        security = row["security_id"]
        index, marks, quotes = dated[row["date"]]
        mark = signal_mark(security, index)
        # На сигнале уже известное закрытие сверяется с фиксированной сеткой
        known = [value for source in (marks, quotes)
                 if (value := source.get(security)) is not None and value != "UNKNOWN"]
        conflict = any(type(p) is not int or p != mark for p in known)
        audit = dict(row, signal_metrics_status="STOP" if conflict else "OK")
        if conflict:
            mark_issues.append({"key": f"{row['signal']}/marks_cents/{security}",
                                "reason": "R92_SIGNAL_MARK_CONFLICT"})
        else:
            audit.update(price_fields(mark, row["close_cents"], row["limit_cents"], row["side"]))
            audit.update(nominal_fields(audit))
            audit["signal_mark_basis"] = "PLAN_AND_PRIOR_CLOSE" if known else "R92_PLAN_DATED_RULE"
        if row["required_exit"] and row["status"] == "LIMIT_REJECT":
            next_signal = next((day for day in signal_dates if day >= row["date"]), "OUTSIDE")
            exits.append({
                "date": row["date"], "security_id": security, "next_signal": next_signal,
                "reason": "REQUIRED_EXIT_LIMIT_REJECT", "blocks_next_decision": True,
                "next_decision_status": "OUTSIDE" if next_signal == "OUTSIDE" else "STOP",
            })
        enriched.append(audit)
        by_date[row['date']].append(audit)

    result = original | {
        "orders": enriched, "signal_weighted": weighted(enriched),
        "days": [day | {"signal_weighted": weighted(by_date[day["date"]])} for day in original["days"]],
        "required_exit_failures": exits, "blocks_next_decision": bool(exits),
        "input_path_status": original["status"],
    }
    if mark_issues:
        result.update(status="STOP", issues=[*original["issues"], *mark_issues])
        if "stop_op" not in result:
            result.update(stop_date=mark_issues[0]["key"].split("/")[0], stop_op="signal_metrics")
    return result
