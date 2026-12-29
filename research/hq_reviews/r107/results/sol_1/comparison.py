"""Сверка зафиксированных решений с префиксом R106 на тех же пакетах."""

from fractions import Fraction

from allocate import BUY_UNIT
from study import ALLOCATION_FIELDS, MODELS, MODES, csv_rows, int_field, margins, reserve, sent_buys


def read_prefixes(path):
    baseline = {}
    for row in csv_rows(path, ALLOCATION_FIELDS):
        key = (row["model"], int_field(row, "step"), row["mode"])
        status = row["status"]
        if key in baseline or status not in ("FULL", "CUT", "STOP"):
            raise ValueError(f"STOP: повтор или статус префикса {key}")
        if status == "STOP":
            if row["keep"] != "" or row["released"] != "":
                raise ValueError(f"STOP: в префиксе {key} заполнены поля остановки")
            baseline[key] = dict(status=status, keep=None, released=None)
        else:
            keep = int_field(row, "keep")
            released = int_field(row, "released")
            if keep < 0 or released < 0:
                raise ValueError(f"STOP: отрицательные keep или released префикса {key}")
            baseline[key] = dict(status=status, keep=keep, released=released)
    return baseline


def rebuild_prefix(asked, length):
    kept = {}
    for key, quantity in asked.items():
        amount = min(quantity, length)
        if amount:
            kept[key] = amount
            length -= amount
        if length == 0:
            break
    if length != 0:
        raise ValueError("STOP: префикс длиннее исходной очереди")
    return kept


def compare_case(key, problem, decision, prefix):
    model, step, mode = key
    old_stop = prefix["status"] == "STOP"
    if decision["status"] != prefix["status"]:
        raise ValueError(f"STOP: различаются статусы R106 и R107 для {key}")
    asked = sent_buys(problem)
    source_reserve = reserve(problem, asked)
    if old_stop:
        reference_buys = {}
        plus_shares = plus_rows = plus_reserve = None
    else:
        reference_buys = rebuild_prefix(asked, prefix["keep"])
        if source_reserve - reserve(problem, reference_buys) != prefix["released"]:
            raise ValueError(f"STOP: не сходится резерв префикса {key}")
        slacks = margins(problem, mode, reference_buys)
        if min(slacks[:2]) < 0:
            raise ValueError(f"STOP: опубликованный префикс {key} недопустим")
        if prefix["status"] == "CUT":
            first_cut = next((name for name, sent in asked.items() if reference_buys.get(name, 0) < sent), None)
            if first_cut is None:
                raise ValueError(f"STOP: статус CUT для полного префикса {key}")
            with_next = reference_buys | {first_cut: reference_buys.get(first_cut, 0) + 1}
            if min(margins(problem, mode, with_next)[:2]) >= 0:
                raise ValueError(f"STOP: опубликованный префикс {key} не максимален")
        elif prefix["keep"] != sum(asked.values()):
            raise ValueError(f"STOP: статус FULL для неполного префикса {key}")

        new_buys = decision["buys"]
        if any(new_buys.get(name) != retained for name, retained in reference_buys.items()):
            raise ValueError(f"STOP: изменились покупки внутри префикса {key}")
        added = {name: amount for name, amount in new_buys.items() if name not in reference_buys}
        plus_rows = len(added)
        plus_shares = sum(added.values())
        plus_reserve = reserve(problem, added)
        if (plus_shares, plus_reserve) != (
            decision["keep"] - prefix["keep"], prefix["released"] - decision["released"],
        ):
            raise ValueError(f"STOP: не сходятся добавленные покупки {key}")
    return dict(
        model=model, step=step, mode=mode, status=decision["status"],
        prefix_keep=prefix["keep"], allocation_keep=decision["keep"],
        prefix_released=prefix["released"], allocation_released=decision["released"],
        added_rows=plus_rows, added_shares=plus_shares, added_reserve_micro=plus_reserve,
        source_reserve_micro=source_reserve,
    )


def compare_all(packets, allocations, baseline):
    if allocations.keys() != baseline.keys():
        raise ValueError("STOP: ключи таблиц R106 и R107 различаются")
    return [
        compare_case(key, packets[key[:2]], decision, baseline[key])
        for key, decision in allocations.items()
    ]


def group_result(rows):
    comparable = [r for r in rows if r["status"] != "STOP"]
    result = {
        key: sum(r[key] for r in comparable)
        for key in ("added_rows", "added_shares", "added_reserve_micro",
                    "prefix_released", "allocation_released")
    }
    reference_reserve = result["prefix_released"]
    return dict(
        cases=len(rows), comparable=len(comparable), stop=len(rows) - len(comparable),
        full=sum(r["status"] == "FULL" for r in rows), cut=sum(r["status"] == "CUT" for r in rows),
        gains=sum(r["added_shares"] > 0 for r in comparable),
        recovered_share_of_released=Fraction(result["added_reserve_micro"], reference_reserve)
        if reference_reserve else None,
        **result,
    )


def summarize(rows):
    return dict(
        overall=group_result(rows),
        by_model={m: {
            mode: group_result([r for r in rows if r["model"] == m and r["mode"] == mode])
            for mode in MODES
        } for m in MODELS},
        by_mode={mode: group_result([r for r in rows if r["mode"] == mode]) for mode in MODES},
    )


def frontier(problem, mode, buys):
    s80, s10, issue = margins(problem, mode, buys)
    violated = [label for label, amount in (("80", s80), ("10", s10)) if amount < 0]
    return dict(s80=s80, s10=s10, issue=issue, violated="/".join(violated))


def explanation(label, case, problem, flags, decision):
    asked = sent_buys(problem)
    mode = case["mode"]
    prefix = rebuild_prefix(asked, case["prefix_keep"])
    first_cut = next(key for key, quantity in asked.items() if prefix.get(key, 0) < quantity)
    with_next = prefix | {first_cut: prefix.get(first_cut, 0) + 1}
    allocation = decision["buys"]
    rows = []
    for key, row in sorted(problem["rows"].items()):
        if not row["sent"]:
            continue
        i = prefix.get(key, 0)
        j = allocation.get(key, 0)
        rows.append(dict(
            example=label, model=case["model"], step=case["step"], mode=mode, key=key,
            active=flags[key], **row, prefix_buy=i if row["sent"] > 0 else None,
            allocation_buy=j if row["sent"] > 0 else None, added_buy=j-i if row["sent"] > 0 else None,
            added_reserve_micro=(j-i) * BUY_UNIT * row["limit"] if row["sent"] > 0 else None,
        ))
    info = dict(
        case=case, first_rejected_key=first_cut,
        first_rejected_old_buy=prefix.get(first_cut, 0), first_rejected_new_buy=allocation.get(first_cut, 0),
        added_by_issue={r["key"]: r["added_buy"] for r in rows if r["added_buy"]},
        at_prefix=frontier(problem, mode, prefix),
        prefix_plus_one=frontier(problem, mode, with_next),
        at_allocation=frontier(problem, mode, allocation),
    )
    return rows, info


def examples(rows, packets, active, allocations):
    gains = [r for r in rows if (r["added_shares"] or 0) > 0]
    first_table = gains[0]
    first_time = min(gains, key=lambda r: (r["step"], MODELS.index(r["model"]), MODES.index(r["mode"])))
    example_rows, receipt = [], {}
    for label, row in (("FIRST_TABLE", first_table), ("FIRST_STEP", first_time)):
        current = (row["model"], row["step"])
        example, info = explanation(
            label, row, packets[current], active[current], allocations[(*current, row["mode"])]
        )
        example_rows.extend(example)
        receipt[label] = info
    return example_rows, receipt
