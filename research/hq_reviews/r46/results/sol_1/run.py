"""Интервалы концентрации при сокращении покупок до прохода по стакану"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
FRONTIER_FIELDS = (
    "case", "model", "status", "interval_count", "slack80_at_1_usd", "slack10_at_1_usd",
    "admissible_at_1", "has_admissible", "incomplete_exits", "example", "scope",
)
INTERVAL_FIELDS = (
    "case", "model", "interval", "lower_num", "lower_den", "lower_included",
    "upper_num", "upper_den", "upper_included", "scope",
)
EDGE_FIELDS = (
    "case", "model", "interval", "edge", "inside_num", "inside_den", "outside_num", "outside_den",
    "inside_slack80_usd", "inside_slack10_usd", "inside_reserve_usd",
    "outside_slack80_usd", "outside_slack10_usd", "outside_reserve_usd", "outside_blocking",
    "demand_outside_to_inside", "fills_outside_to_inside", "scope",
)
EXIT_FIELDS = ("case", "model", "security_id", "held", "filled_signed", "after", "scope")


def usd(value: Fraction) -> str:
    absolute, tail = divmod(abs(value.numerator), value.denominator)
    remaining = value.denominator
    for prime in (2, 5):
        while remaining % prime == 0:
            remaining //= prime
    if remaining != 1:
        raise ValueError("Сумма USD требует конечной десятичной записи")
    digits = []
    while tail:
        digit, tail = divmod(tail * 10, value.denominator)
        digits.append(str(digit))
    sign = "-" if value < 0 else ""
    return sign + str(absolute) + ("." + "".join(digits) if digits else "")


def fraction_json(value):
    return dict(numerator=value.numerator, denominator=value.denominator)


def moves(before, after):
    return "|".join(f"{sid}:{before[sid]}>{qty}" for sid, qty in sorted(after.items()) if before[sid] != qty)


def edge_row(context, interval, edge, inside, outside):
    if not inside.admissible or (outside is not None and outside.admissible):
        raise ArithmeticError("Граница не разделяет соседние состояния")
    return dict(
        **context, interval=interval, edge=edge,
        inside_num=inside.alpha.numerator, inside_den=inside.alpha.denominator,
        outside_num=outside.alpha.numerator if outside else None,
        outside_den=outside.alpha.denominator if outside else None,
        inside_slack80_usd=usd(inside.slack80), inside_slack10_usd=usd(inside.slack10),
        inside_reserve_usd=usd(inside.reserve),
        outside_slack80_usd=usd(outside.slack80) if outside else "",
        outside_slack10_usd=usd(outside.slack10) if outside else "",
        outside_reserve_usd=usd(outside.reserve) if outside else "",
        outside_blocking="|".join(outside.blocking) if outside else "DOMAIN",
        demand_outside_to_inside=moves(outside.buy_demand, inside.buy_demand) if outside else "",
        fills_outside_to_inside=moves(outside.filled_signed, inside.filled_signed) if outside else "",
    )


def describe_ranges(context, states, ranges):
    intervals, edges = [], []
    for interval, (first, last) in enumerate(ranges, start=1):
        left, right = states[first], states[last]
        previous = states[first - 1] if first else None
        following = states[last + 1] if last + 1 < len(states) else None
        upper = following.alpha if following else right.alpha
        intervals.append(dict(
            **context, interval=interval, lower_num=left.alpha.numerator, lower_den=left.alpha.denominator,
            lower_included="YES", upper_num=upper.numerator, upper_den=upper.denominator,
            upper_included="NO" if following else "YES",
        ))
        edges.append(edge_row(context, interval, "LOWER", left, previous))
        edges.append(edge_row(context, interval, "UPPER", right, following))
    return intervals, edges


def snapshot(state):
    return dict(
        alpha=fraction_json(state.alpha), requested_buy_shares=state.requested_buys,
        filled_buy_shares=state.filled_buys,
        filled_sell_shares=-sum(qty for qty in state.filled_signed.values() if qty < 0),
        reserve_usd=usd(state.reserve), cash_after_buy_usd=usd(state.cash), sales_due_usd=usd(state.sales_due),
        nav_usd=usd(state.nav), equity_usd=usd(state.equity),
        slack80_usd=usd(state.slack80), slack10_usd=usd(state.slack10),
        tightest=list(state.tightest), admissible=state.admissible, blocking=list(state.blocking),
    )


def build_example(context, book, states, ranges):
    full = states[-1]
    best_joint = max(states, key=lambda row: min(book.cash - row.reserve, row.nav, row.slack80, row.slack10))
    chosen = states[ranges[-1][1]] if ranges else best_joint
    base, selected = snapshot(full), snapshot(chosen)
    sale_ids = [sid for sid, order in book.orders.items() if order.change < 0]
    if any(chosen.filled_signed[sid] != full.filled_signed[sid] for sid in sale_ids):
        raise ArithmeticError("При сокращении покупок изменились продажи")
    rows = []
    for sid, order in book.orders.items():
        if order.change:
            filled = chosen.filled_signed[sid]
            rows.append(dict(
                security_id=sid, held=order.held, original_change=order.change,
                selected_demand_signed=chosen.buy_demand.get(sid, order.change),
                original_filled_signed=full.filled_signed[sid],
                selected_filled_signed=filled, after=order.held + filled,
            ))
    return dict(
        **context, states_checked=len(states),
        selection="LAST_ADMISSIBLE" if ranges else "BEST_BLOCKED",
        initial_cash_usd=usd(book.cash), rights_usd=usd(book.rights),
        at_1=base, selected=selected, orders=rows,
        removed_buy_shares=full.requested_buys - chosen.requested_buys,
        filled_buy_shares_delta=chosen.filled_buys - full.filled_buys,
        reserve_released_usd=usd(full.reserve - chosen.reserve),
        slack80_delta_usd=usd(chosen.slack80 - full.slack80),
        slack10_delta_usd=usd(chosen.slack10 - full.slack10),
        best_joint_slack_usd=usd(min(book.cash - best_joint.reserve, best_joint.nav,
                                     best_joint.slack80, best_joint.slack10)),
    )


def assemble(raw):
    from research.hq_reviews.r46.results.sol_1.frontier import sweep
    from research.hq_reviews.r46.results.sol_1.inputs import CASES, SCOPE, read_books, read_slices

    books, issues = read_books(raw)
    slices = read_slices(raw, books, issues)
    frontiers, intervals, edges, exits = [], [], [], []
    examples = {}
    checked = 0
    for case in CASES:
        examples[case] = {}
        for model, book in books.items():
            states, ranges = sweep(book, slices[case, model])
            checked += len(states)
            full = states[-1]
            context = dict(case=case, model=model, scope=SCOPE)
            failures = []
            for sid, order in book.orders.items():
                after = order.held + full.filled_signed[sid]
                if order.required_exit and after:
                    failures.append(dict(**context, security_id=sid, held=order.held,
                                         filled_signed=full.filled_signed[sid], after=after))
            exits.extend(failures)
            frontiers.append(dict(
                **context, status="PASS" if ranges else "STOP", interval_count=len(ranges),
                slack80_at_1_usd=usd(full.slack80), slack10_at_1_usd=usd(full.slack10),
                admissible_at_1="YES" if full.admissible else "NO",
                has_admissible="YES" if ranges else "NO", incomplete_exits=len(failures),
                example=f"examples.json#/{case}/{model}",
            ))
            connected, neighbors = describe_ranges(context, states, ranges)
            intervals.extend(connected)
            edges.extend(neighbors)
            examples[case][model] = build_example(context, book, states, ranges)

    receipt = dict(
        scope=SCOPE, policy="STRICT", submission="STOP", trading="STOP", transition="STOP",
        authorization="NOT_GRANTED", new_observations=0, FE_queue="STOP", FE_payment="UNKNOWN",
        actual_market_execution="UNKNOWN", actual_spendable_cash="UNKNOWN", actual_cash_credit="UNKNOWN",
        actual_depth="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
        case_models=len(frontiers), states_checked=checked, interval_count=len(intervals),
        empty=sum(row["has_admissible"] == "NO" for row in frontiers),
        recovered_by_reduction=sum(row["has_admissible"] == "YES" and row["admissible_at_1"] == "NO"
                                   for row in frontiers),
        incomplete_exit_rows=len(exits),
    )
    return frontiers, intervals, edges, exits, examples, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    sys.path.insert(0, str(root))
    from research.hq_reviews.r46.results.sol_1.inputs import BASE, SIGNAL, csv_bytes, verified

    frontiers, intervals, edges, exits, examples, receipt = assemble(verified(root))
    args.destination.mkdir(parents=True, exist_ok=False)
    for filename, records, fields in (
        ("frontiers.csv", frontiers, FRONTIER_FIELDS), ("intervals.csv", intervals, INTERVAL_FIELDS),
        ("boundary_checks.csv", edges, EDGE_FIELDS), ("failed_exits.csv", exits, EXIT_FIELDS),
    ):
        (args.destination / filename).write_bytes(csv_bytes(records, fields))
    for filename, data in (
        ("examples.json", examples), ("receipt.json", dict(receipt, revision=BASE, signal=SIGNAL)),
    ):
        (args.destination / filename).write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
