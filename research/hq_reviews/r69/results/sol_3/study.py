"""Статическая граница резерва при задержке расчетных выплат"""

from bisect import bisect_left
from collections import defaultdict
from decimal import Decimal
from typing import NamedTuple


MODELS = ("H", "B", "M")
PLAN = "PLAN_CLOSE_3"


class Claim(NamedTuple):
    model: str
    origin: str
    security_id: str
    planned: str
    amount: int
    quantity: int
    paid: str | None
    source: str


def require(test, key):
    if not test:
        raise ValueError(f"Ошибка сверки исходной таблицы: {key}")


def read_claims(rows, days, cases):
    originals, receipts = {}, {}
    for row in rows:
        model, origin, sid = (row[k] for k in ("model", "origin", "security_id"))
        key = (model, origin, sid)
        now, kind, planned = (row[k] for k in ("date", "kind", "planned"))
        amount = int(row["amount_micro"])
        require(model in MODELS and amount >= 0 and planned >= origin and origin in days, key)
        if kind == "earned":
            require(now == origin and key not in originals, key)
            originals[key] = row
        else:
            require(kind == "paid" and key not in receipts, key)
            receipts[key] = row
    require(receipts.keys() <= originals.keys(), "paid/earned")

    result = []
    for key, row in sorted(originals.items()):
        model, origin, sid = key
        planned = row["planned"]
        amount, quantity = int(row["amount_micro"]), int(row["prior"])
        require(quantity >= 0 and (quantity > 0 or amount == 0), key)
        paid = receipts.get(key)
        index = bisect_left(days, planned)
        expected = days[index] if index < len(days) else None
        paid_date = paid["date"] if paid else None
        require(paid_date == expected, key)
        if paid:
            require((paid["planned"], int(paid["amount_micro"])) == (planned, amount), key)
        case = cases.get(origin)
        source = "OTHER"
        if case is not None and case["security_id"] == sid:
            change = case["changes"]["event"]
            source = case["scenario"]
            per_share = Decimal(change["cash_per_share_usd"]) * 1_000_000
            require(source == PLAN and planned == change["scheduled_date"] and quantity * per_share == amount, key)
        result.append(Claim(*key, planned, amount, quantity, paid_date, source))
    return result


def verify_accounts(rows, days, claims):
    accounts = {(row["model"], row["date"]): row for row in rows}
    require(len(accounts) == len(rows) and accounts.keys() == {(m, d) for m in MODELS for d in days}, "accounts")
    earned, paid = defaultdict(int), defaultdict(int)
    for claim in claims:
        earned[claim.model, claim.origin] += claim.amount
        if claim.paid is not None:
            paid[claim.model, claim.paid] += claim.amount
    for model in MODELS:
        remaining = 0
        for date in days:
            key = model, date
            row = accounts[key]
            remaining += earned[key] - paid[key]
            require(remaining == int(row["rights_micro"]) and remaining >= 0, key)
            require(sum(int(row[n]) for n in ("cash_micro", "stock_micro", "pending_micro", "rights_micro"))
                    == int(row["nav_micro"]), key)
            if date != days[0]:
                require((earned[key], paid[key]) == (int(row["earned_micro"]), int(row["paid_micro"])), key)
    return accounts


def receipt_age(signal, claims, index):
    """Первый дополнительный лаг, при котором выплата исчезает из кассы сигнала"""
    return [(index[signal] - index[c.paid] + 1, c) for c in claims
            if c.amount > 0 and c.paid is not None and index[c.paid] <= index[signal]]


def delay_amounts(receipts, horizon):
    """Накопленная недостача от условных и остальных выплат на каждом лаге"""
    steps = [[0, 0] for _ in range(horizon + 1)]
    for age, claim in receipts:
        if age <= horizon:
            group = 0 if claim.source == PLAN else 1
            steps[age][group] += claim.amount
    plan, other = 0, 0
    for add_plan, add_other in steps:
        plan += add_plan
        other += add_other
        yield plan, other


