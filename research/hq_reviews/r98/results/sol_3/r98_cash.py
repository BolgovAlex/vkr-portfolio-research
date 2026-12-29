"""Дневной перенос поправки между выручкой к расчету и кассой"""

from collections import defaultdict
from datetime import date
from fractions import Fraction


RATES = (0, 1, 10, 25, 50, 100, 150, 200)
FEE_BASE = 10_000
STATUSES = ("PASS", "FAIL", "UNKNOWN")


class DataError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DataError(message)


def canonical(stamp):
    try:
        valid = date.fromisoformat(stamp).isoformat() == stamp
    except (TypeError, ValueError):
        valid = False
    require(valid, f"{stamp} INVALID_DATE")
    return stamp


def settlement(packet, window):
    """Распознавание срока для одной продажи без внутридневного вывода"""
    sell = packet["sell_micro"]
    net = Fraction(sell * (FEE_BASE - 3), FEE_BASE)
    tail = [a for a in window if a["date"] >= packet["execution"]]
    zeros = [a["date"] for a in tail if not a["sales_micro"]]
    if not sell:
        ok = packet["sale_status"] == "NO_RECORDED_SALE" and not packet["first_zero"] and all(
            not a["sales_micro"] for a in tail)
        return ("NO_RECORDED_SALE", None, int(net), "") if ok else (
            "UNKNOWN", None, int(net), "UNATTRIBUTED_SALES_BALANCE")
    if net.denominator != 1:
        raise DataError("NONINTEGER_NET_SALE")
    first = zeros[0] if zeros else None
    ok = (packet["sale_status"] == "CLEARED" and first is not None
          and first > packet["execution"] and first == packet["first_zero"]
          and all(a["sales_micro"] == (net if a["date"] < first else 0) for a in tail))
    return ("CLEARED", first, int(net), "") if ok else (
        "UNKNOWN", None, int(net), "SETTLEMENT_NOT_IDENTIFIED_FROM_DAILY_BALANCES")


def gate(value):
    return "UNKNOWN" if value is None else "PASS" if value >= 0 else "FAIL"


def _obstacle(signals, cash_status):
    failures = defaultdict(list)
    for row in signals:
        for field, stamp, label in ((cash_status, row["signal"], "CASH"),
                                    ("limit_status", row["execution"], "LIMIT")):
            if row[field] != "PASS":
                failures[stamp].append(f"{label}_{row[field]}")
    if not failures:
        return None, ""
    first = min(failures)
    return first, "|".join(sorted(set(failures[first])))


def _scope(stamp, first):
    if first is None or stamp < first:
        return "BEFORE"
    return "AT" if stamp == first else "AFTER"


