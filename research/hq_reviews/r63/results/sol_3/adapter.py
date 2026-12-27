"""Два независимых срока поступления денег при неизменных пакетах"""

import csv
import importlib.util
from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HQ = "research/hq_reviews"
R62_ADAPTER = f"{HQ}/r62/results/sol_3/adapter.py"
SETTLEMENTS = f"{HQ}/r25/results/terra_b/final/settlements.csv"
SETTLEMENT_COLUMNS = ("sale_date", "settlement_t_plus_2", "first_open_on_or_after", "first_open_strictly_after",
                      "actual_cash_available", "r22_short_queue")
HOLD = "FULL_HOLD"


def load_r62():
    spec = importlib.util.spec_from_file_location("r62_financial_panel", ROOT / R62_ADAPTER)
    source = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(source)
    return source


panel = load_r62()
Issue, need = panel.Issue, panel.need
MODELS, CENT, FEE = panel.MODELS, panel.CENT, panel.FEE


def read_settlements(end):
    path = ROOT / SETTLEMENTS
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        need(tuple(reader.fieldnames or ()) == SETTLEMENT_COLUMNS, path.name, "SETTLEMENT_SCHEMA")
        rows = [r for r in reader if panel.iso(r["sale_date"], path.name) <= end]
    return {key[0]: row for key, row in panel.by_fields(rows, ("sale_date",), path.name).items()}


def sale_schedule(date, key, settlements, next_open):
    record = settlements.get(date)
    need(record is not None, key, "MISSING_SETTLEMENT_ROW", "UNKNOWN")
    settle = next_open.get(next_open.get(date))
    release = next_open.get(settle)
    for name, expected in (("settlement_t_plus_2", settle), ("first_open_strictly_after", release)):
        value = record[name]
        need(value not in (None, "", "UNKNOWN") or expected is None, key, f"MISSING_{name.upper()}", "UNKNOWN")
        need(value == (expected or "UNKNOWN"), key, f"CONFLICTING_{name.upper()}")
    return settle or "OUTSIDE_CALENDAR", release or "OUTSIDE_CALENDAR"


def trade_money(model, date, orders, settlements, next_open):
    sales, buy_fee, filled_at_limit = [], 0, 0
    for row in orders:
        sid = row["security_id"]
        key = f"{model}/{date}/{sid}"
        quantity = panel.number(row, "fill", key)
        if not quantity:
            continue
        close, limit, fee = (panel.number(row, f, key) for f in ("close_cents", "limit_cents", "fee_micro"))
        need((quantity > 0 and close <= limit) or (quantity < 0 and close >= limit), key, "FILL_OUTSIDE_LIMIT")
        if quantity > 0:
            buy_fee += fee
            filled_at_limit += quantity * limit * (CENT + FEE)
            continue
        settle, release = sale_schedule(date, key, settlements, next_open)
        gross = -quantity * close * CENT
        sales.append(dict(model=model, signal=row["signal"], security_id=sid, sale_date=date, shares=-quantity,
                          close_cents=close, gross_micro=gross, sale_fee_micro=fee, receivable_micro=gross - fee,
                          settlement_t_plus_2=settle, first_model_open=release, actual_spendability="UNKNOWN"))
    return sales, buy_fee, filled_at_limit


