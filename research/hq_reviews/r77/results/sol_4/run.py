"""Атрибуция сохраненных отказов и расходов условного исполнения R77"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Any


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from attribution import attribute, price_chart
from evidence import (BASE_SHA, CALENDAR, CENT_MICRO, FEE_BP, M04, MODELS, PATH_FILES, PATH_KEYS, RECORD,
                      START_MICRO, csv_rows, index, input_bytes, read_path, require)


KEY_COLUMNS = ("regime", "signal", "date", "security_id")
ORDER_COLUMNS = ("regime", "model", "signal", "date", "security_id")
PRICE_COLUMNS = ("mark_cents", "limit_cents", "close_cents", "nominal_mark_cents", "nominal_close_cents",
                 "signal_scale", "execution_scale", "signal_source_sha256", "execution_source_sha256",
                 "price_attribution_status")
ATTR_COLUMNS = ("nominal_move_bp", "mode_move_bp", "rounding_bp", "conditional_move_bp", "relative_limit_bp",
                "limit_gap_bp", "ticks_below_limit", "scale_ratio", "nominal_below_relative_limit",
                "unrounded_below_relative_limit")


def market_key(row):
    return tuple(row[name] for name in KEY_COLUMNS)


def ratio_bp(numerator, denominator):
    return str(Fraction(10_000 * numerator, denominator)) if denominator else None


def blocked_rows(orders, published):
    selected = index((row for row in orders if row["required_exit"] and not row["filled"]), ORDER_COLUMNS, "отказы")
    expected = index(published, ORDER_COLUMNS, "exits.csv")
    require(selected.keys() == expected.keys(), "Ключи обязательных отказов расходятся с exits.csv")
    rows = []
    for key, raw in selected.items():
        saved = expected[key]
        mark, close, limit = (raw[name] for name in ("mark_cents", "close_cents", "limit_cents"))
        holding = CENT_MICRO * raw["shares"] * close
        decline = Fraction(10_000 * (mark - close), mark)
        gap = Fraction(10_000 * (limit - close), mark)
        matches = all(raw[name] == int(saved[name]) for name in ("shares", "mark_cents", "close_cents", "limit_cents"))
        require(matches and holding == int(saved["holding_at_close_micro"]) and decline == Fraction(saved["decline_bp"])
                and gap == Fraction(saved["gap_below_limit_bp_of_mark"]) and gap > 0,
                f"Цены или количество расходятся с exits.csv {key}")
        decomposition: dict[str, Any]
        if raw["price_attribution_status"] == "OK":
            decomposition = attribute(raw)
        else:
            decomposition = {**dict.fromkeys(ATTR_COLUMNS), "conditional_move_bp": str(-decline),
                             "relative_limit_bp": ratio_bp(limit - mark, mark), "limit_gap_bp": str(gap),
                             "ticks_below_limit": limit - close}
        rows.append({**{name: raw[name] for name in (*ORDER_COLUMNS, "shares", *PRICE_COLUMNS)},
                     "fee_micro": raw["fee_micro"], "gross_micro": raw["gross_micro"], **decomposition})
    return rows


def unique_blocks(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[market_key(row)].append(row)
    market = []
    for key, matches in sorted(groups.items()):
        # Неполную запись нельзя дополнять ценой из соседней политики
        head = next((row for row in matches if row["price_attribution_status"] == "UNKNOWN"), matches[0])
        conserved = (*PRICE_COLUMNS, *ATTR_COLUMNS)
        comparable = (name for name in conserved if name != "price_attribution_status")
        require(all(len({row[name] for row in matches if row[name] is not None}) <= 1 for name in comparable),
                f"Ценовые сведения различаются у политик с ключом {key}")
        models = [model for model in MODELS if any(row["model"] == model for row in matches)]
        market.append({**{name: head[name] for name in (*KEY_COLUMNS, *conserved)},
                       "models": " ".join(models), "policy_rows": len(matches)})
    return market


def order_categories(orders):
    fills, rejected = [row for row in orders if row["filled"]], [row for row in orders if not row["filled"]]
    return {
        "submitted": orders, "filled": fills, "rejected": rejected,
        "required_refused": [row for row in rejected if row["required_exit"]],
        "ordinary_refused": [row for row in rejected if not row["required_exit"]],
        "required_filled": [row for row in fills if row["required_exit"]],
        "ordinary_filled": [row for row in fills if not row["required_exit"]],
    }


def category_counts(orders, paths):
    stopped = {(row["regime"], row["model"]) for row in paths if row["status"] == "REQUIRED_EXIT"}
    groups = {"all": orders, "stopped": [row for row in orders if (row["regime"], row["model"]) in stopped],
              "complete": [row for row in orders if (row["regime"], row["model"]) not in stopped]}
    return [{"scope": scope, "category": category, "policy_rows": len(rows),
             "market_keys": len({market_key(row) for row in rows})}
            for scope, selected in groups.items() for category, rows in order_categories(selected).items()]


def side_costs(orders, paths):
    by_path_side = defaultdict(list)
    for row in orders:
        by_path_side[row["regime"], row["model"], row["side"]].append(row)
    result = []
    for path in paths:
        for side in ("buy", "sell"):
            rows = by_path_side[path["regime"], path["model"], side]
            fills = [row for row in rows if row["filled"]]
            gross, base, drift, fee = (sum(row[field] for row in fills)
                                       for field in ("gross_micro", "base_micro", "drift_micro", "fee_micro"))
            result.append({**path, "side": side, "submitted": len(rows), "fills": len(fills),
                           "rejected": len(rows) - len(fills),
                           "adverse": sum(row["drift_micro"] > 0 for row in fills),
                           "favourable": sum(row["drift_micro"] < 0 for row in fills),
                           "at_mark": sum(row["drift_micro"] == 0 for row in fills),
                           "gross_micro": gross, "base_micro": base, "drift_micro": drift, "fee_micro": fee,
                           "cost_micro": drift + fee, "drift_bp_of_signal_base": ratio_bp(drift, base),
                           "drift_bp_of_start": ratio_bp(drift, START_MICRO), "fee_bp_of_turnover": ratio_bp(fee, gross),
                           "fee_bp_of_start": ratio_bp(fee, START_MICRO),
                           "cost_bp_of_start": ratio_bp(drift + fee, START_MICRO)})
    return result


def exit_summary(unique):
    known = [row for row in unique if row["price_attribution_status"] == "OK"]
    by_min_gap = min(unique, key=lambda row: Fraction(row["limit_gap_bp"]))
    by_max_gap = max(unique, key=lambda row: Fraction(row["limit_gap_bp"]))
    return {
        "known_price_attribution_keys": len(known), "unknown_price_attribution_keys": len(unique) - len(known),
        "nominal_below_relative_limit_keys": sum(row["nominal_below_relative_limit"] for row in known),
        "only_after_scale_below_relative_limit_keys": sum(not row["nominal_below_relative_limit"] and
                                                         row["unrounded_below_relative_limit"] for row in known),
        "rounding_changed_limit_side_keys": sum(not row["unrounded_below_relative_limit"] for row in known),
        "scale_deepened_decline_keys": sum(Fraction(row["mode_move_bp"]) < 0 for row in known),
        "scale_softened_decline_keys": sum(Fraction(row["mode_move_bp"]) > 0 for row in known),
        "max_abs_rounding_bp": str(max(abs(Fraction(row["rounding_bp"])) for row in known)) if known else None,
        "min_gap_key": dict(zip(KEY_COLUMNS, market_key(by_min_gap))),
        "min_gap_bp": by_min_gap["limit_gap_bp"], "max_gap_key": dict(zip(KEY_COLUMNS, market_key(by_max_gap))),
        "max_gap_bp": by_max_gap["limit_gap_bp"], "min_gap_ticks": min(row["ticks_below_limit"] for row in unique),
        "max_gap_ticks": max(row["ticks_below_limit"] for row in unique),
    }


def analyze(repo):
    data, hashes = input_bytes(repo)
    calendar = [(row["signal"], row["date"]) for row in csv_rows(data[CALENDAR])]
    require(len(calendar) == 252 and [day for _, day in calendar] == sorted({day for _, day in calendar}),
            "Календарь не содержит 252 последовательных перехода")
    year_paths = index((row for row in csv_rows(data[f"{M04}/paths.csv"]) if row["stage"] == "year"),
                       ("regime", "model"), "годовые пути")
    require(year_paths.keys() == set(PATH_KEYS), "Не совпадает состав годовых путей")
    orders, paths = [], []
    for key, source in PATH_FILES.items():
        rows, path = read_path(data[source], *key, year_paths[key], calendar)
        orders.extend(rows)
        paths.append(path)
    blocked = blocked_rows(orders, csv_rows(data[f"{M04}/exits.csv"]))
    unique = unique_blocks(blocked)
    categories = category_counts(orders, paths)
    costs = side_costs(orders, paths)
    risks = json.loads(data[f"{RECORD}/risk.json"])["books"]
    totals = json.loads(data[f"{RECORD}/totals.json"])["usage"]
    complete_paths = sum(path["status"] == "COMPLETE" for path in paths)
    summary = {
        "base_sha": BASE_SHA, "inputs_sha256": hashes, "data_scope": "US_M04_SAVED_CONDITIONAL",
        "period_start": calendar[0][0], "period_end": calendar[-1][1], "start_micro": START_MICRO,
        "fee_bp": FEE_BP, "year_paths": len(paths), "complete_paths": complete_paths,
        "stopped_paths": len(paths) - complete_paths, "paths": paths, "market_key_columns": list(KEY_COLUMNS),
        "saved_commands": sum(group["reserved"] for group in totals.values()),
        "new_attempt": "STOP", "annual_risk": "UNKNOWN", "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN",
        "depth": "UNKNOWN", "opportunity_cost_of_refusal": "UNKNOWN", "blocked_prices": exit_summary(unique),
        "counts": categories,
        "risk_from_saved_record": {name: {field: risks[name][field] for field in ("missing_mass", "var95_micro", "es95_micro")}
                                   for name in MODELS},
    }
    return summary, {"blocked_orders.csv": blocked, "blocked_market_keys.csv": unique,
                     "order_counts.csv": categories, "cost_by_path_side.csv": costs}


def dump_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(repo, target):
    from section import render

    summary, tables = analyze(repo)
    graph_rows = [row for row in tables["blocked_market_keys.csv"] if row["price_attribution_status"] == "OK"]
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        dump_csv(target / name, rows)
    text = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True)
    (target / "summary.json").write_text(text + "\n", encoding="utf-8")
    (target / "price_attribution.svg").write_text(price_chart(graph_rows), encoding="utf-8")
    (target / "section.md").write_text(render(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
