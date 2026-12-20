"""Построчная сверка закрытий и точное разложение сохраненных переходов."""
from episodes import sign, union_status
from inputs_a27 import CASH_FIELDS, D, ORIGIN, ZERO, money, need, stamp


RISKY = D("0.8")
NAME = D("0.1")
MARK_SOURCES = {"daily_marks", "gaps", "continuation_marks", "xel_marks"}


def amount(qty, price):
    if qty is None:
        return None
    if not qty:
        return ZERO
    return None if price is None else qty * price


def difference(a, b):
    return a - b if a is not None and b is not None else None


def total(values):
    seq = tuple(values)
    return None if None in seq else sum(seq, ZERO)


def read_mark(mark, qty):
    if qty is None:
        return None, "", "", "unconfirmed_quantity"
    if not qty:
        return None, "", "", ""
    if mark is None:
        return None, "", "", "missing_dated_close"
    price = mark["price"]
    if price is None or price <= 0 or mark["source"] not in MARK_SOURCES:
        return None, mark["source"], mark["anchor"], mark["reason"] or "unconfirmed_dated_close"
    return price, mark["source"], mark["anchor"], ""


def quote_scope(accounts, dates):
    return {
        day: {sid for account in accounts.values() for sid in account[day].holdings}
        for day in dates[1:]
    }


def audit_day(book, day, session, state, previous, quotes, signal, execution):
    saved = book.daily[day]
    nav = money(saved["nav_usd"])
    need(nav > 0, f"{book.name} {day}: архивный NAV")
    archive_stocks = money(saved["marked_positions_usd"])
    prior_ids = set(previous.holdings) | previous.unknown_positions if previous else set()
    live = set(state.holdings) | state.unknown_positions
    traded = {x.sid for x in book.fills.get(day, ())}
    rows = {}
    for sid in sorted(live | prior_ids | traded):
        qty = None if sid in state.unknown_positions else state.holdings.get(sid, ZERO)
        price, source, anchor, reason = read_mark(quotes.get((day, sid)), qty)
        value = amount(qty, price)
        slack = None if value is None else NAME * nav - value
        rows[sid] = {
            "book": book.name, "date": day, "security_id": sid, "quantity": qty, "mark_usd": price,
            "mark_source": source, "mark_anchor": anchor, "mark_gap": reason,
            "equity_usd": value, "archive_nav_usd": nav, "name_slack_usd": slack, "status": sign(slack),
        }
    equity = total(x["equity_usd"] for x in rows.values())
    checked_equity = sum((x["equity_usd"] for x in rows.values() if x["equity_usd"] is not None), ZERO)
    rebuilt_nav = total((equity, state.settled, state.unsettled, state.rights))
    realized = (state.settled, state.unsettled, state.rights)
    archive_cash = tuple(money(saved[k]) for k in CASH_FIELDS)
    discrepancies = {
        "nav_diff_usd": difference(rebuilt_nav, nav),
        "stock_diff_usd": difference(equity, archive_stocks),
        "settled_diff_usd": difference(realized[0], archive_cash[0]),
        "unsettled_diff_usd": difference(realized[1], archive_cash[1]),
        "rights_diff_usd": difference(realized[2], archive_cash[2]),
        "positions_count_diff": None if state.unknown_positions else len(state.holdings) - saved["position_count"],
        "receivable_count_diff": difference(state.claim_count, saved["receivable_count"]),
    }
    known_diff = any(v for v in discrepancies.values() if v is not None)
    proof = "STOP" if known_diff else "UNKNOWN" if None in discrepancies.values() else "exact"
    risk_slack = RISKY * nav - archive_stocks
    name_status = union_status(r["status"] for r in rows.values())
    ranked = [x for x in rows.values() if x["quantity"] and x["name_slack_usd"] is not None]
    worst = min(ranked, key=lambda x: (x["name_slack_usd"], x["security_id"])) if ranked else None
    minimum = worst["name_slack_usd"] if worst else (None if live else NAME * nav)
    data = {
        "book": book.name, "date": day, "initial": day == ORIGIN, "signal": signal, "execution_session": execution,
        "actual_fill_rows": len(traded), "close_at_utc": stamp(session["close_at_utc"]).isoformat(),
        "mark_available_at_utc": stamp(session["daily_bar_available_at_utc"]).isoformat(),
        "proof": proof, "proof_reasons": "|".join((*state.reasons, *(
            f"{r['security_id']}/{r['mark_gap']}" for r in rows.values() if r["mark_gap"]
        ), *(f"{k}={v}" for k, v in discrepancies.items() if v is not None and v))),
        "archive_nav_usd": nav, "archive_equity_usd": archive_stocks,
        "archive_settled_usd": archive_cash[0], "archive_unsettled_usd": archive_cash[1],
        "archive_rights_usd": archive_cash[2], "archive_position_count": saved["position_count"],
        "archive_right_count": saved["receivable_count"], "rebuilt_nav_usd": rebuilt_nav,
        "rebuilt_equity_usd": equity, "known_equity_usd": checked_equity, "rebuilt_settled_usd": state.settled,
        "rebuilt_unsettled_usd": state.unsettled, "rebuilt_rights_usd": state.rights,
        "reconstructed_position_count": None if state.unknown_positions else len(state.holdings),
        "reconstructed_right_count": state.claim_count, "unknown_position_marks": sum(
            bool(r["mark_gap"]) for r in rows.values()
        ), **discrepancies,
        "stock_slack_usd": risk_slack, "stock_status": sign(risk_slack),
        "minimum_known_name_slack_usd": minimum,
        "worst_known_issue": worst["security_id"] if worst else "",
        "name_status": name_status, "either_status": union_status((sign(risk_slack), name_status)),
        "new_claim_usd": state.accrued, "paid_claim_usd": state.paid, "sale_settlement_usd": state.released,
        "commission_usd": state.fees, "buy_outlay_usd": state.buys, "sale_net_usd": state.sales,
        "share_basis_changes": len(state.ratios),
    }
    return data, rows


