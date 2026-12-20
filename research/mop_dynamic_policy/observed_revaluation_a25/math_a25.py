"""Точные денежные слои, запасы и переходы по фиксированному пакету."""
from cash_a25 import ZERO, cash_bridge
from inputs_a25 import D, FEE, money, need


RISKY = D("0.8")
NAME = D("0.1")
PATH = ("start", "quantities", "trade_price", "trade_price_fee", "close")
STAGES = ("start", "quantities", "hq_marks_fee", "trade_price", "trade_price_fee", "close")
DRIVERS = {
    "start": "initial_exposure", "quantities": "archived_quantities",
    "trade_price": "execution_prices", "trade_price_fee": "archive_commissions", "close": "close_revaluation",
}


def stamp(packet):
    return {"model": packet.model, "signal": packet.signal, "execution": packet.execution}


def totals(trades, price_mode, fee_mode):
    buys = sells = fees = ZERO
    for t in trades:
        if not t.qty:
            need(t.price is None and not t.fee, f"{t.sid}: кассовое движение по отказу")
            continue
        need(t.status == "full" and t.qty == t.submitted and t.price is not None, f"{t.sid}: неполное исполнение")
        need(t.fee == abs(t.qty) * t.price * FEE, f"{t.sid}: архивная комиссия изменена")
        price = t.mark if price_mode == "mark" else t.price
        fee = {"zero": ZERO, "mark": abs(t.qty) * t.mark * FEE, "actual": t.fee}[fee_mode]
        if t.qty > 0:
            buys += t.qty * price + fee
        else:
            sells += -t.qty * price - fee
        fees += fee
    return buys, sells, fees


def stage(name, value, settled, unsettled, rights):
    # Сначала вычисляется запас каждого выпуска, потом выбирается минимум
    stocks = sum(value.values(), ZERO)
    nav = stocks + settled + unsettled + rights
    need(nav > 0 and all(v >= 0 for v in value.values()), f"{name}: стоимость или NAV")
    individual = {sid: NAME * nav - v for sid, v in value.items()}
    active = [k for k, v in value.items() if v > 0]
    worst = min(active, key=lambda sid: (individual[sid], sid)) if active else None
    return {
        "stage": name, "status": "exact", "reason": "", "nav_usd": nav, "stocks_usd": stocks,
        "settled_usd": settled, "pending_sales_usd": unsettled, "rights_usd": rights,
        "risk_slack_usd": RISKY * nav - stocks,
        "name_slack_usd": individual[worst] if worst else NAME * nav,
        "worst_issue": worst, "issue_exceedances": sum(x < 0 for x in individual.values()),
        "values": value, "name_slacks": individual,
    }


STAGE_FIELDS = (
    "nav_usd", "stocks_usd", "settled_usd", "pending_sales_usd", "rights_usd", "risk_slack_usd",
    "name_slack_usd", "worst_issue", "issue_exceedances",
)


def unknown_stage(name, reason):
    return {"stage": name, "status": "UNKNOWN", "reason": reason, **dict.fromkeys(STAGE_FIELDS),
            "values": {}, "name_slacks": {}}


def opening_marks(packet, admitted, daily):
    sources, problems = {}, []
    for t in packet.trades:
        mark = (daily if t.held else admitted).get((packet.signal, t.sid))
        if mark is None:
            mark = {"price": None, "source": "", "anchor": "", "reason": "missing_signal_mark"}
        allowed = {"daily_marks", "gaps", "continuation_marks", "xel_marks"} if t.held else {"signal_marks"}
        if mark["price"] is None:
            problem = mark["reason"] or "missing_signal_mark"
        elif mark["price"] != t.mark or mark["source"] not in allowed:
            problem = "signal_mark_binding_difference"
        else:
            problem = ""
        sources[t.sid] = {**mark, "reason": problem}
        if problem and (t.held or t.qty):
            problems.append(f"{t.sid}/{problem}")
    return sources, problems


def closing_values(positions, quotes, day):
    missing = []
    selected, values = {}, {}
    for sid, units in sorted(positions.items()):
        r = quotes.get((day, sid))
        if (r is None or r["price"] is None or r["price"] <= 0
                or r["source"] not in {"daily_marks", "gaps", "continuation_marks", "xel_marks"}):
            missing.append(f"{sid}/{r['reason'] if r else 'missing_execution_close_mark'}")
        else:
            values[sid] = units * r["price"]
            selected[sid] = r
    return values, selected, missing


