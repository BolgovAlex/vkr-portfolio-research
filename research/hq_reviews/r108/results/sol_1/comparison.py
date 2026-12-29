"""Сверка краев R107 и сравнение двух правил на тех же пакетах."""

from collections import Counter

from allocate import MICRO_PER_CENT, _unconfirmed, allocate, baseline
from study import BUDGETS, MODELS, apply_buys, csv_rows, int_field, margins, reserve, sent_buys


R107_ALLOC_FIELDS = ("model", "step", "mode", "status", "keep", "released")
R107_BUY_FIELDS = ("model", "step", "mode", "key", "sent", "keep", "reserve_micro")
STATUSES = ("STOP", "CUT", "FULL")


def read_reference(allocation_path, buys_path):
    reference = {}
    for row in csv_rows(allocation_path, R107_ALLOC_FIELDS):
        key = (row["model"], int_field(row, "step"), row["mode"])
        status = row["status"]
        if key in reference or status not in STATUSES:
            raise ValueError(f"STOP: повтор или статус R107 {key}")
        if status == "STOP":
            if row["keep"] != "" or row["released"] != "":
                raise ValueError(f"STOP: поля остановки R107 заполнены для {key}")
            expected = dict(keep=None, released=None, buys=None)
        else:
            expected = dict(keep=int_field(row, "keep"), released=int_field(row, "released"), buys={})
        reference[key] = dict(status=status, **expected)
    for row in csv_rows(buys_path, R107_BUY_FIELDS):
        key = (row["model"], int_field(row, "step"), row["mode"])
        amount = int_field(row, "keep")
        known = reference.get(key)
        if known is None or known["buys"] is None or row["key"] in known["buys"] or amount <= 0:
            raise ValueError(f"STOP: неверная строка покупки R107 {key}, {row['key']}")
        known["buys"][row["key"]] = amount
    for key, result in reference.items():
        if result["buys"] is not None and sum(result["buys"].values()) != result["keep"]:
            raise ValueError(f"STOP: не сходится число покупок R107 {key}")
    return reference


def verify_edges(reference, joint, fixed):
    retired = {"I": "0", "II": "ALL"}
    expected = {(model, step, mode) for model, step, budget in joint
                for mode, edge in retired.items() if budget == edge}
    if expected != reference.keys():
        raise ValueError("STOP: не совпали оси с контрольными таблицами R107")
    for (model, step, mode), ref in reference.items():
        key = (model, step, retired[mode])
        for answer in (joint[key], fixed[key]):
            if any(answer[field] != ref[field] for field in ("status", "keep", "released", "buys")):
                raise ValueError(f"STOP: не совпал край R107 {key}")
    return 2 * len(reference)


def compare_all(packets, joint, fixed):
    out = []
    for (model, step, budget), answer in joint.items():
        key = (model, step, budget)
        other = fixed[key]
        a, b = STATUSES.index(answer["status"]), STATUSES.index(other["status"])
        if a < b:
            raise ValueError(f"STOP: статус совместного правила хуже базового {key}")
        both = a > 0 and b > 0
        problem = packets[(model, step)]
        source = reserve(problem, sent_buys(problem))
        retained_a = source - answer["released"] if a else None
        retained_b = source - other["released"] if b else None
        first = None
        if both:
            first = next((name for name in sent_buys(problem)
                          if answer["buys"].get(name, 0) != other["buys"].get(name, 0)), None)
            if first and answer["buys"].get(first, 0) < other["buys"].get(first, 0):
                raise ValueError(f"STOP: лексикографическое ухудшение {key}")
        out.append(dict(
            model=model, step=step, budget=budget, baseline_status=other["status"], allocation_status=answer["status"],
            comparable=int(both), rescued=int(a > 0 and b == 0),
            baseline_keep=other["keep"], allocation_keep=answer["keep"],
            baseline_reserved=retained_b, allocation_reserved=retained_a,
            delta_keep=answer["keep"] - other["keep"] if both else None,
            delta_reserved=retained_a - retained_b if both else None,
            differing_vector=int(first is not None) if both else None, first_changed_key=first,
            baseline_required_count=len(other["required"]) if b else None,
            allocation_required_count=len(answer["required"]) if a else None,
            differing_required=int(answer["required"] != other["required"]) if both else None,
        ))
    return out