def validate_book(key, days, packets, controls, year):
    addresses = [canonical(day["date"]) for day in days]
    require(addresses == sorted(set(addresses)) and len(addresses) == year["transitions"] + 1,
            f"{key} BAD_DAILY_GRID")
    require(addresses[0] == year["start"] and addresses[-1] == year["end"]
            and addresses[0] == f"{int(key['year']) - 1}-12-31"
            and addresses[-1] == f"{key['year']}-12-31"
            and days[0]["nav_micro"] == 100_000_000_000 and days[-1]["nav_micro"] == year["nav_micro"],
            f"{key} BAD_YEAR_ENDPOINT")
    day_by = dict(zip(addresses, days, strict=True))
    positions = {stamp: i for i, stamp in enumerate(addresses)}
    for row in days:
        require(row["nav_micro"] == sum(row[k] for k in ("cash_micro", "sales_micro", "rights_micro", "stocks_micro")),
                f"{key} {row['date']} NAV_COMPONENTS_MISMATCH")
        require(all(row[k] >= 0 for k in ("sales_micro", "rights_micro")), f"{key} INVALID_RECEIVABLE")
    require(len(packets) == 12 and [p["month"] for p in packets] == list(range(1, 13))
            and set(controls) == {(m, bp) for m in range(1, 13) for bp in RATES}, f"{key} PACKET_GRID_MISMATCH")
    require(sum(p["submitted"] for p in packets) == year["submitted"]
            and sum(p["recorded"] for p in packets) == year["recorded"], f"{key} ORDER_COUNTS_MISMATCH")

    previous = addresses[0]
    traces = []
    for p in packets:
        signal, execution, end = (p[f] for f in ("signal", "execution", "end"))
        require(signal == previous and execution in positions and end in positions
                and positions[execution] == positions[signal] + 1 <= positions[end]
                and end[:7] == f"{key['year']}-{p['month']:02}",
                f"{key} {p['month']} PACKET_DATES_MISMATCH")
        require(p["day_cash_micro"] == day_by[signal]["cash_micro"],
                f"{key} {signal} ARCHIVED_DAILY_CASH_MISMATCH")
        require(p["fees_micro"] * FEE_BASE == (p["buy_micro"] + p["sell_micro"]) * 3,
                f"{key} {execution} FEE_NOT_THREE_BP")
        status, first, net, reason = settlement(p, days[positions[signal]:positions[end] + 1])
        traces.append({**key, "month": p["month"], "signal": signal, "execution": execution, "end": end,
                       "recorded_net_sales_micro": net, "first_zero": first, "settlement_status": status,
                       "intraday_time_status": "UNKNOWN" if p["sell_micro"] else "",
                       "reason": reason, "archived_prior_status": p["prior_status"],
                       "submitted": p["submitted"], "recorded": p["recorded"]})
        previous = end
    require(previous == addresses[-1], f"{key} LAST_WINDOW_INCOMPLETE")
    return traces