def close_layer(packet, at_trade, evidence, quotes, buy_cost, sale_net):
    bridge, events, reason = cash_bridge(packet, evidence, buy_cost, sale_net)
    info = {
        "archive_close_nav_usd": None, "archive_close_equity_usd": None, "archive_close_cash_usd": None,
        "archive_close_pending_usd": None, "archive_close_rights_usd": None,
        "new_claim_usd": None, "dividends_paid_usd": None, "released_old_sales_usd": None,
        "close_mark_effect_usd": None, "close_nav_change_usd": None,
        "close_stocks_diff_usd": None, "close_nav_diff_usd": None, "close_cash_diff_usd": None,
        "close_pending_diff_usd": None, "close_rights_diff_usd": None,
        "close_position_count_diff": None, "close_claim_count_diff": None,
        "observed_close_value_usd": None, "positions_with_observed_close": None, "missing_close_positions": None,
        "close_cash_from_inputs_usd": None, "close_pending_from_inputs_usd": None, "close_rights_from_inputs_usd": None,
    }
    archived = packet.archived_end
    if archived is not None:
        for target, label in (("nav", "nav"), ("equity", "marked_positions"), ("cash", "settled_cash"),
                              ("pending", "unsettled_sales"), ("rights", "dividend_receivables")):
            info[f"archive_close_{target}_usd"] = money(archived[f"{label}_usd"])
    if bridge is None:
        return unknown_stage("close", reason), {}, None, events, info
    info.update(new_claim_usd=bridge["new_claim"], dividends_paid_usd=bridge["dividend_paid"],
                released_old_sales_usd=bridge["released_sale_cash"],
                close_cash_from_inputs_usd=bridge["settled"], close_pending_from_inputs_usd=bridge["unsettled"],
                close_rights_from_inputs_usd=bridge["rights"])
    positions = bridge["positions"]
    if archived is not None:
        for field, key in (("cash", "settled"), ("pending", "unsettled"), ("rights", "rights")):
            info[f"close_{field}_diff_usd"] = bridge[key] - info[f"archive_close_{field}_usd"]
        info["close_position_count_diff"] = len(positions) - archived["position_count"]
        info["close_claim_count_diff"] = bridge["open_claim_count"] - archived["receivable_count"]
    values, selected, missing = closing_values(positions, quotes, packet.execution)
    info.update(observed_close_value_usd=sum(values.values(), ZERO),
                positions_with_observed_close=len(values), missing_close_positions=len(missing))
    if missing:
        return unknown_stage("close", "|".join(missing)), selected, positions, events, info
    end = stage("close", values, bridge["settled"], bridge["unsettled"], bridge["rights"])
    mark_effect = end["stocks_usd"] - at_trade["stocks_usd"]
    info.update(close_mark_effect_usd=mark_effect, close_nav_change_usd=end["nav_usd"] - at_trade["nav_usd"])
    need(end["nav_usd"] == at_trade["nav_usd"] + mark_effect + bridge["new_claim"],
         f"{packet.model} {packet.signal}: разложение NAV на закрытии")
    if archived is None:
        return unknown_stage("close", "missing_archived_daily_valuation"), selected, positions, events, info
    info["close_stocks_diff_usd"] = end["stocks_usd"] - info["archive_close_equity_usd"]
    info["close_nav_diff_usd"] = end["nav_usd"] - info["archive_close_nav_usd"]
    if any(v for k, v in info.items() if "_diff" in k):
        end = unknown_stage("close", "archived_close_reconciliation_difference")
    return end, selected, positions, events, info