def first_short(margins):
    return next((lag for lag, value in enumerate(margins) if value < 0), None)


def package_paths(batch, account, claims, index, horizon):
    model, signal, execution = (batch[k] for k in ("model", "signal", "execution"))
    key = dict(model=model, signal=signal, execution=execution)
    reserve = int(batch["reserve_micro"])
    require(reserve >= 0, key)
    cash, rights, nav = (int(account[f"{k}_micro"]) for k in ("cash", "rights", "nav"))
    assets = int(account["stock_micro"]) + int(account["pending_micro"])
    base = cash - reserve
    receipts = receipt_age(signal, claims, index)
    rows = []
    for lag, (plan, other) in enumerate(delay_amounts(receipts, horizon)):
        delayed = plan + other
        margin = base - delayed
        cash_now, rights_now = cash - delayed, rights + delayed
        require(cash_now + rights_now + assets == nav, (key, lag))
        rows.append(dict(**key, lag_sessions=lag, signal_cash_micro=cash, reserve_micro=reserve,
                         withheld_plan_close_3_micro=plan, withheld_other_micro=other, cash_after_delay_micro=cash_now,
                         rights_after_delay_micro=rights_now, nav_micro=nav, margin_micro=margin,
                         reserve_status="OK" if margin >= 0 else "STOP"))
    margins = [row["margin_micro"] for row in rows]
    require(margins[0] == base and all(a >= b for a, b in zip(margins, margins[1:])), key)
    first = first_short(margins)
    last = horizon if first is None else first - 1 if first > 0 else None
    threshold = dict(**key, base_margin_micro=base, full_delay_margin_micro=margins[-1],
                     last_ok_lag=last, last_ok_margin_micro=margins[last] if last is not None else None,
                     first_short_lag=first, first_short_margin_micro=margins[first] if first is not None else None,
                     first_short_plan_only_lag=first_short(base - r["withheld_plan_close_3_micro"] for r in rows),
                     first_short_other_only_lag=first_short(base - r["withheld_other_micro"] for r in rows))
    switches = []
    if first is not None:
        for age, c in sorted(receipts, key=lambda x: (x[0], x[1].paid, x[1].security_id, x[1].origin)):
            if age <= first:
                switches.append(dict(**key, first_short_lag=first, security_id=c.security_id, origin=c.origin,
                                     planned=c.planned, paid_without_delay=c.paid, source=c.source,
                                     amount_micro=c.amount, first_withheld_lag=age, enters_at_crossing=age == first,
                                     margin_if_only_this_payment_restored_micro=margins[first] + c.amount))
        require(sum(r["amount_micro"] for r in switches) == base - margins[first], key)
        if first > 0:
            delta = margins[first - 1] - margins[first]
            require(delta == sum(r["amount_micro"] for r in switches if r["enters_at_crossing"]), key)
    return rows, threshold, switches


def scenario_events(cases, claims, lots):
    keys = {(day, case["security_id"]) for day, case in cases.items()}
    quantities = {}
    for row in lots:
        if (row["date"], row["security_id"]) in keys:
            key = row["model"], row["date"], row["security_id"]
            require(key not in quantities and row["model"] in MODELS, key)
            quantities[key] = int(row["prior"])
    conditional = {(c.model, c.origin, c.security_id): c for c in claims if c.source == PLAN}
    rows = []
    for day, sid in sorted(keys):
        case = cases[day]
        for model in MODELS:
            key = model, day, sid
            claim = conditional.get(key)
            # В lots сохраняется строка только при положительном количестве до или после сессии
            quantity = quantities.get(key, 0)
            require((claim is None and quantity == 0) or (claim is not None and claim.quantity == quantity > 0), key)
            amount = claim.amount if claim else 0
            paid = claim.paid if claim else None
            rows.append(dict(model=model, origin=day, security_id=sid, quantity_at_origin=quantity,
                             model_status="CONDITIONAL" if claim else "NO_POSITION",
                             planned=case["changes"]["event"]["scheduled_date"], baseline_paid_date=paid,
                             accrual_micro=amount, baseline_paid_micro=amount if paid else 0,
                             baseline_open_micro=0 if paid else amount, source_status="STOP",
                             actual_payment="UNKNOWN", actual_spendability="UNKNOWN"))
    return rows


