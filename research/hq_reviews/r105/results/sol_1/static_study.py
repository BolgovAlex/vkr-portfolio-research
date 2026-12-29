"""Цели M и денежные проверки на независимых учебных состояниях R105"""

from collections import Counter
from fractions import Fraction

from markowitz import EQUITY_CAP, FEE, HOLD_HIGH, HOLD_LOW, ISSUE_CAP, MICRO_PER_CENT, target, weights


NAV = 100_000_000_000
SEED = 9_000_000_000
STATES = ("CASH", "EIGHT_POSITIONS")
BUCKETS = ("BUY", "HOLD", "SELECTED_SELL", "EXIT")


def old_positions(fixture, step, marks):
    keys = (fixture.KEYS[(2 * step + offset) % len(fixture.KEYS)] for offset in range(-2, 6))
    return {key: SEED // (marks[key] * MICRO_PER_CENT) for key in keys}


def slack(nav_after_fee, stock, max_issue):
    return EQUITY_CAP * nav_after_fee - stock, ISSUE_CAP * nav_after_fee - max_issue


def branch(old_share):
    if old_share < HOLD_LOW:
        return "BELOW"
    if old_share > HOLD_HIGH:
        return "ABOVE"
    if old_share == HOLD_LOW:
        return "AT_LOW"
    if old_share == HOLD_HIGH:
        return "AT_HIGH"
    return "INSIDE"


def position_rows(signal, old, state):
    marks, selected = signal["marks"], signal["h"]
    shares = weights(NAV, old, marks, selected)
    lots = target(NAV, old, marks, selected)
    active = set(signal["active"])
    if not shares.keys() <= active:
        raise ValueError(f"STOP: шаг {signal['step']}, выбор содержит неактивную бумагу")
    for key in sorted(old.keys() | lots.keys()):
        mark = marks[key]
        unit = mark * MICRO_PER_CENT
        before = old.get(key, 0)
        after = lots.get(key, 0)
        delta = after - before
        share = shares.get(key, Fraction(0))
        initial_share = Fraction(before * unit, NAV)
        goal_value = NAV * share
        chosen = key in lots
        if not chosen:
            action = "EXIT"
        elif delta > 0:
            action = "BUY"
        elif delta < 0:
            action = "SELECTED_SELL"
        else:
            action = "HOLD"
        yield dict(
            step=signal["step"], state=state, key=key, active=int(key in active), selected=int(chosen),
            mark_cents=mark, old=before, target=after, change=delta, action=action,
            hold_branch=branch(initial_share) if chosen else "OUTSIDE_SELECTED",
            old_value_micro=before * unit, old_share=initial_share, weight_target=share,
            continuous_target_micro=goal_value, rounded_target_micro=after * unit,
            rounded_share_pre_fee=Fraction(after * unit, NAV),
            continuous_gross_micro=abs(goal_value - before * unit),
            rounded_gross_micro=abs(delta) * unit,
        )


def observe(signal, old, state):
    rows = list(position_rows(signal, old, state))
    counts = Counter(row["action"] for row in rows)
    nominal = {
        tag: sum(row["rounded_gross_micro"] for row in rows if row["action"] == tag)
        for tag in BUCKETS
    }
    continuous = sum(row["continuous_target_micro"] for row in rows)
    rounded = sum(row["rounded_target_micro"] for row in rows)
    continuous_gross = sum(row["continuous_gross_micro"] for row in rows)
    gross = sum(nominal.values())
    continuous_fees = FEE * continuous_gross
    rounded_fees = FEE * gross
    after_fee_cont, after_fee_round = NAV - continuous_fees, NAV - rounded_fees
    peak_cont = max(row["continuous_target_micro"] for row in rows)
    peak_round = max(row["rounded_target_micro"] for row in rows)
    both_cont = slack(after_fee_cont, continuous, peak_cont)
    both_round = slack(after_fee_round, rounded, peak_round)
    for row in rows:
        row["rounded_share_post_fee"] = Fraction(row["rounded_target_micro"], after_fee_round)
    cont_exit = sum(row["continuous_gross_micro"] for row in rows if not row["selected"])
    selected_rows = [row for row in rows if row["selected"]]
    continuous_branches = Counter(row["hold_branch"] for row in selected_rows)
    rounded_away = sum(
        row["action"] == "HOLD" and row["hold_branch"] in ("BELOW", "ABOVE")
        for row in selected_rows
    )
    package = dict(
        step=signal["step"], state=state, nav_micro=NAV,
        cash_before_micro=NAV - sum(row["old_value_micro"] for row in rows),
        buy_names=counts["BUY"], hold_names=counts["HOLD"], selected_sell_names=counts["SELECTED_SELL"],
        exit_names=counts["EXIT"], exit_outside_active=sum(row["action"] == "EXIT" and not row["active"] for row in rows),
        below_lower=continuous_branches["BELOW"], equal_lower=continuous_branches["AT_LOW"],
        in_hold_interval_open=continuous_branches["INSIDE"], equal_upper=continuous_branches["AT_HIGH"],
        above_upper=continuous_branches["ABOVE"], rounded_away=rounded_away,
        buy_shares=sum(row["change"] for row in rows if row["action"] == "BUY"),
        selected_sell_shares=-sum(row["change"] for row in rows if row["action"] == "SELECTED_SELL"),
        exit_shares=-sum(row["change"] for row in rows if row["action"] == "EXIT"),
        buy_micro=nominal["BUY"], selected_sell_micro=nominal["SELECTED_SELL"], exit_micro=nominal["EXIT"],
        selected_gross_micro=nominal["BUY"] + nominal["SELECTED_SELL"],
        gross_micro=gross, exit_share_of_gross=Fraction(nominal["EXIT"], gross) if gross else None,
        continuous_gross_micro=continuous_gross, continuous_fee_micro=continuous_fees,
        continuous_exit_fee_micro=FEE * cont_exit, rounded_fee_micro=rounded_fees,
        rounded_exit_fee_micro=FEE * nominal["EXIT"],
        continuous_stock_micro=continuous, rounded_stock_micro=rounded,
        continuous_nav_after_fee_micro=after_fee_cont, rounded_nav_after_fee_micro=after_fee_round,
        continuous_equity_share_post_fee=continuous / after_fee_cont,
        rounded_equity_share_post_fee=Fraction(rounded, after_fee_round),
        continuous_max_issue_share_post_fee=peak_cont / after_fee_cont,
        rounded_max_issue_share_post_fee=Fraction(peak_round, after_fee_round),
        continuous_slack80_micro=both_cont[0], continuous_slack10_min_micro=both_cont[1],
        rounded_slack80_micro=both_round[0], rounded_slack10_min_micro=both_round[1],
    )
    return rows, package


def boundary_rows(signal):
    selected, marks = signal["h"], signal["marks"]
    low_value, high_value = NAV * HOLD_LOW, NAV * HOLD_HIGH
    for key in sorted(selected):
        unit = marks[key] * MICRO_PER_CENT
        low_lot, high_lot = int(low_value // unit), int(high_value // unit)
        probes = (low_lot - 1, low_lot, high_lot, high_lot + 1)
        actual = [target(NAV, {key: prev}, marks, selected)[key] - prev for prev in probes]
        if actual != [1, 0, 0, -1]:
            raise ValueError(f"STOP: соседство целой границы, шаг {signal['step']}, {key}")
        yield dict(
            step=signal["step"], key=key, mark_cents=marks[key],
            min_hold_lot=low_lot, max_hold_lot=high_lot, width_lots=high_lot - low_lot,
            previous_below_lower=probes[0], order_below_lower=actual[0], order_at_lower=actual[1],
            order_at_upper=actual[2], previous_above_upper=probes[3], order_above_upper=actual[3],
            low_continuous_equal=int(low_lot * unit == low_value),
            high_continuous_equal=int(high_lot * unit == high_value),
            low_hold_below_continuous=int(low_lot * unit < low_value),
        )


def analyze(fixture):
    lots, packages, bounds = [], [], []
    for step in range(fixture.SIZE):
        signal = fixture.signal(step)
        for state, old in zip(STATES, ({}, old_positions(fixture, step, signal["marks"]))):
            rows, package = observe(signal, old, state)
            lots.extend(rows)
            packages.append(package)
        bounds.extend(boundary_rows(signal))
    return lots, packages, bounds


def summarize(packages, bounds):
    fields = (
        "buy_names", "hold_names", "selected_sell_names", "exit_names", "exit_outside_active",
        "below_lower", "equal_lower", "in_hold_interval_open", "equal_upper", "above_upper", "rounded_away",
        "buy_shares", "selected_sell_shares", "exit_shares",
        "buy_micro", "selected_gross_micro", "exit_micro", "gross_micro",
        "continuous_gross_micro", "continuous_fee_micro", "continuous_exit_fee_micro",
        "rounded_fee_micro", "rounded_exit_fee_micro",
    )
    slacks = (
        "continuous_slack80_micro", "continuous_slack10_min_micro",
        "rounded_slack80_micro", "rounded_slack10_min_micro",
    )
    states = {}
    for state in STATES:
        rows = [r for r in packages if r["state"] == state]
        totals = {field: sum(row[field] for row in rows) for field in fields}
        totals["steps"] = len(rows)
        totals["exit_share_weighted"] = Fraction(totals["exit_micro"], totals["gross_micro"])
        worst = max(rows, key=lambda row: row["exit_share_of_gross"])
        totals["max_exit_share_step"] = dict(step=worst["step"], share=worst["exit_share_of_gross"])
        totals["min_slack"] = {}
        for field in slacks:
            low = min(rows, key=lambda row: row[field])
            totals["min_slack"][field] = dict(step=low["step"], micro=low[field])
        states[state] = totals
    return dict(
        states=states,
        boundary_probes=dict(
            keys=len(bounds), individual_calls=4 * len(bounds),
            low_outside_buy=sum(row["order_below_lower"] == 1 for row in bounds),
            high_outside_sell=sum(row["order_above_upper"] == -1 for row in bounds),
            lower_continuous_equal=sum(row["low_continuous_equal"] for row in bounds),
            upper_continuous_equal=sum(row["high_continuous_equal"] for row in bounds),
            lower_continuous_buy_rounded_away=sum(row["low_hold_below_continuous"] for row in bounds),
            min_lots_between=min(row["width_lots"] for row in bounds),
            max_lots_between=max(row["width_lots"] for row in bounds),
        ),
        first_cash=next(row for row in packages if row["state"] == "CASH"),
        first_two_exits=next(row for row in packages if row["exit_names"] == 2),
        nine_at_9_percent=dict(
            positions=9, fee_micro=0, purchase_and_sale_micro=0,
            slack10_micro=Fraction(NAV, 100), slack80_micro=Fraction(-NAV, 100),
        ),
    )