def evaluate(packet, admitted, daily, evidence):
    opening, problems = opening_marks(packet, admitted, daily)
    start_values = {t.sid: t.held * t.mark for t in packet.trades}
    filled_values = {t.sid: (t.held + t.qty) * t.mark for t in packet.trades}
    result = {"start": stage("start", start_values, packet.settled, packet.unsettled, packet.receivables)}
    need(result["start"]["nav_usd"] == packet.nav, "Исходный NAV")
    stage_totals = {}
    for name, price_mode, fee_mode in (
        ("quantities", "mark", "zero"), ("hq_marks_fee", "mark", "mark"),
        ("trade_price", "actual", "zero"), ("trade_price_fee", "actual", "actual"),
    ):
        buy, sale, fee = totals(packet.trades, price_mode, fee_mode)
        stage_totals[name] = (buy, sale, fee)
        result[name] = stage(name, filled_values, packet.settled - buy, packet.unsettled + sale, packet.receivables)
    need(result["quantities"]["nav_usd"] == packet.nav, "Количество по отметкам сохраняет NAV")
    need(result["hq_marks_fee"]["nav_usd"] == packet.nav - stage_totals["hq_marks_fee"][2],
         "Мост к условной комиссии штаба")
    price_effect = sum((t.qty * (t.mark - t.price) for t in packet.trades if t.qty), ZERO)
    buys, sales, fees = stage_totals["trade_price_fee"]
    need(result["trade_price"]["nav_usd"] == packet.nav + price_effect
         and result["trade_price_fee"]["nav_usd"] == packet.nav + price_effect - fees,
         "Эффект цены сделки и ровно одна комиссия")
    close, marks, positions, events, components = close_layer(
        packet, result["trade_price_fee"], evidence, daily, buys, sales,
    )
    result["close"] = close
    if problems:
        limitation = "|".join(problems)
        for name in STAGES[:-1]:
            result[name]["status"] = "UNKNOWN"
            result[name]["reason"] = limitation
    components = {
        **stamp(packet), "source_nav_usd": packet.nav, "qty_only_nav_usd": result["quantities"]["nav_usd"],
        "mark_buy_cost_usd": stage_totals["quantities"][0], "mark_sale_net_usd": stage_totals["quantities"][1],
        "hq_conditional_fee_usd": stage_totals["hq_marks_fee"][2],
        "hq_mark_settled_usd": result["hq_marks_fee"]["settled_usd"],
        "hq_mark_pending_usd": result["hq_marks_fee"]["pending_sales_usd"],
        "actual_buy_cost_usd": buys, "actual_sale_net_usd": sales, "actual_commission_usd": fees,
        "execution_price_effect_usd": price_effect, "actual_marked_nav_usd": result["trade_price_fee"]["nav_usd"],
        "opening_status": "UNKNOWN" if problems else "exact", "opening_reason": "|".join(problems),
        "close_status": close["status"], "close_reason": close["reason"],
        **components,
    }
    return result, opening, marks, positions, events, components


def observed_metrics(stages):
    hq = stages["hq_marks_fee"]
    start = stages["start"]
    return {
        "start_total_ok": int(start["risk_slack_usd"] >= 0), "start_name_ok": int(start["name_slack_usd"] >= 0),
        "total_slack_usd_exact": hq["risk_slack_usd"], "name_slack_usd_exact": hq["name_slack_usd"],
        "total_ok": int(hq["risk_slack_usd"] >= 0), "name_ok": int(hq["name_slack_usd"] >= 0),
    }


def transition(previous, current):
    if previous >= 0 > current:
        return "new_excess"
    if previous < 0 <= current:
        return "cured"
    if previous < 0 and current < 0:
        return "continuing_excess"
    return "within"


def replay_transitions(packet, result, components):
    rows = []
    issues = sorted({sid for x in result.values() for sid in x["values"]})
    for key in ("total", "any_issue", *issues):
        if key == "total":
            values = [result[s]["risk_slack_usd"] for s in PATH]
        elif key == "any_issue":
            values = [result[s]["name_slack_usd"] for s in PATH]
        else:
            values = [None if result[s]["status"] != "exact"
                      else result[s]["name_slacks"].get(key, NAME * result[s]["nav_usd"]) for s in PATH]
        for j, name in enumerate(PATH):
            current = values[j]
            previous = values[j - 1] if j else None
            if (current is None or result[name]["status"] != "exact"
                    or j and (previous is None or result[PATH[j - 1]]["status"] != "exact")):
                continue
            status = ("initial_excess" if current < 0 else "within") if previous is None else transition(previous, current)
            if status == "within":
                continue
            primary = DRIVERS[name]
            if j and status == "continuing_excess":
                primary = ""
            if name == "close" and status in ("new_excess", "cured"):
                coefficient = RISKY if key == "total" else NAME
                rights_effect = coefficient * components["new_claim_usd"]
                if transition(previous, current - rights_effect) != status:
                    primary = "new_cash_entitlement"
            before_issue = result[PATH[j - 1]]["worst_issue"] if j and key == "any_issue" else None
            after_issue = result[name]["worst_issue"] if key == "any_issue" else None
            rows.append({
                **stamp(packet), "constraint": "stocks_80pct" if key == "total" else
                "any_issue_10pct" if key == "any_issue" else "one_issue_10pct",
                "security_id": key if key in issues else "", "stage": name,
                "transition": status, "primary_factor": primary,
                "before_slack_usd": previous, "after_slack_usd": current,
                "delta_slack_usd": current - previous if previous is not None else None,
                "before_worst_issue": before_issue, "after_worst_issue": after_issue,
            })
    return rows
