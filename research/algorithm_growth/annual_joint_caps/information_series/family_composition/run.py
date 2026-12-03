"""Точная верхняя граница при смешении серийных и разнесенных отказов."""

from argparse import ArgumentParser
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import chain, pairwise, product
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
INFORMATION = HERE.parent
BOOKS = INFORMATION.parent
sys.path.insert(0, str(INFORMATION))

from curves import allocation, at_most, difference, extremal_curve, maximum, value
from study import book_losses, partitions, slopes


def load_inputs(protocol):
    inputs = {}
    for name, digest in protocol["inputs_sha256"].items():
        raw = (BOOKS / name).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Изменился исходник: {name}")
        inputs[name] = raw
    return inputs


def event_rates(losses, families, limit):
    baseline = {mode: Q(cases["base"] > limit) for mode, cases in losses.items()}
    active = {
        family: {mode: sum(Q(cases[branch] > limit) for branch in members) / len(members)
                 for mode, cases in losses.items()}
        for family, members in families.items()
    }
    return baseline, active


def affine_curves(losses, families, limit, parts, masses):
    baseline, active = event_rates(losses, families, limit)
    intercept = sum(masses[mode] * rate for mode, rate in baseline.items())
    groups = {family: slopes(parts, masses, {mode: rate - baseline[mode] for mode, rate in by_mode.items()})
              for family, by_mode in active.items()}
    attaining = {cell: max(groups, key=lambda family: groups[family][cell][1]) for cell in parts}
    mixed_groups = {cell: groups[attaining[cell]][cell] for cell in parts}
    return intercept, groups, attaining, mixed_groups


def vertex_bound(group_masses, gains, q):
    candidates = []
    for free in range(len(group_masses)):
        fixed = [i for i in range(len(group_masses)) if i != free]
        for bounds in product((False, True), repeat=len(fixed)):
            amounts = [Q(0)] * len(group_masses)
            for i, full in zip(fixed, bounds, strict=True):
                if full:
                    amounts[i] = group_masses[i]
            amounts[free] = q - sum(amounts)
            if 0 <= amounts[free] <= group_masses[free]:
                candidates.append(sum(amount * gain for amount, gain in zip(amounts, gains, strict=True)))
    return max(candidates)


def verify_vertices(intercept, groups, mixed):
    cells = tuple(next(iter(groups.values())))
    group_masses = tuple(groups[next(iter(groups))][cell][0] for cell in cells)
    gains = tuple(tuple(groups[family][cell][1] for family, cell in zip(families, cells, strict=True))
                  for families in product(groups, repeat=len(cells)))
    knots = sorted({sum(mass for mass, used in zip(group_masses, flags, strict=True) if used)
                    for flags in product((False, True), repeat=len(cells))})
    probes = sorted(chain(knots, ((left + right) / 2 for left, right in pairwise(knots))))
    for q in probes:
        observed = intercept + max(vertex_bound(group_masses, gains_by_cell, q) for gains_by_cell in gains)
        if observed != value(mixed, q):
            raise ValueError(f"Перебор углов не совпал при q={q}")
    return len(probes)


def verify_pure(curve, saved):
    previous = tuple(tuple(map(Q, point)) for point in saved)
    probes = {q for q, _ in chain(curve, previous)}
    if any(value(curve, q) != value(previous, q) for q in probes):
        raise ValueError("Изменилась верхняя граница для единственного семейства")
    return len(probes)


def witness_at(q, mixture, family_by_cell, parts, masses, losses, families, limit):
    weights = allocation(mixture, q)
    date_weight = dict.fromkeys(range(1, 5), Q(0))
    p_exceed = Q(0)
    for cell, modes in parts.items():
        conditional = weights[cell] / mixture[cell][0]
        leaves = [("base", 1 - conditional)]
        leaves += [(case, conditional / 2) for case in families[family_by_cell[cell]]]
        for mode, (case, probability) in product(modes, leaves):
            mass = masses[mode] * probability
            p_exceed += mass * (losses[mode][case] > limit)
            if case != "base":
                for day in map(int, case.removeprefix("pair_")):
                    date_weight[day] += mass
    if sum(weights.values()) != q or set(date_weight.values()) != {q / 2}:
        raise ValueError("Свидетель не сохраняет маргинальную вероятность по датам")
    return {"q": q, "mass_by_cell": weights, "family_by_cell": family_by_cell,
            "per_date_refusal_mass": date_weight, "exceedance": p_exceed}


