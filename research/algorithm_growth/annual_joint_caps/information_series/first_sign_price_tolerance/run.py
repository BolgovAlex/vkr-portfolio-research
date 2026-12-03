"""Точная верхняя граница М05 при погрешности двух первых отметок SPY."""

from argparse import ArgumentParser
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import pairwise, product
import json
from pathlib import Path
import sys
from typing import cast


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from curves import Groups, difference, extremal_curve, maximum, value
from family_composition.run import (
    admission, affine_curves, load_inputs, verify_pure, verify_vertices, witness_at,
)
from study import book_losses, partitions


PROTOCOL_SHA256 = "913fadbc22bc366ddb801fbe15bc13e3fff1fd2c0928da07fe6db40b9a972ed6"
HAIRCUT = "1/5"
CONTROLS = (Q(1, 50), Q(1, 20), Q(1, 2), Q(97, 100))


def observed_signs(initial, first, eps):
    signs = []
    if first * (1 - eps) <= initial * (1 + eps):
        signs.append("other")
    if first * (1 + eps) > initial * (1 - eps):
        signs.append("up")
    return tuple(signs)


def tolerance_regions(marks):
    thresholds = {mode: abs(first - initial) / (first + initial)
                  for mode, (initial, first) in marks.items()}
    regions = []
    partition_sets = []
    for left, right in pairwise(sorted({Q(0), Q(1), *thresholds.values()})):
        for kind, eps in (("point", left), ("open", (left + right) / 2)):
            allowed = {mode: observed_signs(initial, first, eps)
                       for mode, (initial, first) in marks.items()}
            up_sets = tuple(sorted(tuple(mode for mode, sign in zip(marks, signs, strict=True)
                                         if sign == "up")
                                   for signs in product(*allowed.values())))
            if up_sets not in partition_sets:
                partition_sets.append(up_sets)
            regions.append({"kind": kind, "left": left, "right": left if kind == "point" else right,
                            "probe": eps, "allowed_signs": allowed,
                            "partition_set": partition_sets.index(up_sets)})
    for before, after in pairwise(regions):
        if not set(partition_sets[before["partition_set"]]) <= set(partition_sets[after["partition_set"]]):
            raise ValueError("Разбиения теряются при увеличении допуска")
    return thresholds, regions, partition_sets


def binary_partition(modes, up):
    return {cell: members for cell, members in (
        ("other", tuple(mode for mode in modes if mode not in up)), ("up", up),
    ) if members}


def policy_curves(losses, families, limit, parts, masses):
    intercept, groups, attaining, mixed = affine_curves(losses, families, limit, parts, masses)
    policies = {family: (extremal_curve(slope, Q(intercept)), slope, dict.fromkeys(parts, family))
                for family, slope in cast(dict[str, Groups], groups).items()}
    mixed_slopes = cast(Groups, mixed)
    policies["mixed"] = (extremal_curve(mixed_slopes, Q(intercept)), mixed_slopes, attaining)
    return policies


def prove_law(policy, q, parts, masses, losses, families, limit):
    curve, slopes, family_by_cell = policy
    law = witness_at(q, slopes, family_by_cell, parts, masses, losses, families, limit)
    if law["exceedance"] != value(curve, q):
        raise ValueError(f"Достигающий закон не воспроизвел риск при q={q}")
    return law


def envelope_law(available, upper, q, parts_by_up, masses, losses_by_origin, families, limit):
    origin, up, policy = max(available, key=lambda choice: value(choice[2][0], q))
    law = prove_law(policy, q, parts_by_up[up], masses, losses_by_origin[origin], families, limit)
    if law["exceedance"] != value(upper, q):
        raise ValueError(f"Свидетель не достигает верхней огибающей при q={q}")
    return {"calendar_origin": origin, "up_modes": up, **law}


def characterize(risk, alpha):
    return {"upper": risk, **admission(risk, alpha),
            "control_risk": {str(q): value(risk, q) for q in CONTROLS}}


