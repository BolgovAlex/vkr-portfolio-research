"""Концентрация историй, точное совместное покрытие и распределения"""

from collections import Counter, defaultdict
from fractions import Fraction
from math import ceil

from api import Prefix, coverage, solve


YEARS = (25, 35, 40, 50)
SCENARIOS = ("P", "Q")
PERCENTAGES = (50, 80, 95)
COLUMNS = ("years", "scenario", "train_pairs", "train_uses", "current", "common", "same", "issues")
METRICS = ("train_pairs", "train_uses", "current", "union_pairs")


def _weight(row, metric):
    if metric == "union_pairs":
        return row["train_pairs"] + row["current"] - row["same"]
    return row[metric]


def _marginals(rows, year, scenario):
    facts = []
    for metric in METRICS:
        counts = Counter()
        for row in rows:
            counts[_weight(row, metric)] += row["issues"]
        prefix = Prefix(counts)
        total, top_n = prefix.weights[-1], prefix.size // 5
        top_weight = prefix.top(top_n)
        record = dict(
            years=year, scenario=scenario, metric=metric, histories=prefix.size,
            histories_with_metric=prefix.size - counts[0], metric_total=total, top20_histories=top_n,
            top20_covered=top_weight, top20_fraction=Fraction(top_weight, total) if total else None,
        )
        for percent in PERCENTAGES:
            target = ceil(Fraction(total * percent, 100))
            minimum = prefix.need(target)
            record.update({f"target_{percent}": target, f"minimum_{percent}": minimum,
                           f"covered_{percent}": prefix.top(minimum)})
        facts.append(record)
    return facts


def _intersections(rows, year, scenario):
    counts = Counter()
    sums = Counter()
    for row in rows:
        copies = row["issues"]
        train, current = row["train_pairs"] > 0, row["current"] > 0
        if train and current:
            counts["both"] += copies
            if row["same"] > 0:
                counts["shared_pair"] += copies
        elif train:
            counts["train_only"] += copies
        else:
            counts["current_only"] += copies
        for metric in (*METRICS, "common", "same"):
            sums[metric] += _weight(row, metric) * copies
    plan_start = 600 - year * 12
    first_current = max(60, plan_start)
    first_common = max(70, plan_start)
    return dict(
        years=year, scenario=scenario, histories=counts["train_only"] + counts["current_only"] + counts["both"],
        histories_train_only=counts["train_only"], histories_current_only=counts["current_only"],
        histories_on_both_axes=counts["both"], histories_with_shared_pair=counts["shared_pair"],
        histories_both_without_shared_pair=counts["both"] - counts["shared_pair"],
        train_pairs=sums["train_pairs"], train_uses=sums["train_uses"], current_pairs=sums["current"],
        common_pairs=sums["common"], same_pairs=sums["same"], union_pairs=sums["union_pairs"],
        current_months=600 - first_current, common_months=600 - first_common,
        train_months=600 - first_common + 59,
    )


def _full_witness(rows, picked):
    remaining = dict(picked)
    facts = []
    for row in rows:
        point = row["train_uses"], row["current"]
        copies = min(remaining.get(point, 0), row["issues"])
        if copies:
            remaining[point] -= copies
            facts.append(dict(
                **row, selected_issues=copies, selected_train_uses=copies * row["train_uses"],
                selected_current=copies * row["current"],
            ))
    if any(remaining.values()):
        raise ValueError("STOP: распределение превышает доступную гистограмму")
    return facts


def _joint(rows, year, scenario):
    answer = solve(rows, 80)
    if answer is None:
        raise ValueError("STOP: неполная гистограмма для покрытия")
    facts = _full_witness(rows, answer.witness)
    selected = sum(row["selected_issues"] for row in facts)
    train, current = coverage(answer.witness)
    t_goal, c_goal = answer.targets
    prev_u, prev_c = answer.previous_caps
    if not (selected == answer.upper and train >= t_goal and current >= c_goal):
        raise ValueError("STOP: свидетельство недопустимо")
    if answer.proof == "MARGINAL_BOUND" and prev_u >= t_goal and prev_c >= c_goal:
        raise ValueError("STOP: меньший бюджет не исключен предельными суммами")
    base = sum(row["issues"] for row in rows)
    record = dict(
        years=year, scenario=scenario, percent=80, histories=base,
        train_target=t_goal, current_target=c_goal, train_minimum=answer.marginal[0],
        current_minimum=answer.marginal[1], joint_minimum=answer.minimum, lower_bound=answer.lower,
        upper_bound=answer.upper, witness_train=train, witness_current=current,
        witness_history_fraction=Fraction(selected, base) if base else None,
        smaller_budget=answer.lower - 1 if answer.lower else None, smaller_train_cap=prev_u,
        smaller_current_cap=prev_c, proof=answer.proof,
        status="OK" if answer.minimum is not None else "UNKNOWN",
    )
    return record, facts


def analyze(raw):
    grouped = defaultdict(list)
    for row in raw:
        grouped[row["years"], row["scenario"]].append(row)
    expected = {(year, scenario) for year in YEARS for scenario in SCENARIOS}
    if set(grouped) != expected:
        raise ValueError("STOP: расходится набор горизонтов и сценариев")
    marginals, intersections, joint, witnesses = [], [], [], []
    for (years, scenario), rows in sorted(grouped.items()):
        rows.sort(key=lambda row: tuple(row[column] for column in COLUMNS[2:-1]))
        marginals.extend(_marginals(rows, years, scenario))
        intersections.append(_intersections(rows, years, scenario))
        record, allocation = _joint(rows, years, scenario)
        joint.append(record)
        witnesses.extend(allocation)
    return (marginals, intersections, joint, witnesses), dict(
        marginals=marginals, intersections=intersections, joint=joint,
        witness_classes=len(witnesses),
    )