def zero_issue(model, day, sid, nav):
    return {"book": model, "date": day, "security_id": sid, "quantity": ZERO,
            "mark_usd": None, "mark_source": "", "mark_anchor": "", "mark_gap": "", "equity_usd": ZERO,
            "archive_nav_usd": nav, "name_slack_usd": NAME * nav, "status": "OK"}


def one_flow(previous, current, fill, ratio):
    q0, q1 = previous["quantity"], current["quantity"]
    p0, p1 = previous["mark_usd"], current["mark_usd"]
    qty = fill.qty if fill else ZERO
    buying, selling = max(qty, ZERO), max(-qty, ZERO)
    purchased = amount(buying, p1)
    prior_sale = amount(selling, p0)
    buy_gain = difference(purchased, buying * fill.price if fill else ZERO)
    sale_gain = difference(selling * fill.price if fill else ZERO, prior_sale)
    if ratio != 1 and not qty:
        retained_change = difference(current["equity_usd"], previous["equity_usd"])
    else:
        remain = q0 - selling if q0 is not None else None
        retained_change = difference(amount(remain, p1), amount(remain, p0))
    return {
        "units_change": difference(q1, q0), "split_ratio": ratio, "buy_units": buying, "sale_units": selling,
        "retained_price_effect_usd": retained_change, "realized_sale_effect_usd": sale_gain,
        "new_purchase_mark_effect_usd": buy_gain, "equity_quantity_effect_usd": difference(purchased, prior_sale),
        "equity_change_usd": difference(current["equity_usd"], previous["equity_usd"]),
        "own_commission_usd": fill.fee if fill else ZERO,
    }


FLOW_FIELDS = ("retained_price_effect_usd", "realized_sale_effect_usd", "new_purchase_mark_effect_usd",
               "equity_quantity_effect_usd", "equity_change_usd", "own_commission_usd")


def flows_for_day(book, prior_day, day, prior_issues, issues, state):
    sid_set = sorted(prior_issues.keys() | issues.keys())
    fills = {x.sid: x for x in book.fills.get(day["date"], ())}
    rows = {}
    for sid in sid_set:
        left = prior_issues.get(sid) or zero_issue(book.name, prior_day["date"], sid, prior_day["archive_nav_usd"])
        right = issues.get(sid) or zero_issue(book.name, day["date"], sid, day["archive_nav_usd"])
        k = one_flow(left, right, fills.get(sid), state.ratios.get(sid, D(1)))
        rows[sid] = {
            "book": book.name, "date": day["date"], "security_id": sid, "previous_units": left["quantity"],
            **k, "previous_slack_usd": left["name_slack_usd"],
            "slack_change_usd": difference(right["name_slack_usd"], left["name_slack_usd"]),
        }
    assets = {k: total(r[k] for r in rows.values()) for k in FLOW_FIELDS}
    nav_change = day["archive_nav_usd"] - prior_day["archive_nav_usd"]
    bridge_change = total((assets["retained_price_effect_usd"], assets["realized_sale_effect_usd"],
                           assets["new_purchase_mark_effect_usd"], -state.fees, state.accrued))
    equity_bridge = total((assets["retained_price_effect_usd"], assets["equity_quantity_effect_usd"]))
    observed_eq_change = day["archive_equity_usd"] - prior_day["archive_equity_usd"]
    nav_delta = difference(bridge_change, nav_change)
    stock_delta = difference(equity_bridge, observed_eq_change)
    bridge_status = ("STOP" if any(v for v in (nav_delta, stock_delta) if v is not None)
                     else "UNKNOWN" if None in (nav_delta, stock_delta) else "exact")
    flows = {
        "book": book.name, "date": day["date"], "previous_date": prior_day["date"], "status": bridge_status,
        "actual_fill_rows": day["actual_fill_rows"], "signal": day["signal"],
        "share_basis_changes": len(state.ratios), **assets,
        "new_claims_usd": state.accrued, "dividends_paid_usd": state.paid,
        "settled_old_sales_usd": state.released, "commission_usd": state.fees,
        "archive_nav_change_usd": nav_change, "decomposed_nav_change_usd": bridge_change,
        "nav_change_diff_usd": nav_delta, "stock_change_diff_usd": stock_delta,
        "aggregate_slack_change_usd": day["stock_slack_usd"] - prior_day["stock_slack_usd"],
    }
    return flows, rows