def observe_day(day, data, days, executions, prior, history, cumulative, schedule, next_open):
    states, _, awards, payments, unpriced, submissions = panel.inspect_day(day, data, {}, days, executions, prior)
    current_orders = panel.model_group(data["orders"].get(day, []), day)
    reserved = {r["model"]: r for r in submissions}
    new_sales, balances, packages = [], [], []
    updated = {}
    for model in MODELS:
        vals, _, _ = states[model]
        if not prior:
            updated[model] = vals["cash"]
            balances.append(dict(model=model, date=day, cash_prior_close_micro=vals["cash"], gross_sell_micro=0,
                                 sale_fee_micro=0, new_receivable_micro=0, sale_release_open_micro=0,
                                 pending_at_close_micro=0, cash_before_buy_micro=vals["cash"], buy_debit_micro=0,
                                 div_pay_after_trade_micro=0, cash_at_close_micro=vals["cash"],
                                 cash_and_pending_check_micro=vals["cash"]))
            continue
        todays_sales, buy_fee, filled_at_limit = trade_money(model, day, current_orders[model], schedule, next_open)
        previous = prior[model][0]
        all_sales = history[model] + todays_sales
        released = sum(r["receivable_micro"] for r in all_sales if r["first_model_open"] == day)
        pending = sum(r["receivable_micro"] for r in all_sales
                      if r["first_model_open"] == "OUTSIDE_CALENDAR" or r["first_model_open"] > day)
        new_receivable = sum(r["receivable_micro"] for r in todays_sales)
        sale_fee = sum(r["sale_fee_micro"] for r in todays_sales)
        paid = sum(r["amount_micro"] for r in payments if r["model"] == model)
        debit = vals["buy"] + buy_fee
        before = previous["cash"] + released
        pool = cumulative[model] + new_receivable + paid - debit
        key = f"{model}/{day}"
        need(pending == vals["pending"], f"{key}/pending", "SETTLEMENT_QUEUE_MISMATCH")
        need(pending == previous["pending"] + new_receivable - released, f"{key}/pending", "PENDING_ROLL_FORWARD_MISMATCH")
        need(before >= debit, f"{key}/execution", "BASE_EXECUTION_UNFUNDED")
        need(vals["cash"] == before - debit + paid, f"{key}/cash", "CASH_OPEN_BUYS_PAY_MISMATCH")
        need(vals["cash"] + pending == pool, f"{key}/cash_plus_pending", "INDEPENDENT_CUMULATIVE_CASH_MISMATCH")
        new_sales.extend(todays_sales)
        updated[model] = pool
        balances.append(dict(model=model, date=day, cash_prior_close_micro=previous["cash"], gross_sell_micro=vals["sell"],
                             sale_fee_micro=sale_fee, new_receivable_micro=new_receivable, sale_release_open_micro=released,
                             pending_at_close_micro=pending, cash_before_buy_micro=before, buy_debit_micro=debit,
                             div_pay_after_trade_micro=paid, cash_at_close_micro=vals["cash"], cash_and_pending_check_micro=pool))
        if model in reserved:
            package = reserved[model]
            reserve = package["reserve_micro"]
            need(debit <= reserve, f"{key}/reserve", "DEBIT_ABOVE_LIMIT_RESERVE")
            packages.append(dict(**package, reserve_slack_micro=previous["cash"] - reserve, sale_release_open_micro=released,
                                 cash_before_buy_micro=before, gross_buy_micro=vals["buy"], buy_fee_micro=buy_fee,
                                 buy_debit_micro=debit, unused_reserve_micro=reserve - debit,
                                 unfilled_buy_reserve_micro=reserve - filled_at_limit,
                                 filled_price_saving_micro=filled_at_limit - debit,
                                 execution_slack_micro=before - debit, new_receivable_micro=new_receivable,
                                 div_pay_after_trade_micro=paid, cash_at_close_micro=vals["cash"]))
    return states, updated, balances, packages, new_sales, awards, payments, unpriced


def read_panel(folder, end):
    tables = {}
    for name, schema in panel.SCHEMAS.items():
        by_date = defaultdict(list)
        for row in panel.labeled_rows(Path(folder) / f"{name}.csv", end, schema.split()):
            by_date[row["date"]].append(row)
        tables[name] = by_date
    return tables


def analyze(folder, end):
    """Вернуть расчеты только на непрерывном подтвержденном префиксе"""
    accepted, balances, packages, sales, awards, payments, unresolved = [], [], [], [], [], [], []
    history = defaultdict(list)
    prior, cumulative, decisions = {}, {}, {}
    status, issues = "OK", []
    try:
        panel.iso(end, "end")
        need(panel.START <= end <= panel.END, "end", "END_OUTSIDE_AUTHORIZED_SCOPE")
        days, decisions, next_open = panel.calendar(ROOT, end)
        executions = {execute: signal for signal, execute in decisions.items()}
        schedule, data = read_settlements(end), read_panel(folder, end)
        expected = set(days)
        dates = expected | set().union(*(set(values) for values in data.values()))
        for day in sorted(dates):
            need(day in expected, day, "DATE_OUTSIDE_CALENDAR")
            prior, cumulative, daily, packet, sold, earned, paid, unknown = observe_day(
                day, data, days, executions, prior, history, cumulative, schedule, next_open)
            accepted.append(day)
            balances.extend(daily)
            packages.extend(packet)
            sales.extend(sold)
            awards.extend(earned)
            payments.extend(paid)
            unresolved.extend(unknown)
            for row in sold:
                history[row["model"]].append(row)
        need(end in expected, end, "REQUESTED_DATE_NOT_A_SESSION", "UNKNOWN")
    except Issue as err:
        status, issues = err.status, [err.detail]

    risk, stress_tables = stress(accepted, packages, sales, payments)
    last = accepted[-1] if accepted else None
    deferred = [day for day, execution in decisions.items() if last and day <= last < execution]
    summary = dict(requested_end=end, dates=len(accepted), transitions_per_book=max(0, len(accepted) - 1),
                   valuation_rows=len(balances), submitted_orders=sum(r["submitted"] for r in packages),
                   book_decisions=len(packages), sales=len(sales), rights_rows=len(awards) + len(payments) + len(unresolved),
                   source_unknown_without_position=len(unresolved), signals_without_execution_in_prefix=deferred,
                   actual_spendability="UNKNOWN", actual_payment="UNKNOWN", stress=risk)
    rows = dict(sales=sales, daily_cash_check=balances, packages=packages, unknown_rights=unresolved, **stress_tables)
    return dict(status=status, end=last, issues=issues, summary=summary, rows=rows)


