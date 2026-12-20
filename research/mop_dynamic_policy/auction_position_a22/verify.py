"""Проверка физических остатков A22 из опубликованных Git-входов."""
import argparse
from collections import Counter
import csv
from fractions import Fraction
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from basis_a22 import book_basis, dated_sources, issue_books, witness
from inputs_a22 import (
    BOOKS, ROOT, a21_2020, archive_orders, archived_books, calendar, csv_rows, digest, need, read_inputs,
    unique, volumes_2019,
)
from inventory import run_chain


MODES = (("lag", 1), ("lag", 10), ("execution", 1), ("execution", 10))
INTERVALS = (
    "conditional_quantity", "mechanical_before", "mechanical_after", "control_before", "control_after",
    "control_fill", "mechanical_deficit", "sale_shortfall",
)


def render(value):
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def csv_bytes(rows):
    need(bool(rows), "Пустая таблица выпуска")
    with io.StringIO(newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: render(v) for k, v in row.items()} for row in rows)
        return output.getvalue().encode()


def flatten(row):
    fields = {k: v for k, v in row.items() if k not in (*INTERVALS, "basis_changes")}
    for name in INTERVALS:
        left, right = row[name]
        fields[name + "_lo"] = left
        fields[name + "_hi"] = right
    fields["basis_changes"] = "|".join(f"{date}={ratio}" for date, ratio in row["basis_changes"])
    return fields


def first_violations(rows):
    found = {}
    for x in rows:
        mode = x["violation_status"]
        if mode == "none":
            continue
        tag = "exact" if x["exact"] else "bounded_guaranteed" if mode == "guaranteed" else "bounded_possible"
        if tag in found:
            continue
        found[tag] = {
            "year": x["year"], "book": x["book"], "security_id": x["security_id"], "symbol": x["symbol"],
            "timing": x["timing"], "bp": x["bp"], "kind": tag, "signal": x["signal"],
            "execution": x["execution"], "archived_fill": x["archived_fill"],
            "quantity_lo": x["conditional_quantity"][0], "quantity_hi": x["conditional_quantity"][1],
            "available_lo": x["mechanical_before"][0], "available_hi": x["mechanical_before"][1],
            "shortfall_lo": x["sale_shortfall"][0], "shortfall_hi": x["sale_shortfall"][1],
            "residual_lo": x["mechanical_after"][0], "residual_hi": x["mechanical_after"][1],
            "control_fill_lo": x["control_fill"][0], "control_fill_hi": x["control_fill"][1],
            "gap_date": x["gap_date"], "gap_reason": x["gap_reason"],
        }
    return found


def chain_summary(rows, first):
    last = rows[-1]
    result = {k: last[k] for k in ("year", "book", "security_id", "timing", "bp")}
    result.update({
        "rows": len(rows), "exact_rows": sum(x["exact"] for x in rows),
        "status": "exact" if last["exact"] else "UNKNOWN",
        "first_gap_date": last["gap_date"], "first_gap_reason": last["gap_reason"],
        "exact_prefix_min": last["exact_prefix_min"],
        "final_mechanical_lo": last["mechanical_after"][0], "final_mechanical_hi": last["mechanical_after"][1],
        "final_control_lo": last["control_after"][0], "final_control_hi": last["control_after"][1],
    })
    for name in ("exact", "bounded_guaranteed", "bounded_possible"):
        x = first.get(name, {})
        result[f"first_{name}_sale"] = x.get("execution")
        result[f"first_{name}_shortfall_lo"] = x.get("shortfall_lo")
        result[f"first_{name}_shortfall_hi"] = x.get("shortfall_hi")
    return result


def summarize(chains, rows):
    groups = []
    for year in (2019, 2020):
        for book in (*BOOKS, "all_books"):
            for timing, bp in MODES:
                subset = [x for x in chains if (x["year"], x["timing"], x["bp"]) == (year, timing, bp)
                          and (book == "all_books" or x["book"] == book)]
                exact = [x for x in subset if x["status"] == "exact"]
                groups.append({
                    "year": year, "book": book, "timing": timing, "bp": bp,
                    "submitted_rows": sum(x["rows"] for x in subset), "chains": len(subset),
                    "fully_exact_chains": len(exact), "chains_with_unknown": len(subset) - len(exact),
                    "exact_rows_before_stop": sum(x["exact_rows"] for x in subset),
                    "exact_first_violations": sum(bool(x["first_exact_sale"]) for x in subset),
                    "fully_exact_chains_with_violation": sum(bool(x["first_exact_sale"]) for x in exact),
                    "guaranteed_violations_after_gap": sum(bool(x["first_bounded_guaranteed_sale"]) for x in subset),
                    "possible_violations_after_gap": sum(bool(x["first_bounded_possible_sale"]) for x in subset),
                    "min_exact_prefix": min(x["exact_prefix_min"] for x in subset),
                    "min_fully_exact": min((x["exact_prefix_min"] for x in exact), default=None),
                })
    coverage = []
    for year in (2019, 2020):
        for book in (*BOOKS, "all_books"):
            part = [r for r in rows if r["year"] == year and (book == "all_books" or r["book"] == book)]
            supports = Counter((r["lag_volume"] is not None, r["execution_volume"] is not None) for r in part)
            state = Counter(r["archive_fill_status"] for r in part)
            coverage.append({
                "year": year, "book": book, "submitted_rows": len(part),
                "paired": supports[True, True], "lag_only": supports[True, False],
                "execution_only": supports[False, True], "neither": supports[False, False],
                "archive_full": state["full"], "archive_no_fill": state["no_archived_fill"],
                "archive_partial": state["partial"],
            })
    return groups, coverage


