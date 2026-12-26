"""Перенос акций, дневные нормы и точные свидетели для искусственных книг"""

import json

from .inputs import CALENDARS, CASES, MODELS, SCOPE, TIMES, csv_bytes, expect
from .risk import ONE, limits, robust_radius, witness


CENT = 10_000


def duration(days):
    streak = longest = 0
    for t in TIMES:
        streak = streak + 1 if t in days else 0
        longest = max(longest, streak)
    return dict(days=" ".join(f"D{t}" for t in days), count=len(days), longest=longest)


def joint_radius(key, radii):
    failed = [model for model, result in radii.items() if result.status == "CENTER_VIOLATION"]
    unknown = [model for model, result in radii.items() if result.status == "UNKNOWN"]
    if failed or unknown:
        status = "CENTER_VIOLATION" if failed else "UNKNOWN"
        return dict(**key, status=status, radius=None, determining_models=" ".join(failed or unknown))
    radius = min(result.radius for result in radii.values() if result.radius is not None)
    models = [model for model, result in radii.items() if result.radius == radius]
    status = "POINT_ONLY" if not radius else "FULL_RANGE" if radius == ONE else "BOUNDED"
    return dict(**key, status=status, radius=str(radius), determining_models=" ".join(models))


def starting_book(book, model):
    cash, reserve = book["cash"], book["reserve"]
    old_rights = [right["amount"] for right in book["rights"]]
    expect(all(type(amount) is int and amount >= 0 for amount in (cash, reserve, *old_rights))
           and reserve <= cash, "UNKNOWN некорректная касса, резерв или право", (model,))
    held = {}
    values = {}
    for sid, position in sorted(book["positions"].items()):
        qty, mark = position["held"], position["mark_cents"]
        expect(type(qty) is int and qty >= 0 and type(mark) is int and mark >= 0,
               "UNKNOWN некорректная начальная оценка", (model, sid))
        held[sid] = qty
        values[sid] = qty * mark * CENT
    fixed = cash + sum(old_rights)
    initial = limits(values, fixed)
    return held, dict(scope=SCOPE, model=model, cash=cash, reserved=reserve,
                      old_rights=sum(old_rights), equity=initial.equity, nav=initial.nav)


def assemble(inventory, seed, tape, examples, targets):
    initial = {model: starting_book(seed["books"][model], model) for model in MODELS}
    out = {name: [] for name in ("positions.csv", "limits.csv", "duration.csv", "exits.csv",
                                 "radius.csv", "common_radius.csv")}
    out["initial.csv"] = [row for _, row in initial.values()]
    witnesses = {}
    for case in CASES:
        witnesses[case] = {}
        common = {t: {} for t in TIMES}
        for model in MODELS:
            book = seed["books"][model]
            sample = examples[case][model]
            held, balance = initial[model]
            debit, proceeds = sample["debit"], sample["proceeds"]
            grants = sample["grant"]
            expect(sample["scope"] == SCOPE and len(grants) == len(TIMES)
                   and all(type(amount) is int and amount >= 0 for amount in (debit, proceeds, *grants))
                   and debit <= balance["reserved"], "UNKNOWN некорректный тестовый денежный поток", (case, model))
            fixed = balance["cash"] - debit + proceeds + balance["old_rights"]
            key = dict(scope=SCOPE, case=case, model=model)
            before = held
            exits = {sid: [] for sid in sorted(held) if book["positions"][sid]["exit"]}
            days80, days10, pending_days = [], [], []
            witnesses[case][model] = {}
            for t, day in enumerate(tape[case]):
                dated = dict(**key, t=t)
                fills = sample["fills"] if t == 0 else {}
                state = inventory(book, before, day, fills)
                after, values, failed = state["after"], state["value"], state["failed_exit"]
                if t == 0:
                    expect(after == sample["after"], "перенос D0 расходится с контрольным остатком", (case, model))
                fixed += grants[t]
                center = limits(values, fixed)
                if center.slack80 < 0:
                    days80.append(t)
                if center.slack10 < 0:
                    days10.append(t)
                if failed:
                    pending_days.append(t)
                for sid in failed:
                    exits[sid].append(t)
                for sid, start in before.items():
                    target = targets[model][sid] if t == 0 else None
                    out["positions.csv"].append(dict(
                        **dated, security_id=sid, before=start, target_before_cut=target,
                        target_change_before_cut=target - start if target is not None else None,
                        requested=book["positions"][sid]["change"] if t == 0 else 0,
                        filled=fills.get(sid, 0), after=after[sid], value=values[sid],
                        required_exit="YES" if sid in exits else "NO",
                        failed_exit="YES" if sid in failed else "NO",
                    ))
                out["limits.csv"].append(dict(
                    **dated, fixed=fixed, equity=center.equity, nav=center.nav,
                    slack80=center.slack80, slack10=center.slack10,
                    determining_issues=" ".join(center.tightest), failed_exit_count=len(failed),
                ))
                radius = robust_radius(values, fixed)
                out["radius.csv"].append(dict(
                    **dated, status=radius.status, radius=radius.radius,
                    bound80=radius.bound80, bound10=radius.bound10,
                    determining_limits=" ".join(radius.binding),
                    worst80_at_one=radius.worst80_at_one, worst10_at_one=radius.worst10_at_one,
                ))
                common[t][model] = radius
                witnesses[case][model][str(t)] = {
                    "scope": SCOPE, "case": case, "model": model, "t": t,
                    "corners": witness(values, fixed, radius),
                }
                before = after
            for name, days in (("80", days80), ("10", days10), ("FAILED_EXIT", pending_days)):
                out["duration.csv"].append(dict(**key, condition=name, **duration(days)))
            for sid, days in exits.items():
                out["exits.csv"].append(dict(
                    **key, security_id=sid, held=held[sid], filled_D0=sample["fills"].get(sid, 0),
                    after_D4=before[sid], **duration(days),
                ))
        for t, radii in common.items():
            out["common_radius.csv"].append(joint_radius(dict(scope=SCOPE, case=case, t=t), radii))
    receipt = dict(
        scope=SCOPE,
        mode="NEXT_CLOSE",
        strict=dict(status="STOP", reason="FE_NONSESSION", reads=0),
        submission="STOP",
        real_coverage="UNKNOWN",
        real_cash="UNKNOWN",
        real_execution="UNKNOWN",
        valuation_calendars=list(CALENDARS),
        settlement_moves_only_between_cash_and_pending=True,
        dues_move_only_between_cash_and_rights=True,
        decision_keys=sum(len(held) for held, _ in initial.values()),
        fills_after_D0=0,
        rows={name: len(rows) for name, rows in out.items()},
    )
    return out | {"radius_witnesses.json": witnesses, "receipt.json": receipt}


def publish(destination, result):
    destination.mkdir(parents=True, exist_ok=True)
    for name, value in result.items():
        if name.endswith(".csv"):
            raw = csv_bytes(value, tuple(value[0]))
        else:
            raw = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        (destination / name).write_bytes(raw)