def steps(receipts, horizon):
    increments = Counter()
    for boundary, row in receipts:
        increments[boundary] += row["amount_micro"]
    losses, held = [], 0
    for lag in range(horizon + 1):
        held += increments[lag]
        losses.append(held)
    return losses, sum(increments.values())


def profiles(days, packages, sales, payments):
    index = {date: i for i, date in enumerate(days)}
    tape = defaultdict(list)
    for row in sales:
        release = row["first_model_open"]
        if release in index:
            tape[row["model"]].append(dict(kind="SALE", date=row["sale_date"], security_id=row["security_id"],
                                           receipt_date=release, amount_micro=row["receivable_micro"]))
    for row in payments:
        if row["amount_micro"]:
            tape[row["model"]].append(dict(kind="DIVIDEND", date=row["origin"], security_id=row["security_id"],
                                           receipt_date=row["pay_date"], amount_micro=row["amount_micro"]))
    result = []
    for package in packages:
        model, signal = package["model"], package["signal"]
        phases = [
            ("RESERVE", signal, package["cash_micro"], package["reserve_micro"]),
            ("EXECUTION", package["execution"], package["cash_before_buy_micro"], package["buy_debit_micro"]),
        ]
        for phase, date, available, required in phases:
            cutoff = index[date]
            elig = {"SALE": [], "DIVIDEND": []}
            for row in tape[model]:
                final_close = cutoff - (phase == "EXECUTION" and row["kind"] == "DIVIDEND")
                receipt = index[row["receipt_date"]]
                if receipt <= final_close:
                    elig[row["kind"]].append((final_close - receipt + 1, row))
            sale_loss, sale_hold = steps(elig["SALE"], len(days) - 1)
            div_loss, div_hold = steps(elig["DIVIDEND"], len(days) - 1)
            result.append(dict(model=model, phase=phase, date=date, signal=signal, available_micro=available,
                               required_micro=required, slack_micro=available - required, eligible=elig,
                               sale_loss=sale_loss, sale_hold=sale_hold, div_loss=div_loss, div_hold=div_hold))
    return sorted(result, key=lambda p: (p["date"], p["phase"] != "EXECUTION", p["model"]))


def loss(point, source, lag):
    return point[f"{source}_hold"] if lag == HOLD else point[f"{source}_loss"][lag]


def margin(point, sale_lag, div_lag):
    return point["slack_micro"] - loss(point, "sale", sale_lag) - loss(point, "div", div_lag)


def frontier(points, horizon):
    """Точный остаток допустимой задержки выплат на каждой ступени выручки"""
    rows = []
    for sale_lag in [*range(horizon + 1), HOLD]:
        thresholds = [p["slack_micro"] - loss(p, "sale", sale_lag) for p in points]
        max_div_lag = min(bisect_right(p["div_loss"], slack) - 1 for p, slack in zip(points, thresholds, strict=True))
        full_div = all(p["div_hold"] <= slack for p, slack in zip(points, thresholds, strict=True))
        rows.append((max_div_lag, full_div))
    need(all(a[0] >= b[0] and a[1] >= b[1] for a, b in zip(rows, rows[1:])),
         "stress/frontier", "NONMONOTONIC_FRONTIER")
    return rows


def first_failure(points, sale_lag, div_lag):
    failed = [p for p in points if margin(p, sale_lag, div_lag) < 0]
    return [p for p in failed if (p["date"], p["phase"]) == (failed[0]["date"], failed[0]["phase"])]


def phase_context(all_points, point, k, j):
    previous = [p for p in all_points if p["model"] == point["model"]
                and (p["date"], p["phase"] != "EXECUTION") < (point["date"], point["phase"] != "EXECUTION")]
    failed = first_failure(previous, k, j)
    if failed:
        return "DIAGNOSTIC_AFTER_DEFICIT", f"{failed[0]['date']}/{failed[0]['phase']}"
    return ("DEFICIT" if margin(point, k, j) < 0 else "FUNDED_AT_POINT"), ""