def _one_rate(key, bp, days, packets, controls, traces, domain, supplemental):
    purchases, sales, transfers, unresolved = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int)
    for p, trace in zip(packets, traces, strict=True):
        ctrl = controls[p["month"], bp]
        buy, sale = ctrl["buy_extra_micro"], ctrl["sell_extra_micro"]
        require(buy >= 0 and sale >= 0 and (p["buy_micro"] > 0 or buy == 0)
                and (p["sell_micro"] > 0 or sale == 0)
                and (bp != 0 or buy == sale == 0), f"{key} {p['month']} {bp} INVALID_EXTRA_COST")
        require(sale <= trace["recorded_net_sales_micro"], f"{key} NEGATIVE_ADJUSTED_SALE")
        day = p["execution"]
        purchases[day], sales[day] = buy, sale
        if trace["first_zero"] is not None:
            transfers[trace["first_zero"]] += sale
        elif trace["settlement_status"] == "UNKNOWN":
            unresolved[day] += sale

    daily = []
    buy = sale = cleared = ambiguous = 0
    for d in days:
        stamp = d["date"]
        buy += purchases[stamp]
        sale += sales[stamp]
        cleared += transfers[stamp]
        ambiguous += unresolved[stamp]
        pending = sale - cleared if not ambiguous else None
        cash_loss = buy + cleared if not ambiguous else None
        total = buy + sale
        if pending is not None:
            require(pending >= 0 and pending <= d["sales_micro"] and cash_loss + pending == total,
                    f"{key} {stamp} {bp} CASH_NAV_IDENTITY_FAILURE")
        daily.append({
            **key, "date": stamp, "bp": bp, "buy_extra_micro": buy,
            "cleared_loss_micro": cleared if not ambiguous else None, "pending_loss_micro": pending,
            "cash_loss_micro": cash_loss, "nav_loss_micro": total,
            "day_buy_extra_micro": purchases[stamp], "day_sell_extra_micro": sales[stamp],
            "day_transfer_to_cash_micro": transfers[stamp] if not ambiguous else None,
            "archived_cash_micro": d["cash_micro"], "archived_sales_micro": d["sales_micro"],
            "rights_micro": d["rights_micro"], "rights_delta_micro": 0,
            "cash_decomposition_status": "UNKNOWN" if ambiguous else "OK",
            "cash_decomposition_reason": "SETTLEMENT_NOT_IDENTIFIED_FROM_DAILY_BALANCES" if ambiguous else "",
        })
    date_rows = {r["date"]: r for r in daily}
    signals = []
    for p in packets:
        ctrl = controls[p["month"], bp]
        stamp = p["signal"]
        at = date_rows[stamp]
        # Подтверждение на том же закрытии сохраняет внутридневную неоднозначность
        prior_resolved = (p["prior_status"] == "PASS" and
                          all(t["settlement_status"] == "NO_RECORDED_SALE" or
                              (t["first_zero"] is not None and t["first_zero"] < stamp)
                              for t in traces[:p["month"] - 1]) and at["archived_sales_micro"] == 0)
        signal_cash = p["cash_micro"]
        reserve = p["reserve_micro"]
        archive_slack = signal_cash - reserve
        require(ctrl["prior_micro"] == at["nav_loss_micro"],
                f"{key} {stamp} {bp} PRIOR_COST_MISMATCH")
        control_slack, control_status = ctrl["slack_micro"], ctrl["cash_status"]
        if control_slack is None:
            require(control_status == "UNKNOWN", f"{key} {stamp} {bp} CONTROL_SLACK_MISSING")
        else:
            require(control_slack == archive_slack - ctrl["prior_micro"],
                    f"{key} {stamp} {bp} CONTROL_SLACK_FORMULA_MISMATCH")
        if not prior_resolved or at["cash_loss_micro"] is None:
            cash_status_reason = "PRIOR_SETTLEMENT_NOT_CONFIRMED_BEFORE_SIGNAL"
        elif control_status == "UNKNOWN":
            cash_status_reason = "CONTROL_CASH_UNKNOWN"
        else:
            cash_status_reason = ""
        slack = None if cash_status_reason else archive_slack - at["cash_loss_micro"]
        correct = gate(slack)
        if slack is not None:
            require(at["pending_loss_micro"] == 0 and slack == control_slack and correct == control_status,
                    f"{key} {stamp} {bp} CONTROL_CASH_CROSSCHECK_MISMATCH")
        extra = at["cleared_loss_micro"]
        rights = at["rights_micro"]
        ignore = archive_slack - at["buy_extra_micro"]
        spend = slack + rights if slack is not None else None
        wrong_ignore, wrong_rights = gate(ignore), gate(spend)
        require(ctrl["cash_status"] in STATUSES and ctrl["limit_status"] in STATUSES
                and ctrl["limit_conflicts"] >= 0 and (ctrl["limit_conflicts"] == 0) == (ctrl["limit_status"] != "FAIL"),
                f"{key} {stamp} {bp} BAD_CONTROL_STATUS")
        signals.append({
            **key, "month": p["month"], "bp": bp, "slack_micro": slack, "ignore_sales_micro": ignore,
            "spend_rights_micro": spend, "signal": stamp, "execution": p["execution"],
            "cash_status": correct, "ignore_sales_status": wrong_ignore, "spend_rights_status": wrong_rights,
            "ignore_sales_false_pass": None if slack is None else int(correct == "FAIL" and wrong_ignore == "PASS"),
            "spend_rights_false_pass": None if slack is None else int(correct == "FAIL" and wrong_rights == "PASS"),
            "cash_status_reason": cash_status_reason,
            "signal_cash_micro": signal_cash, "day_cash_micro": p["day_cash_micro"],
            "signal_minus_day_cash_micro": signal_cash - p["day_cash_micro"], "reserve_micro": reserve,
            "archived_slack_micro": archive_slack, "prior_buy_extra_micro": at["buy_extra_micro"],
            "prior_cleared_loss_micro": extra, "prior_pending_loss_micro": at["pending_loss_micro"],
            "rights_micro": rights, "limit_status": ctrl["limit_status"], "limit_conflicts": ctrl["limit_conflicts"],
        })
    first, reasons = _obstacle(signals, "cash_status")
    limit = domain["last_bp"]
    domain_status = domain["status"]
    require(domain_status in ("BOUND", "FULL", "EMPTY", "UNKNOWN")
            and (domain_status != "BOUND" or limit is not None), f"{key} BAD_DOMAIN_STATUS")
    if domain_status != "UNKNOWN" and all(r["cash_status"] != "UNKNOWN" for r in signals):
        within_domain = domain_status == "FULL" or (domain_status == "BOUND" and bp <= limit)
        require((first is None) == within_domain, f"{key} {bp} DOMAIN_CONTROL_MISMATCH")
    for row in (*daily, *signals):
        phase = _scope(row.get("date", row.get("signal")), first)
        row.update(first_obstacle_date=first, first_obstacle_reasons=reasons, scope=phase,
                   mechanical_only=int(phase != "BEFORE"))
    first_counterfactuals_known = all(r["cash_status"] != "UNKNOWN" for r in signals)
    ignore_first = _obstacle(signals, "ignore_sales_status")[0] if first_counterfactuals_known else None
    spend_first = _obstacle(signals, "spend_rights_status")[0] if first_counterfactuals_known else None
    extras = {
        "domain_status": domain["status"], "last_bp": limit,
        "first_counterfactuals_known": int(first_counterfactuals_known),
        "ignore_sales_first_obstacle_date": ignore_first, "spend_rights_first_obstacle_date": spend_first,
    }
    supplemental.update(extras)
    return daily, signals