def example_rows(chains, rows_by_chain):
    examples = []
    for year in (2019, 2020):
        for timing, bp in MODES:
            subset = [x for x in chains if (x["year"], x["timing"], x["bp"]) == (year, timing, bp)]
            stable = next(x for x in subset if x["status"] == "exact" and x["rows"] > 1 and not x["first_exact_sale"])
            unknown = next(x for x in subset if x["status"] == "UNKNOWN"
                           and x["final_mechanical_lo"] is not None and x["final_mechanical_hi"] is not None
                           and x["final_mechanical_lo"] != x["final_mechanical_hi"])
            for name, chain in (("stable", stable), ("incomplete", unknown)):
                key = (year, chain["book"], chain["security_id"], timing, bp)
                group = rows_by_chain[key]
                for row in group:
                    examples.append({"example": name, **flatten(row)})
    return examples


def prepare(repo):
    raw, revisions = read_inputs(repo)
    sessions, signals = calendar(raw["sessions"])
    clearing = unique(csv_rows(raw["trade_dates"]), lambda r: r["trade_date"], "Расчетный календарь")
    archives = archive_orders(archived_books(raw), volumes_2019(raw, signals), a21_2020(raw, signals),
                              signals, clearing, sessions)
    path, events, latest = dated_sources(raw, archives)
    controls = witness(raw, archives, sessions, path, events)
    return raw, revisions, sessions, archives, controls, events, latest


def calculate(repo, witness_only=False):
    raw, revisions, sessions, archives, controls, events, latest = prepare(repo)
    if witness_only:
        return {"witnesses.csv": csv_bytes(controls)}
    grouped = issue_books(archives)
    basis, basis_receipt = book_basis(raw, grouped, sessions, events, latest)
    detailed, chains, violations, index = [], [], [], {}
    for key, orders in grouped.items():
        days = [d for d in sessions if orders[0]["execution"] <= d <= orders[-1]["execution"]]
        for timing, bp in MODES:
            rows = run_chain(orders, days, basis[key], Fraction(0), timing, bp)
            first = first_violations(rows)
            chains.append(chain_summary(rows, first))
            violations.extend(first.values())
            detailed.extend(flatten(row) for row in rows)
            index[(*key, timing, bp)] = rows
    need(len(grouped) == 323 and len(detailed) == 4724 and len(chains) == 1292, "Полнота цепочек и режимов")
    key = {(x["year"], x["timing"]): x for x in controls }
    for (year, timing), witness_row in key.items():
        group = index[year, "boosted_standard", witness_row["security_id"], timing, 10]
        sale = group[1]
        if witness_row["deficit"]:
            need(sale["exact"] and sale["sale_shortfall"] == (witness_row["deficit"],) * 2
                 and sale["control_fill"] == (-witness_row["buy"],) * 2, "Свидетель и непрерывная цепочка")
        else:
            need(sale["exact"] and sale["sale_shortfall"] == (0, 0), "Контроль EXPD без дефицита")
    summary, coverage = summarize(chains, archives)
    output = {
        "witnesses.csv": csv_bytes(controls),
        "rows.csv": csv_bytes(detailed),
        "chains.csv": csv_bytes(chains),
        "first_violations.csv": csv_bytes(violations),
        "coverage.csv": csv_bytes(coverage),
        "basis.csv": csv_bytes(basis_receipt),
        "summary.csv": csv_bytes(summary),
        "examples.csv": csv_bytes(example_rows(chains, index)),
    }
    receipt = {
        "task": "R16 / A22", "source_revisions": revisions,
        "inputs_sha256": digest((ROOT / "inputs.json").read_bytes()),
        "artifacts_sha256": {name: digest(raw) for name, raw in output.items()},
        "positions_scope": "fixed archived orders, conditional time-of-delivery, no trading replay",
        "strict_early_volume": "UNKNOWN",
        "actual_delivery": "UNKNOWN",
        "basis_sessions": sum(x["sessions"] for x in basis_receipt),
        "totals": [{k: render(v) for k, v in x.items()} for x in summary if x["book"] == "all_books"],
    }
    output["receipt.json"] = (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--witness", action="store_true")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--out", type=Path)
    args = parser.parse_args()
    outputs = calculate(args.repo.resolve(), args.witness)
    if args.witness:
        sys.stdout.write(outputs["witnesses.csv"].decode())
        return
    if args.check:
        destination = ROOT / "output"
        need({x.name for x in destination.iterdir()} == set(outputs), "Состав выпуска")
        for name, value in outputs.items():
            need((destination / name).read_bytes() == value, f"Разошелся выпуск: {name}")
    else:
        args.out.mkdir()
        for name, value in outputs.items():
            (args.out / name).write_bytes(value)
    for name, value in sorted(outputs.items()):
        print(digest(value), name)
    print("PASS A22: 584 + 597 подач, четыре режима, два свидетеля и повтор без торговли")


if __name__ == "__main__":
    main()