def admission(risk, limit):
    intervals = at_most(risk, limit)
    prefix = intervals[0][1] if intervals and intervals[0][0] == 0 else None
    return {"fixed_q_closed_intervals": intervals, "uncertain_q_through": prefix}


def calculate():
    plan_data = (HERE / "protocol.json").read_bytes()
    plan = json.loads(plan_data)
    sources = load_inputs(plan)
    base, calibration, study = (json.loads(sources[name]) for name in
                                ("protocol.json", "calibration.json", "information_series/protocol.json"))
    prior = json.loads(gzip.decompress(sources["information_series/result.json.gz"]))["risk_rows"]
    reports = {base["origin"]: json.loads(gzip.decompress(sources["paths.json.gz"])),
               **json.loads(gzip.decompress(sources["transfer/paths.json.gz"]))}
    if sorted(reports) != study["calendar_origins"]:
        raise ValueError("Изменился набор календарей")
    masses = {row["id"]: Q(row["weight"]) for row in calibration["regimes"]}
    classes, _ = partitions(calibration)
    alpha = Q(study["maximum_exceedance_probability"])
    limit = Q(study["loss_event_strictly_greater_than_usd"])
    rows = {}
    calendar_decisions = {}
    checks = {"pure_curve_points": 0, "vertex_points": 0, "witnesses": 0}
    for method, cap, haircut, info in product(study["methods"], study["ceiling_percent"],
                                               study["terminal_equity_haircuts"], plan["controls"]):
        mixed_calendars = []
        pure_calendars = []
        parts = classes[info]
        for origin, replay in sorted(reports.items()):
            key = f"{origin}/{method}/{cap}/{haircut}/{info}"
            losses = book_losses(replay, f"{study['profile']}/{method}/{cap}", Q(haircut))
            intercept, groups, family_by_cell, mix = affine_curves(losses, base["families"], limit, parts, masses)
            pure = {family: extremal_curve(by_cell, intercept) for family, by_cell in groups.items()}
            for family, curve in pure.items():
                checks["pure_curve_points"] += verify_pure(curve, prior[f"{key}/{family}"]["upper"])
            pure_risk = maximum(pure.values())
            mixed_risk = extremal_curve(mix, intercept)
            dominant = [family for family, by_cell in groups.items()
                        if all(by_cell[cell] == mix[cell] for cell in parts)]
            if bool(dominant) != (value(mixed_risk, Q(1)) == value(pure_risk, Q(1))):
                raise ValueError(f"Не совпал тест единого максимизирующего семейства: {key}")
            checks["vertex_points"] += verify_vertices(intercept, groups, mixed_risk)
            gap = difference(mixed_risk, pure_risk)
            q_at_max, max_gap = max(gap, key=lambda point: (point[1], point[0]))
            if any(extra < 0 for _, extra in gap):
                raise ValueError(f"Расширение класса снизило верхний риск: {key}")
            witnesses = {}
            for label, q in (("maximum_gap", q_at_max), ("half", Q(1, 2))):
                witness = witness_at(q, mix, family_by_cell, parts, masses, losses, base["families"], limit)
                if witness["exceedance"] != value(mixed_risk, q):
                    raise ValueError(f"Свидетель не достигает верхней границы: {key}, q={q}")
                witnesses[label] = witness
                checks["witnesses"] += 1
            mixed_calendars.append(mixed_risk)
            pure_calendars.append(pure_risk)
            rows[key] = {"pure_family_risk": pure_risk, "mixed_family_risk": mixed_risk,
                         "max_gap": max_gap, "cellwise_dominant_families": dominant, "attaining_laws": witnesses}
        mixed = maximum(mixed_calendars)
        pure = maximum(pure_calendars)
        calendar_decisions[f"{method}/{cap}/{haircut}/{info}"] = {
            "pure": admission(pure, alpha), "mixed": admission(mixed, alpha),
            "mixed_minus_pure_worst_calendar_risk": difference(mixed, pure),
        }
    return {"protocol_sha256": sha256(plan_data).hexdigest(), "checks": checks,
            "risks_by_calendar": rows, "admission_across_calendars": calendar_decisions}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = calculate()
    data = (json.dumps(result, indent=2, default=str) + "\n").encode()
    path = HERE / "result.json"
    if args.check:
        if path.read_bytes() != data:
            raise SystemExit("Результат не совпал")
    else:
        path.write_bytes(data)
    print(json.dumps(result["checks"], sort_keys=True))


if __name__ == "__main__":
    main()