def cohort(rows):
    comparable = [r for r in rows if r["comparable"]]
    new = [r for r in rows if r["rescued"]]
    transitions = Counter((r["baseline_status"], r["allocation_status"]) for r in rows)
    sums = {}
    counts = {}
    for field in ("delta_keep", "delta_reserved"):
        values = [r[field] for r in comparable]
        sums[field] = sum(values)
        counts[f"{field}_up"] = sum(v > 0 for v in values)
        counts[f"{field}_down"] = sum(v < 0 for v in values)
        counts[f"{field}_equal"] = sum(v == 0 for v in values)
    return dict(
        cases=len(rows), comparable=len(comparable), rescued=len(new),
        conditional_rescue_keep=sum(r["allocation_keep"] for r in new),
        conditional_rescue_reserved=sum(r["allocation_reserved"] for r in new),
        different_vectors=sum(r["differing_vector"] for r in comparable),
        different_required=sum(r["differing_required"] for r in comparable),
        fewer_required=sum(r["allocation_required_count"] < r["baseline_required_count"] for r in comparable),
        transitions={f"{i}_TO_{j}": transitions[(i, j)] for i in STATUSES for j in STATUSES},
        **sums, **counts,
    )


def summarize(rows):
    return dict(
        overall=cohort(rows),
        by_model={m: {
            budget: cohort([r for r in rows if r["model"] == m and r["budget"] == budget])
            for budget in BUDGETS
        } for m in MODELS},
        by_budget={budget: cohort([r for r in rows if r["budget"] == budget]) for budget in BUDGETS},
    )


def group_rows(summary):
    for model, source in [*summary["by_model"].items(), ("ALL_MODELS", summary["by_budget"])]:
        for budget, stats in source.items():
            yield dict(model=model, budget=budget,
                       **{key: v for key, v in stats.items() if key != "transitions"}, **stats["transitions"])


def _slacks(problem, buys, required):
    s80, s10, issue = margins(problem, buys, required)
    return dict(s80=s80, s10=s10, issue=issue)


def rescue_examples(rows, packets, active, joint):
    examples = []
    lines = []
    for budget in ("1", "2"):
        report = next(r for r in rows if r["budget"] == budget and r["rescued"])
        key = (report["model"], report["step"])
        problem = packets[key]
        answer = joint[(*key, budget)]
        rank = sorted(
            (key for key, row in problem["rows"].items() if row["sent"] < 0),
            key=lambda key: (problem["rows"][key]["sent"] * problem["rows"][key]["mark"], key),
        )
        chosen = tuple(sorted(rank[:int(budget)]))
        for issue, row in sorted(problem["rows"].items()):
            if row["sent"]:
                lines.append(dict(
                    model=key[0], step=key[1], budget=budget, key=issue, active=active[key][issue], **row,
                    baseline_required=int(issue in chosen), allocation_required=int(issue in answer["required"]),
                    allocation_buy=answer["buys"].get(issue, 0) if row["sent"] > 0 else None,
                    nominal_micro=abs(row["sent"]) * row["mark"] * MICRO_PER_CENT,
                ))
        asked = sent_buys(problem)
        following = next(issue for issue, sent in asked.items() if answer["buys"].get(issue, 0) < sent)
        before = {issue: qty for issue, qty in answer["buys"].items() if issue < following}
        next_buys = before | {following: answer["buys"].get(following, 0) + 1}
        base80, base10, _ = _unconfirmed(problem)
        _, after_next = apply_buys(problem, base80, base10, next_buys)
        examples.append(dict(
            case=report, fixed=chosen, required=answer["required"], kept=answer["buys"],
            next_key=following, next_required_individual=tuple(sorted(k for k, v in after_next.items() if v < 0)),
            next_with_joint_required=_slacks(problem, next_buys, answer["required"]),
            fixed_zero=_slacks(problem, {}, chosen),
            joint_zero=_slacks(problem, {}, answer["required"]),
            joint_kept=_slacks(problem, answer["buys"], answer["required"]),
            sale_nominal_micro={issue: abs(problem["rows"][issue]["sent"]) * problem["rows"][issue]["mark"]
                                * MICRO_PER_CENT for issue in rank},
        ))
    return lines, examples


def counterexample():
    problem = dict(nav=99_991_044, opening=80_291_044, rows={
        "A": dict(old=0, mark=50, sent=1, limit=249),
        "B": dict(old=0, mark=100, sent=9, limit=100),
        "S_BIG": dict(old=1, mark=980, sent=-1, limit=980),
        "S_SMALL": dict(old=10, mark=99, sent=-1, limit=99),
    })
    outcomes = {}
    for name, run in (("allocation", allocate), ("baseline", baseline)):
        decision = run(problem, 1)
        outcomes[name] = dict(**decision, reserved_micro=reserve(problem, decision["buys"]),
                              **_slacks(problem, decision["buys"], decision["required"]))
    return dict(problem=problem, outcomes=outcomes)
