"""Знаменатели, отрезки и денежные границы наблюдаемых превышений."""
from bisect import bisect_left

from audit_a27 import FLOW_FIELDS, NAME, RISKY, difference, total, zero_issue
from episodes import episodes, sign, union_status
from inputs_a27 import MODELS, ZERO


KINDS = {"stocks_80pct": "stock_status", "any_issue_10pct": "name_status", "either": "either_status"}


def title(model, kind, sid=""):
    return {"book": model, "constraint": kind, "security_id": sid}


def tally(values):
    return {"sessions": len(values), "excess_days": values.count("EXCESS"),
            "ok_days": values.count("OK"), "unknown_days": values.count("UNKNOWN")}


def issue_slack(issues, days, model, date, sid):
    r = issues[model, date].get(sid)
    return r["name_slack_usd"] if r is not None else NAME * days[model, date]["archive_nav_usd"]


def wallet_series(all_dates, days, issues):
    series = {}
    for model in MODELS:
        joint = [days[model, date] for date in all_dates]
        for kind, field in KINDS.items():
            series[model, kind, ""] = [
                (x[field], x["stock_slack_usd"] if kind == "stocks_80pct" else None, x["archive_nav_usd"])
                for x in joint
            ]
        sids = sorted({sid for date in all_dates for sid in issues[model, date]})
        for sid in sids:
            series[model, "one_issue_10pct", sid] = [
                (sign(value), value, day["archive_nav_usd"])
                for day in joint
                for value in (issue_slack(issues, days, model, day["date"], sid),)
            ]
    return series


def book_count(all_dates, series, episodes_rows, new_rows):
    result = []
    for model in (*MODELS, "all_book_sessions", "union_of_dates"):
        for kind in KINDS:
            if model in MODELS:
                values = [x[0] for x in series[model, kind, ""][1:]]
            elif model == "all_book_sessions":
                values = [x[0] for m in MODELS for x in series[m, kind, ""][1:]]
            else:
                values = [union_status(series[m, kind, ""][i][0] for m in MODELS)
                          for i in range(1, len(all_dates))]
            own_events = [x for x in new_rows if x["constraint"] == kind and
                          (x["book"] == model or model == "all_book_sessions")]
            result.append({
                **title(model, kind), **tally(values),
                "confirmed_episodes": (sum(x["constraint"] == kind and
                                          (x["book"] == model or model == "all_book_sessions")
                                          for x in episodes_rows) if kind == "stocks_80pct" and model != "union_of_dates"
                                      else None),
                "new_after_ok_days": len(own_events) if model != "union_of_dates" else None,
                "new_between_packages_after_ok_close": (
                    sum(x["between_after_ok_package"] for x in own_events) if model != "union_of_dates" else None
                ),
            })
    return result


def episode_report(dates, days, issues, executions):
    series = wallet_series(dates, days, issues)
    intervals, transitions, issue_counts = [], [], []
    closing_dates = sorted(executions.values())
    indices = [bisect_left(dates, day) for day in closing_dates]
    for (model, kind, sid), states in series.items():
        local = []
        if kind in {"stocks_80pct", "one_issue_10pct"}:
            local = episodes(dates, [(v, nav) for _, v, nav in states])
            intervals.extend({**title(model, kind, sid), **state} for state in local)
        if sid:
            issue_counts.append({
                **title(model, kind, sid), **tally([s for s, _, _ in states[1:]]),
                "held_sessions": sum(bool(issues[model, date].get(sid, {}).get("quantity")) for date in dates[1:]),
                "unknown_quantity_sessions": sum(
                    sid in issues[model, date] and issues[model, date][sid]["quantity"] is None for date in dates[1:]
                ), "confirmed_episodes": len(local),
            })
        for i, current in enumerate(states[1:], 1):
            if states[i - 1][0] != "OK" or current[0] != "EXCESS":
                continue
            date = dates[i]
            row = days[model, date]
            j = bisect_left(indices, i) - 1
            base_status = states[indices[j]][0] if j >= 0 else ""
            between = not row["signal"] and not row["execution_session"]
            transitions.append({
                **title(model, kind, sid), "date": date, "prior_date": dates[i - 1],
                "book_fill_rows": row["actual_fill_rows"], "signal_date": row["signal"],
                "execution_session": row["execution_session"], "strictly_between_packages": between,
                "previous_first_close": closing_dates[j] if j >= 0 else "", "previous_first_close_status": base_status,
                "between_after_ok_package": between and base_status == "OK", "slack_usd": current[1],
            })
    return intervals, transitions, issue_counts, book_count(dates, series, intervals, transitions)