def analyze(accounts, batches, dividend_rows, lots, slices):
    session_days = sorted(slices["sessions"])
    days = [min(slices["signals"]), *session_days]
    index = {day: k for k, day in enumerate(days)}
    horizon = len(session_days)
    require(horizon == 252 and (days[0], days[-1]) == ("2019-12-31", "2020-12-30"), "calendar")
    official = {}
    for day in session_days:
        official.setdefault(slices["sessions"][day]["signal"], day)
    require(official.keys() == slices["signals"].keys() and len(official) == 12, "signals")

    claims = read_claims(dividend_rows, session_days, slices["cases"])
    by_model = {model: [c for c in claims if c.model == model] for model in MODELS}
    snapshots = verify_accounts(accounts, days, claims)
    keys = {(r["model"], r["signal"]) for r in batches}
    require(len(keys) == len(batches) and keys == {(m, d) for m in MODELS for d in official}, "batches")

    paths, thresholds, switches = [], [], []
    for batch in sorted(batches, key=lambda r: (r["signal"], r["model"])):
        model, signal = batch["model"], batch["signal"]
        require(batch["execution"] == official[signal], (model, signal))
        curve, threshold, events = package_paths(batch, snapshots[model, signal], by_model[model], index, horizon)
        paths.extend(curve)
        thresholds.append(threshold)
        switches.extend(events)

    book_limits = []
    for model in MODELS:
        account = snapshots[model, days[-1]]
        items = [r for r in thresholds if r["model"] == model]
        fails = [r["first_short_lag"] for r in items if r["first_short_lag"] is not None]
        first = min(fails, default=None)
        worst = min(r["full_delay_margin_micro"] for r in items)
        paid_total = sum(c.amount for c in by_model[model] if c.paid is not None)
        book_limits.append(dict(
            model=model, last_ok_lag=horizon if first is None else first - 1, first_short_lag=first,
            first_short_signals=[r["signal"] for r in items if r["first_short_lag"] == first and first is not None],
            affected_packages=len(fails), min_full_delay_margin_micro=worst,
            full_delay_worst_signals=[r["signal"] for r in items if r["full_delay_margin_micro"] == worst],
            terminal_baseline_cash_micro=int(account["cash_micro"]),
            terminal_baseline_rights_micro=int(account["rights_micro"]),
            terminal_withheld_plan_close_3_micro=sum(c.amount for c in by_model[model] if c.paid and c.source == PLAN),
            terminal_withheld_other_micro=sum(c.amount for c in by_model[model] if c.paid and c.source != PLAN),
            terminal_full_delay_cash_micro=int(account["cash_micro"]) - paid_total,
            terminal_full_delay_rights_micro=int(account["rights_micro"]) + paid_total,
            terminal_nav_micro=int(account["nav_micro"])))
    event_rows = scenario_events(slices["cases"], claims, lots)
    shared = min(r["last_ok_lag"] for r in book_limits)
    report = dict(start=days[0], end=days[-1], sessions=horizon, packages=len(batches),
                  account_rows=len(accounts), accrual_rows=len(claims), paid_rows=sum(c.paid is not None for c in claims),
                  positive_paid_rows=sum(c.paid is not None and c.amount > 0 for c in claims),
                  affected_packages=sum(r["affected_packages"] for r in book_limits), joint_last_ok_lag=shared,
                  joint_first_short_lag=shared + 1 if shared < horizon else None, books=book_limits)
    return paths, thresholds, switches, event_rows, report