def stress(days, packages, sales, payments):
    horizon = max(0, len(days) - 1)
    result = dict(status="NO_COMPLETE_PACKAGES" if not packages else "OK", max_lag_sessions=horizon,
                  coverage="VALIDATED_PACKAGES_ONLY")
    bounds, equal, hold, witness, contributors = [], [], [], [], []
    points = profiles(days, packages, sales, payments)
    date_index = {day: i for i, day in enumerate(days)}

    def record(point, k, j):
        key = (point["model"], point["phase"], point["date"], k, j)
        if key in seen:
            return
        seen.add(key)
        model, phase, date, _, _ = key
        sale_loss, div_loss = loss(point, "sale", k), loss(point, "div", j)
        state, previous = phase_context(points, point, k, j)
        witness.append(dict(model=model, phase=phase, date=date, signal=point["signal"], sale_lag=k, div_lag=j,
                            base_available_micro=point["available_micro"], required_micro=point["required_micro"],
                            sale_loss_micro=sale_loss, div_loss_micro=div_loss,
                            stressed_available_micro=point["available_micro"] - sale_loss - div_loss,
                            margin_micro=margin(point, k, j), path_state=state, previous_failure=previous))
        for kind, lag in (("SALE", k), ("DIVIDEND", j)):
            for step, row in point["eligible"][kind]:
                if lag == HOLD or step <= lag:
                    shifted = len(days) if lag == HOLD else date_index[row["receipt_date"]] + lag
                    contributors.append(dict(model=model, phase=phase, phase_date=date, sale_lag=k, div_lag=j,
                                             first_lost_lag_sessions=step, **row,
                                             shifted_receipt_date=days[shifted] if shifted < len(days) else "OUTSIDE_PREFIX"))

    seen = set()
    for scope in (*MODELS, "ALL"):
        for stage in ("RESERVE", "EXECUTION", "BOTH"):
            group = [p for p in points if (scope == "ALL" or p["model"] == scope)
                     and (stage == "BOTH" or p["phase"] == stage)]
            if not group:
                continue
            limits = frontier(group, horizon)
            for (cap, full), matches in groupby(enumerate(limits[:-1]), key=lambda r: r[1]):
                values = [i for i, _ in matches]
                bounds.append(dict(scope=scope, stage=stage, sale_lag_from=values[0], sale_lag_to=values[-1],
                                   max_div_lag_sessions=cap, full_div_hold_funded=full))
            cap, full = limits[-1]
            bounds.append(dict(scope=scope, stage=stage, sale_lag_from=HOLD, sale_lag_to=HOLD,
                               max_div_lag_sessions=cap, full_div_hold_funded=full))
            first_equal = next((lag for lag, (cap, _) in enumerate(limits[:-1]) if lag > cap), None)
            failures = [] if first_equal is None else first_failure(group, first_equal, first_equal)
            equal.append(dict(scope=scope, stage=stage, first_equal_deficit_lag_sessions=(
                first_equal if first_equal is not None else "NONE"), first_date=failures[0]["date"] if failures else "",
                first_phase=failures[0]["phase"] if failures else "",
                first_models=" ".join(p["model"] for p in failures),
                both_full_hold_funded=full))
            for point in failures:
                record(point, first_equal, first_equal)
                if point["phase"] == "RESERVE" and stage == "BOTH":
                    follow = next(p for p in group if (p["model"], p["signal"], p["phase"]) ==
                                  (point["model"], point["signal"], "EXECUTION"))
                    record(follow, first_equal, first_equal)
            for k, j in ((HOLD, 0), (0, HOLD), (HOLD, HOLD)):
                failed = first_failure(group, k, j)
                worst = min(group, key=lambda p: margin(p, k, j))
                hold.append(dict(scope=scope, stage=stage, sale_lag=k, div_lag=j,
                                 status="DEFICIT" if failed else "FUNDED",
                                 first_date=failed[0]["date"] if failed else "",
                                 first_phase=failed[0]["phase"] if failed else "",
                                 first_models=" ".join(p["model"] for p in failed),
                                 min_margin_micro=margin(worst, k, j), min_margin_model=worst["model"],
                                 min_margin_date=worst["date"], min_margin_phase=worst["phase"],
                                 min_margin_path_state=phase_context(points, worst, k, j)[0]))
                for point in failed:
                    record(point, k, j)
    result["joint_first_equal"] = {r["stage"]: r["first_equal_deficit_lag_sessions"] for r in equal if r["scope"] == "ALL"}
    return result, dict(frontier=bounds, equal_lag=equal, full_hold=hold, witness=witness, witness_receipts=contributors)