def analyze_book(key, days, packets, controls, domain, year):
    traces = validate_book(key, days, packets, controls, year)
    daily, signals, metrics = [], [], []
    for bp in RATES:
        extras = {}
        cd, sg = _one_rate(key, bp, days, packets, controls, traces, domain, extras)
        daily.extend(cd)
        signals.extend(sg)
        positive = [d for d in cd if d["pending_loss_micro"] is not None and d["pending_loss_micro"] > 0]
        before = [r for r in positive if r["scope"] == "BEFORE"]
        peak = max(positive, key=lambda a: a["pending_loss_micro"], default=cd[0])
        early = max(before, key=lambda a: a["pending_loss_micro"], default=None)
        confirmed = sum(r["cash_decomposition_status"] == "OK" for r in cd)
        before_complete = all(r["cash_decomposition_status"] == "OK" for r in cd if r["scope"] == "BEFORE")
        metrics.append({
            **key, "bp": bp, "confirmed_rows": confirmed,
            "premature_days": len(positive), "premature_days_before": len(before),
            "max_premature_micro": peak["pending_loss_micro"] if confirmed == len(cd) else None,
            "max_premature_first_date": peak["date"] if positive and confirmed == len(cd) else None,
            "max_before_micro": (early["pending_loss_micro"] if early else 0) if before_complete else None,
            "max_before_first_date": early["date"] if early and before_complete else None,
            "cash_failures": sum(r["cash_status"] == "FAIL" for r in sg),
            "cash_unknown": sum(r["cash_status"] == "UNKNOWN" for r in sg),
            **{f"{n}_false_pass_{scope.lower()}": sum(r[f"{n}_false_pass"] == 1 and r["scope"] == scope for r in sg)
               for n in ("ignore_sales", "spend_rights") for scope in ("BEFORE", "AT", "AFTER")},
            "both_errors_false_pass": sum(r["ignore_sales_false_pass"] == r["spend_rights_false_pass"] == 1
                                          for r in sg),
            "first_obstacle_date": sg[0]["first_obstacle_date"], "first_obstacle_reasons": sg[0]["first_obstacle_reasons"],
            **extras,
        })
    return daily, signals, traces, metrics
