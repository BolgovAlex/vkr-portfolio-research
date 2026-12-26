"""Интервалы кассы и сравнение FLOOR и REMAINDER на полной сетке R48"""

import argparse
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent


def allocator(root, name):
    spec = importlib.util.spec_from_file_location("r48_locked_allocate", root / name)
    if spec is None or spec.loader is None:
        raise ValueError("UNKNOWN не найден закрепленный модуль allocate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.allocate


def interval_rows(context, ladder, parts):
    from research.hq_reviews.r48.results.sol_1.study import ratio

    rows = []
    for segment, part in enumerate(parts, 1):
        quantities = "|".join(f"{sid}:{qty}" for sid, qty in zip(ladder.ids, part.vector, strict=True))
        rows.append(dict(
            **context, segment=segment, lower_micro=ratio(part.low), upper_micro=ratio(part.high),
            lower_included="YES" if part.low_included else "NO",
            upper_included="YES" if part.high_included else "NO",
            reserve_micro=ladder.reserve(part.vector), quantities=quantities,
        ))
    return rows


def assemble(designs, allocate):
    from research.hq_reviews.r48.results.sol_1.inputs import BASE, MASKS, PAYOUTS, SCOPE, mask_costs
    from research.hq_reviews.r48.results.sol_1.ladder import RULES, Lookup
    from research.hq_reviews.r48.results.sol_1.study import summarize_masks, summarize_transitions

    intervals, transitions, sizing, comparisons = [], [], [], []
    witnesses = {}
    for model, design in designs.items():
        costs = mask_costs(design.increments)
        witnesses[model] = {}
        for payout in PAYOUTS:
            low, high = design.domain(payout)
            lookups, transitions_by_rule = {}, {}
            for rule in RULES:
                context = dict(model=model, payout=payout, rule=rule, scope=SCOPE)
                parts = design.ladder.partition(low, high, rule)
                intervals.extend(interval_rows(context, design.ladder, parts))
                summary, evidence = summarize_transitions(context, design.ladder, parts)
                transitions.append(summary)
                transitions_by_rule[rule] = evidence
                lookups[rule] = Lookup(parts)
            summary, comparison, examples = summarize_masks(design, model, payout, costs, lookups, allocate)
            sizing.extend(summary)
            comparisons.append(comparison)
            witnesses[model][payout] = dict(transitions=transitions_by_rule, masks=examples)
    receipt = dict(
        revision=BASE, scope=SCOPE, models=list(designs), mask_count=MASKS,
        allocation_comparisons=len(sizing) * MASKS, interval_rows=len(intervals),
        policy="STRICT", submission="STOP", trading="STOP", transition="STOP", authorization="NOT_GRANTED",
        no_cut_shortfall="STOP", actual_market_execution="UNKNOWN", actual_spendable_cash="UNKNOWN",
        actual_cash_credit="UNKNOWN", actual_depth="UNKNOWN", S09_M2="STOP", annual_slots_granted=0,
        new_observations=0, new_price_reads=0, valuation_rows_read=0,
    )
    return intervals, transitions, sizing, comparisons, witnesses, receipt


def write_json(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--case", nargs=3, metavar=("MODEL", "PAYOUT", "MASK"))
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    sys.path.insert(0, str(root))
    from research.hq_reviews.r48.results.sol_1.inputs import ALLOCATE, MASKS, PAYOUTS, csv_bytes, read_designs, verified
    from research.hq_reviews.r48.results.sol_1.study import describe_mask

    designs = read_designs(verified(root))
    allocate = allocator(root, ALLOCATE)
    if args.case is not None:
        model, payout, raw_mask = args.case
        mask = int(raw_mask)
        if model not in designs or payout not in PAYOUTS or not 0 <= mask < MASKS:
            parser.error("Ожидается модель H, B или M, режим PLAN или DELAY_ALL и маска от 0 до 16383")
        data = describe_mask(designs[model], model, payout, mask, allocate)
        args.destination.mkdir(parents=True, exist_ok=False)
        write_json(args.destination / "case.json", data)
        return

    intervals, transitions, sizing, comparisons, witnesses, receipt = assemble(designs, allocate)
    args.destination.mkdir(parents=True, exist_ok=False)
    for filename, rows in (
        ("intervals.csv", intervals), ("discontinuities.csv", transitions),
        ("sizing.csv", sizing), ("remainder.csv", comparisons),
    ):
        (args.destination / filename).write_bytes(csv_bytes(rows, tuple(rows[0])))
    write_json(args.destination / "witnesses.json", witnesses)
    write_json(args.destination / "receipt.json", receipt)


if __name__ == "__main__":
    main()
