"""Проверяет линейную определимость отметок по трем сохраненным оценкам"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from evidence import BASE_SHA, MODELS, YEARS, load_ledger, require, unique_anchor_candidates
from linear import solve_slice


VARIANTS = ("sums", "with_execution")
ZERO = Fraction(0)


def fraction_json(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неожиданный тип результата {type(value).__name__}")
    return str(value)


def dot(left, right):
    return sum((a * b for a, b in zip(left, right, strict=True) if a and b), ZERO)


def sparse(vector):
    return [[index, str(value)] for index, value in enumerate(vector) if value]


def proof(year, day, variant, matrix, rhs, anchors, result):
    n = len(matrix[0])
    anchor_order = sorted(anchors)
    coefficients = matrix + [tuple(int(i == j) for i in range(n)) for j in anchor_order]
    values = rhs + [anchors[index] for index in anchor_order]
    transposed = list(zip(*coefficients, strict=True))
    basis = result["nullspace"]
    label = f"{year}/{day}/{variant}"
    require(len(basis) == result["nullity"] == n - result["rank"] and
            all(not dot(row, direction) for row in coefficients for direction in basis), f"Неверный базис {label}")
    certificate = {"year": year, "date": day, "variant": variant, "anchor_columns": anchor_order,
                   "null_basis": [sparse(direction) for direction in basis], "row_combinations": [],
                   "algebraic_particular": None, "residuals_usd": None, "contradiction": None}
    contradiction = result["contradiction"]
    if result["status"] == "STOP":
        require(contradiction is not None, f"Нет свидетельства противоречия {label}")
        assert contradiction is not None
        weights = contradiction["weights"]
        residual = dot(weights, values)
        require(all(not dot(weights, column) for column in transposed) and residual == contradiction["residual"] != 0,
                f"Неверное свидетельство противоречия {label}")
        certificate["contradiction"] = {"row_weights": sparse(weights), "residual_usd": str(residual)}
        return certificate

    particular = result["particular"]
    require(particular is not None, f"Нет алгебраического свидетеля {label}")
    assert particular is not None
    residuals = [dot(row, particular) - value for row, value in zip(coefficients, values, strict=True)]
    require(not any(residuals) and tuple(residuals) == result["residuals"], f"Остатки уравнений ненулевые {label}")
    certificate.update(algebraic_particular=sparse(particular), residuals_usd=[str(value) for value in residuals])
    for i, coordinate in enumerate(result["coordinates"]):
        witness = coordinate["witness"]
        if coordinate["kind"] == "DETERMINED":
            require(isinstance(witness, tuple), f"Нет комбинации исходных строк {label}/{i}")
            assert isinstance(witness, tuple)
            row_results = [dot(witness, column) for column in transposed]
            require(all(value == int(j == i) for j, value in enumerate(row_results)) and
                    dot(witness, values) == coordinate["value"], f"Неверная комбинация для координаты {label}/{i}")
            certificate["row_combinations"].append({"column": i, "row_weights": sparse(witness)})
        else:
            require(coordinate["kind"] == "UNKNOWN" and type(witness) is int and basis[witness][i] != 0,
                    f"Нет нулевого направления для координаты {label}/{i}")
    return certificate


def coordinate_status(coordinate):
    if coordinate["kind"] == "DETERMINED":
        value = coordinate["value"]
        assert value is not None
        return "CONDITIONAL" if value > 0 else "NONPOSITIVE"
    return coordinate["kind"]


def coordinate_evidence(prefix, column, coordinate):
    kind = coordinate["kind"]
    if kind == "DETERMINED":
        evidence_kind, reference = "row_combination", column
    elif kind == "UNKNOWN":
        evidence_kind, reference = "null_basis", coordinate["witness"]
    else:
        evidence_kind, reference = "contradiction", None
    return {f"{prefix}_status": coordinate_status(coordinate), f"{prefix}_fixed_value_usd": coordinate["value"],
            f"{prefix}_witness_kind": evidence_kind, f"{prefix}_witness_index": reference}


def mark_coverage(base, with_execution):
    if base == "CONDITIONAL":
        return "DETERMINED_FROM_SUMS"
    if with_execution == "CONDITIONAL":
        return "ONLY_WITH_EXECUTION_HYPOTHESIS"
    if "STOP" in (base, with_execution):
        return "STOP"
    if "NONPOSITIVE" in (base, with_execution):
        return "NONPOSITIVE"
    return "UNKNOWN_IN_SYSTEM"


def calculate_slice(year, day, post, rhs, active, candidates):
    ordered = sorted(post)
    column_map = {issue: column for column, issue in enumerate(ordered)}
    matrix = [tuple(post[issue][index] for issue in ordered) for index in range(len(MODELS))]
    anchors = {column: candidates[issue] for issue, column in column_map.items() if issue in candidates}
    active_set = {issue for _, issue in active}
    results = {"sums": solve_slice(matrix, rhs), "with_execution": solve_slice(matrix, rhs, anchors)}
    systems, certs = [], []
    for variant, result in results.items():
        explicit = anchors if variant == "with_execution" else {}
        cert = proof(year, day, variant, matrix, rhs, explicit, result)
        certs.append(cert)
        statuses = Counter(coordinate_status(item) for item in result["coordinates"])
        residual = result["residuals"]
        collision = result["contradiction"]
        systems.append({"year": year, "date": day, "variant": variant, "is_signal": bool(active),
                        "columns": len(matrix[0]), "anchors": len(explicit), "status": result["status"],
                        "rank": result["rank"], "augmented_rank": result["augmented_rank"], "nullity": result["nullity"],
                        **{f"marked_{model}_usd": val for model, val in zip(MODELS, rhs, strict=True)},
                        **{f"residual_{model}_usd": residual[i] if residual is not None else None for i, model in enumerate(MODELS)},
                        "max_abs_equation_residual_usd": max(map(abs, residual), default=ZERO) if residual is not None else None,
                        "contradiction_rhs_usd": collision["residual"] if collision else None,
                        "conditional_coordinates": statuses["CONDITIONAL"], "unknown_coordinates": statuses["UNKNOWN"],
                        "nonpositive_coordinates": statuses["NONPOSITIVE"], "stopped_coordinates": statuses["STOP"]})
    holdings = []
    for issue, column in column_map.items():
        base, extended = (results[variant]["coordinates"][column] for variant in VARIANTS)
        item = {"year": year, "date": day, "security_id": issue, "column": column, "active_on_signal": issue in active_set,
                **{f"post_{model}": value for model, value in zip(MODELS, post[issue], strict=True)},
                "anchor_model_price_usd": anchors.get(column), **coordinate_evidence("sums", column, base),
                **coordinate_evidence("with_execution", column, extended), "market_price_status": "UNKNOWN"}
        holdings.append(item)
    coverage = []
    for ordinal, issue in active:
        coordinate = holdings[column_map[issue]] if issue in column_map else None
        base, extended = ((coordinate["sums_status"], coordinate["with_execution_status"])
                          if coordinate is not None else ("OUTSIDE_SYSTEM", "OUTSIDE_SYSTEM"))
        coverage.append({"year": year, "signal": day, "ordinal": ordinal, "security_id": issue,
                         "column": column_map.get(issue), "sums_status": base, "with_execution_status": extended,
                         "coverage": mark_coverage(base, extended) if coordinate is not None else "OUTSIDE_SYSTEM",
                         "price_status": "UNKNOWN"})
    return systems, holdings, coverage, certs


def coverage_summary(year, systems, coordinates, signals):
    selected = [row for row in systems if year == "all" or row["year"] == year]
    held = [row for row in coordinates if year == "all" or row["year"] == year]
    active = [row for row in signals if year == "all" or row["year"] == year]
    grouped = {variant: [row for row in selected if row["variant"] == variant] for variant in VARIANTS}
    measures = {}
    for variant, rows in grouped.items():
        measures[variant] = {"sessions": len(rows), "occupied_sessions": sum(row["columns"] > 0 for row in rows),
                             "full_rank_occupied_sessions": sum(row["columns"] > 0 and row["nullity"] == 0 and row["status"] == "OK" for row in rows),
                             "stopped_sessions": sum(row["status"] == "STOP" for row in rows),
                             "rank_counts": dict(sorted(Counter(row["rank"] for row in rows).items())),
                             "conditional_coordinates": sum(row["conditional_coordinates"] for row in rows),
                             "unknown_coordinates": sum(row["unknown_coordinates"] for row in rows),
                             "nonpositive_coordinates": sum(row["nonpositive_coordinates"] for row in rows),
                             "stopped_coordinates": sum(row["stopped_coordinates"] for row in rows),
                             "sum_nullity": sum(row["nullity"] for row in rows)}
    active_counts = Counter(row["coverage"] for row in active)
    return {"year": year, "held_coordinates": len(held), "active_signal_coordinates": len(active),
            "active_dates": len({(row["year"], row["signal"]) for row in active}),
            "active_coverage": {label: active_counts[label] for label in ("OUTSIDE_SYSTEM", "DETERMINED_FROM_SUMS",
                                "ONLY_WITH_EXECUTION_HYPOTHESIS", "UNKNOWN_IN_SYSTEM", "STOP", "NONPOSITIVE")},
            "sums": measures["sums"], "with_execution": measures["with_execution"],
            "used_anchors": sum(row["anchor_model_price_usd"] is not None for row in held),
            "extra_determined_without_direct_anchor": sum(row["sums_status"] != "CONDITIONAL" and
                                                        row["with_execution_status"] == "CONDITIONAL" and
                                                        row["anchor_model_price_usd"] is None for row in held)}


def examples(post, archive, candidate_prices, positions, systems, active):
    signal = ("2020", "2020-01-31")
    first, second = "CUSIP.025537101", "CUSIP.25746U109"
    first_qty, second_qty = post[signal][first], post[signal][second]
    directions = (Fraction(8), Fraction(-7))
    changes = [dot(pair, directions) for pair in zip(first_qty, second_qty, strict=True)]
    require(not any(changes) and second in {issue for _, issue in active[signal]}, "Разошелся пример нулевого направления")
    base = next(row for row in systems if (row["year"], row["date"], row["variant"]) == (*signal, "sums"))
    execution = ("2019", "2019-02-01")
    target = "CUSIP.29364G103"
    held = post[execution]
    direct = {issue: candidate_prices[(*execution, issue)] for issue in held if (*execution, issue) in candidate_prices}
    require(set(held) - direct.keys() == {target} and held[target][1] > 0, "Разошелся пример условного остатка")
    spent = sum((held[issue][1] * price for issue, price in direct.items()), ZERO)
    value_b = Fraction(archive[(*execution, "B")]["marked_positions_usd"])
    derived = (value_b - spent) / held[target][1]
    result = next(row for row in positions if (row["year"], row["date"], row["security_id"]) == (*execution, target))
    require(derived == result["with_execution_fixed_value_usd"], "Остаточное уравнение не совпадает с сертификатом")
    return {
        "signal_null_direction": {"year": signal[0], "date": signal[1], "first_issue": first, "second_issue": second,
                                  "first_quantity": first_qty, "second_quantity": second_qty, "direction_usd": directions,
                                  "equation_changes_usd": changes, "marked_B_usd": base["marked_B_usd"],
                                  "columns": base["columns"], "rank": base["rank"], "nullity": base["nullity"]},
        "inferred_with_execution": {"year": execution[0], "date": execution[1], "security_id": target,
                                    "book": "B", "positions": len(held), "anchors": len(direct),
                                    "marked_B_usd": value_b, "anchored_contribution_B_usd": spent,
                                    "target_quantity": held[target][1], "conditional_value_usd": derived},
    }


def analyze(repo):
    hashes, days, archive, post, active, price_rows, unconfirmed = load_ledger(repo)
    candidates, conflicts = unique_anchor_candidates(price_rows)
    by_day = defaultdict(dict)
    for (year, day, issue), value in candidates.items():
        by_day[year, day][issue] = value
    systems, positions, signals, certs = [], [], [], []
    for year, day in days:
        rhs = [Fraction(archive[year, day, model]["marked_positions_usd"]) for model in MODELS]
        systems_day, pos_day, signals_day, certs_day = calculate_slice(year, day, post.get((year, day), {}), rhs,
                                                                     active.get((year, day), []), by_day.get((year, day), {}))
        systems.extend(systems_day)
        positions.extend(pos_day)
        signals.extend(signals_day)
        certs.extend(certs_day)
    anchors = []
    for (year, day, issue), observations in sorted(price_rows.items()):
        key = (year, day, issue)
        in_system = issue in post.get((year, day), {})
        conflict = conflicts.get(key)
        anchors.append({"year": year, "date": day, "security_id": issue, "own_archive_rows": len(observations),
                        "models": " ".join(model for model in MODELS if any(row["model"] == model for row in observations)),
                        "price_candidates_usd": " ".join(map(str, conflict or [candidates[key]])), "in_system": in_system,
                        "status": "CONFLICT_NOT_USED" if conflict else "ANCHOR_USED" if in_system else "OUTSIDE_SYSTEM",
                        "market_price_status": "UNKNOWN"})
    scope = {name: coverage_summary(name, systems, positions, signals) for name in (*YEARS, "all")}
    summary = {"base_sha": BASE_SHA, "inputs_sha256": hashes, "data_scope": "US_LEDGER_R79_CONDITIONAL",
               "systems_by_year": scope, "execution_price_keys": len(price_rows),
               "archive_fills": sum(map(len, price_rows.values())), "absent_exec_prices": len(unconfirmed),
               "conflicting_execution_price_keys": len(conflicts),
               "unique_anchors_outside_system": sum(row["status"] == "OUTSIDE_SYSTEM" for row in anchors),
               "market_quote_admission": "UNKNOWN", "real_execution": "UNKNOWN", "depth": "UNKNOWN",
               "observed_slippage": "UNKNOWN", "new_trading": "STOP",
               "examples": examples(post, archive, candidates, positions, systems, active)}
    return summary, {"systems.csv": systems, "held_marks.csv": positions, "signal_coverage.csv": signals,
                     "execution_candidates.csv": anchors, "missing_execution.csv": unconfirmed}, certs


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_summary(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True, default=fraction_json) + "\n",
                    encoding="utf-8")


def generate(repo, target):
    from section import render

    try:
        summary, tables, certs = analyze(repo)
    except (ValueError, KeyError) as error:
        target.mkdir(parents=True, exist_ok=True)
        write_summary(target / "summary.json", {"base_sha": BASE_SHA, "input_status": "STOP",
                      "dependent_mark_coverage": "UNKNOWN", "reason": str(error)})
        raise
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(target / name, rows)
    with (target / "witnesses.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for cert in certs:
            handle.write(json.dumps(cert, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
    write_summary(target / "summary.json", summary)
    (target / "section.md").write_text(render(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