def negate(value):
    return -value if value is not None else None


def boundary_components(daily_flow, exposure_flow, coefficient):
    def nav_part(name):
        x = daily_flow[name]
        return coefficient * x if x is not None else None

    own_retained = exposure_flow["retained_price_effect_usd"]
    basis = {
        "retained_price_contribution_usd": None if own_retained is None
        else total((nav_part("retained_price_effect_usd"), -own_retained)),
        "realized_sale_price_contribution_usd": nav_part("realized_sale_effect_usd"),
        "bought_price_contribution_usd": nav_part("new_purchase_mark_effect_usd"),
        "quantity_contribution_usd": negate(exposure_flow["equity_quantity_effect_usd"]),
        "commission_contribution_usd": negate(nav_part("commission_usd")),
        "new_claim_contribution_usd": nav_part("new_claims_usd"),
    }
    return basis


def boundary_rows(intervals, days, issues, flows, per_issue_flows):
    output = []
    zero_flow = {k: ZERO for k in FLOW_FIELDS}
    for episode in intervals:
        model, kind, sid = (episode[k] for k in ("book", "constraint", "security_id"))
        anchors = [("start", episode["start"])]
        if episode["recovery_exact"]:
            anchors.append(("recovery", episode["recovery_exact"]))
        elif episode["first_observed_ok"]:
            anchors.append(("observed_ok_after_gap", episode["first_observed_ok"]))
        else:
            anchors.append(("last_confirmed_excess", episode["last_excess"]))
        for edge, date in anchors:
            day = days[model, date]
            flow = flows[model, date]
            before = flow["previous_date"]
            prior_day = days[model, before]
            old_nav, new_nav = prior_day["archive_nav_usd"], day["archive_nav_usd"]
            if sid:
                left = issues[model, before].get(sid) or zero_issue(model, before, sid, old_nav)
                right = issues[model, date].get(sid) or zero_issue(model, date, sid, new_nav)
                current, prior = right["name_slack_usd"], left["name_slack_usd"]
                old_equity, new_equity = left["equity_usd"], right["equity_usd"]
                changed = per_issue_flows[model, date].get(sid, {})
                contribution = boundary_components(flow, changed or zero_flow, NAME)
            else:
                current, prior = day["stock_slack_usd"], prior_day["stock_slack_usd"]
                old_equity, new_equity = prior_day["archive_equity_usd"], day["archive_equity_usd"]
                contribution = boundary_components(flow, flow, RISKY)
                left, right, changed = {}, {}, {}
            delta = difference(current, prior)
            rebuilt = total(contribution.values())
            residual = difference(rebuilt, delta)
            status = "UNKNOWN" if residual is None else "STOP" if residual else "exact"
            output.append({
                **title(model, kind, sid), "episode_start": episode["start"], "boundary": edge,
                "date": date, "previous_date": before, "proof": status,
                "book_fill_rows": day["actual_fill_rows"], "signal_date": day["signal"],
                "execution_session": day["execution_session"],
                "prior_nav_usd": old_nav, "nav_usd": new_nav,
                "prior_equity_usd": old_equity, "equity_usd": new_equity,
                "prior_units": left.get("quantity"), "current_units": right.get("quantity"),
                "prior_close_mark_usd": left.get("mark_usd"), "close_mark_usd": right.get("mark_usd"),
                "own_split_ratio": changed.get("split_ratio"),
                "own_buy_units": changed.get("buy_units"), "own_sale_units": changed.get("sale_units"),
                "own_commission_usd": changed.get("own_commission_usd"),
                "share_basis_changes": day["share_basis_changes"],
                "prior_slack_usd": prior, "slack_usd": current, "slack_change_usd": delta,
                **contribution, "unexplained_slack_change_usd": residual,
                "dividends_paid_usd": flow["dividends_paid_usd"], "released_sales_usd": flow["settled_old_sales_usd"],
            })
    return output