def calculate():
    raw = (HERE / "protocol.json").read_bytes()
    if sha256(raw).hexdigest() != PROTOCOL_SHA256:
        raise ValueError("Изменился зафиксированный протокол")
    plan = json.loads(raw)
    sources = load_inputs({"inputs_sha256": plan["input_sha256_relative_to_annual_joint_caps"]})
    base, study, calibration = (json.loads(sources[name]) for name in
                                ("protocol.json", "information_series/protocol.json", "calibration.json"))
    reports = {base["origin"]: json.loads(gzip.decompress(sources["paths.json.gz"])),
               **json.loads(gzip.decompress(sources["transfer/paths.json.gz"]))}
    if sorted(reports) != study["calendar_origins"]:
        raise ValueError("Изменился набор календарей")
    prior = json.loads(gzip.decompress(sources["information_series/result.json.gz"]))["risk_rows"]
    prior_mixed = json.loads(sources["information_series/family_composition/result.json"])["risks_by_calendar"]

    exact_calibration = json.loads(sources["calibration.json"], parse_float=Q)
    marks = {row["id"]: tuple(map(Q, row["levels"][:2]))
             for row in sorted(exact_calibration["regimes"], key=lambda row: row["id"])}
    masses = {row["id"]: Q(row["weight"]) for row in calibration["regimes"]}
    classes, first_returns = partitions(calibration)
    if any(initial <= 0 or first <= 0 or first / initial - 1 != first_returns[mode]
           for mode, (initial, first) in marks.items()):
        raise ValueError("Первые отметки не совпали с исходными доходностями")
    if sorted(masses) != sorted(marks) or sum(masses.values()) != 1 or min(masses.values()) <= 0:
        raise ValueError("Изменилось покрытие положительных рыночных масс")
    if sorted(mode for modes in classes["full_path"].values() for mode in modes) != sorted(marks):
        raise ValueError("Эталон полного пути не покрывает все сценарии")
    if any(len(modes) != 1 for modes in classes["full_path"].values()):
        raise ValueError("Для сравнения с полным путем нужна отдельная ячейка на сценарий")
    thresholds, regions, partition_sets = tolerance_regions(marks)
    observed = {up: binary_partition(marks, up) for up in partition_sets[-1]}
    if len(observed) != 2 ** len(marks):
        raise ValueError("Последний интервал должен разрешать каждый бинарный знак")
    initial_up, = partition_sets[0]
    if set(initial_up) != set(classes["first_sign"].get("positive", ())):
        raise ValueError("Начальная ячейка up не совпала с исходным разбиением")

    families = base["families"]
    kinds = (*families, "mixed")
    loss_limit = Q(study["loss_event_strictly_greater_than_usd"])
    alpha = Q(study["maximum_exceedance_probability"])
    if any(len(rows) != len(masses) or {row["mode"]: Q(row["market"]["weight"]) for row in rows} != masses
           for rows in reports.values()):
        raise ValueError("Изменились веса сценариев в книгах")

    checks = dict.fromkeys(("prior_curve_points", "vertex_points", "partition_laws",
                            "ordered_curve_points", "envelope_laws"), 0)
    full_path_equal = [0] * len(partition_sets)
    envelopes = {}
    transition_laws = []
    for method, cap in product(study["methods"], study["ceiling_percent"]):
        candidates = {up: {} for up in observed}
        full_path = {}
        losses_by_origin = {}
        for origin, replay in sorted(reports.items()):
            losses = book_losses(replay, f"{study['profile']}/{method}/{cap}", Q(HAIRCUT))
            if set(losses) != set(masses) or any(set(cases) != set(base["access"]) for cases in losses.values()):
                raise ValueError(f"Неполная книга для {origin}/{method}/{cap}")
            losses_by_origin[origin] = losses
            full_path[origin] = policy_curves(losses, families, loss_limit, classes["full_path"], masses)

            for up, parts in observed.items():
                policies = policy_curves(losses, families, loss_limit, parts, masses)
                candidates[up][origin] = policies
                for kind, policy in policies.items():
                    curve, slopes, _ = policy
                    pure = ({kind: slopes} if kind != "mixed" else
                            {family: policies[family][1] for family in families})
                    checks["vertex_points"] += verify_vertices(curve[0][1], pure, curve)
                    for q in sorted({*CONTROLS, *(q for q, _ in curve)}):
                        prove_law(policy, q, parts, masses, losses, families, loss_limit)
                        checks["partition_laws"] += 1
                    local_gap = difference(full_path[origin][kind][0], curve)
                    if any(gap < 0 for _, gap in local_gap):
                        raise ValueError(f"Бинарный знак превысил полный путь для {origin}/{method}/{cap}/{kind}")
                    checks["ordered_curve_points"] += len(local_gap)
            for info, policies in (("first_sign", candidates[initial_up][origin]), ("full_path", full_path[origin])):
                key = f"{origin}/{method}/{cap}/{HAIRCUT}/{info}"
                for family in families:
                    checks["prior_curve_points"] += verify_pure(policies[family][0], prior[f"{key}/{family}"]["upper"])
                checks["prior_curve_points"] += verify_pure(policies["mixed"][0], prior_mixed[key]["mixed_family_risk"])

        for kind in kinds:
            full = maximum(policies[kind][0] for policies in full_path.values())
            by_set = []
            key = f"{method}/{cap}/{kind}"
            for index, subsets in enumerate(partition_sets):
                available = [(origin, up, policy[kind]) for up in subsets
                             for origin, policy in candidates[up].items()]
                upper = maximum(policy[0] for _, _, policy in available)
                full_path_equal[index] += all(gap == 0 for _, gap in difference(full, upper))
                admitted = admission(upper, alpha)["fixed_q_closed_intervals"]
                probes = {*CONTROLS, *(q for q, _ in upper), *(q for interval in admitted for q in interval)}
                for q in sorted(probes):
                    envelope_law(available, upper, q, observed, masses, losses_by_origin, families, loss_limit)
                    checks["envelope_laws"] += 1
                if by_set:
                    change = difference(upper, by_set[-1])
                    if any(gap < 0 for _, gap in change):
                        raise ValueError(f"Риск снизился с ростом допуска для {key}")
                    checks["ordered_curve_points"] += len(change)
                    q, extra = max(change, key=lambda point: point[1])
                    if extra:
                        law = envelope_law(available, upper, q, observed, masses, losses_by_origin,
                                           families, loss_limit)
                        transition_laws.append({"method_cap_family": key, "partition_set": index,
                                                "previous_risk": value(by_set[-1], q), **law})
                by_set.append(upper)
            envelopes[key] = {"by_partition_set": by_set, "full_path": full}

    # Общие формы кривых хранятся один раз, ссылки - индексы с нуля.
    risks = []
    risk_ids = {}
    curve_index = {}
    for key, envelopes_by_info in envelopes.items():
        by_set = []
        for risk in (*envelopes_by_info["by_partition_set"], envelopes_by_info["full_path"]):
            if risk not in risk_ids:
                risk_ids[risk] = len(risks)
                risks.append(characterize(risk, alpha))
            by_set.append(risk_ids[risk])
        curve_index[key] = {"by_partition_set": by_set[:-1], "full_path": by_set[-1]}

    decisions = {}
    for method, kind in product(study["methods"], kinds):
        decisions[f"{method}/{kind}"] = {
            str(q): [[cap for cap in study["ceiling_percent"]
                      if value(envelopes[f"{method}/{cap}/{kind}"]["by_partition_set"][index], q) <= alpha]
                     for index in range(len(partition_sets))]
            for q in CONTROLS
        }

    return {"protocol_sha256": PROTOCOL_SHA256, "terminal_equity_haircut": HAIRCUT,
            "loss_event_strictly_greater_than_usd": loss_limit, "risk_limit": alpha,
            "mode_marks": {mode: {"initial": initial, "first": first, "mass": masses[mode],
                                  "sign_switch_eps": thresholds[mode]}
                           for mode, (initial, first) in marks.items()},
            "epsilon_regions": regions, "partition_sets_up_modes": partition_sets,
            "curve_index": curve_index, "curves": risks, "passing_caps_by_partition_set": decisions,
            "transition_laws": transition_laws, "full_path_equal_curves_by_partition_set": full_path_equal,
            "checks": checks}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = calculate()
    path = HERE / "result.json"
    data = (json.dumps(result, indent=2, default=str) + "\n").encode()
    if args.check:
        if path.read_bytes() != data:
            raise SystemExit("Результат не совпал")
    else:
        path.write_bytes(data)
    print(json.dumps(result["checks"], sort_keys=True))


if __name__ == "__main__":
    main()
