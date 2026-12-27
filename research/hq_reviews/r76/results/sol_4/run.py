"""Воспроизводит расчеты R76 Sol 4 на закрепленном календаре и вымышленных ценах"""

import argparse
import csv
import io
import json
import sys
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from itertools import product
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import BP, FEE_BP, FIRST_SESSIONS, START_MICRO, process


BASE_SHA = "ceceda5ab2e20e6132dc6ae6d36cf548f5961aba"
CALENDAR = "research/hq_reviews/r71/layout/sessions.csv"
INPUTS_SHA256 = {
    CALENDAR: "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b",
    "research/hq_reviews/r74/M04_PROTOCOL.md": "5b692dd8496d69ec7d3a5e150de7cdc971a674f0bc5f72f815e5f6d2852f63b1",
    "research/hq_reviews/r74/M04_PREPARATION.md": "ac2c6c7f65bf4203f0cfa066f6fb3b6f608a55df0148f74f10587a8ce72cbd56",
    "research/hq_reviews/r76/CONTRACT.md": "68ea82e738598abf3b74c0f7842ea286f30b3cc26c545111cabc4e85d92e54c3",
    "research/hq_reviews/r76/HQ_REVIEW_R76.md": "83747f7175a85dac199be5e776ffaadea6f41eb84a07e651277c1bbe0cafa3a6",
    "research/hq_reviews/r76/role.sha256": "53872455ad20d34abc923d92f0bbc54c92c373befa063ceec41e5aa1f166e079",
}
FIRST_SIGNAL = "2019-12-31"
CHEAP_MARK, COSTLY_MARK = 200, 20_000
CHEAP_SHARES = 10
CHEAP_MOVES = (2, 5, 8, 10)
COSTLY_MOVES = (-40, -20, -10, 0, 10)
COSTLY_SHARES = (1, 5, 10)


def verify_inputs(repo):
    for path, digest in INPUTS_SHA256.items():
        if sha256((repo / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Неверная версия {path}")
    calendar = list(csv.DictReader(io.StringIO((repo / CALENDAR).read_text(encoding="utf-8"))))
    first_sessions = {}
    dates = []
    for row in calendar:
        dates.append(row["date"])
        first_sessions.setdefault(row["signal"], row["date"])
    if len(dates) != 252 or dates != sorted(set(dates)) or first_sessions != FIRST_SESSIONS:
        raise ValueError("Встроенные даты первых сессий расходятся с календарем R71")
    return len(dates)


def quote(security, change, filled, mark, price, limit, *, signal=FIRST_SIGNAL):
    return {"signal": signal, "date": FIRST_SESSIONS[signal], "security_id": security,
            "change": change, "filled": filled, "mark_cents": mark, "price_cents": price,
            "limit_cents": limit, "fee_micro": FEE_BP * abs(filled) * price}


def request_for(rows, *, complete=True):
    return {"op": "execution_cost", "model": "H", "regime": "0", "complete": complete, "rows": rows}


def example_rows():
    return [
        quote("SYNTHETIC_01", 10, 10, CHEAP_MARK, 208, 210),
        quote("SYNTHETIC_02", 10, 10, COSTLY_MARK, 19_980, 21_000),
        quote("SYNTHETIC_03", -15, -15, 203, 193, 193, signal="2020-06-30"),
        quote("SYNTHETIC_04", -4, 0, 500, 474, 475, signal="2020-06-30"),
        quote("SYNTHETIC_05", 2, 0, 1000, 1051, 1050, signal="2020-11-30"),
    ]


def status_examples(rows):
    wrong_date = dict(rows[0], date="2020-01-03")
    no_price = dict(rows[0], price_cents=None)
    wrong_fee = dict(rows[-1], fee_micro=1)
    wrong_fill = dict(rows[2], filled=0, fee_micro=0)
    cases = {
        "empty_complete": (request_for([]), "OK"),
        "only_refusals": (request_for(deepcopy(rows[-2:])), "OK"),
        "unattested": (request_for(deepcopy(rows[:1]), complete=False), "UNKNOWN"),
        "missing_price": (request_for([no_price]), "UNKNOWN"),
        "duplicate_key": (request_for([rows[0], deepcopy(rows[0])]), "STOP"),
        "second_session": (request_for([wrong_date]), "STOP"),
        "fee_on_refusal": (request_for([wrong_fee]), "STOP"),
        "refusal_at_sell_limit": (request_for([wrong_fill]), "STOP"),
    }
    result = {}
    for name, (request, expected) in cases.items():
        response = process(request)
        if response["status"] != expected:
            raise RuntimeError(f"В примере {name} ожидался {expected}, получен {response}")
        result[name] = {"request": request, "response": response}
    return result


def price_weight_grid():
    rows = []
    for cheap_move, costly_move, shares in product(CHEAP_MOVES, COSTLY_MOVES, COSTLY_SHARES):
        quotes = [
            quote("SYNTHETIC_01", CHEAP_SHARES, CHEAP_SHARES, CHEAP_MARK, CHEAP_MARK + cheap_move, 210),
            quote("SYNTHETIC_02", shares, shares, COSTLY_MARK, COSTLY_MARK + costly_move, 21_000),
        ]
        result = process(request_for(quotes))
        if result["status"] != "OK":
            raise RuntimeError(f"Строка вымышленной сетки не принята {result}")
        cheap_bp = Fraction(BP * cheap_move, CHEAP_MARK)
        costly_bp = Fraction(BP * costly_move, COSTLY_MARK)
        row_mean = (cheap_bp + costly_bp) / 2
        cents_mean = Fraction(cheap_move + costly_move, 2)
        weighted = Fraction(result["drift_bp"])
        rows.append({
            "cheap_price_move_cents": cheap_move, "costly_price_move_cents": costly_move,
            "cheap_shares": CHEAP_SHARES, "costly_shares": shares,
            "cheap_drift_bp": str(cheap_bp), "costly_drift_bp": str(costly_bp),
            "row_mean_bp": str(row_mean), "row_mean_cents": str(cents_mean),
            "base_micro": result["base_micro"], "drift_micro": result["drift_micro"],
            "weighted_drift_bp": result["drift_bp"], "fee_micro": result["fee_micro"], "cost_bp": result["cost_bp"],
            "opposite_sign_vs_row_bp": weighted * row_mean < 0,
            "opposite_sign_vs_row_cents": weighted * cents_mean < 0,
        })
    return rows


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True) + "\n",
                    encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(repo, target):
    from section import render
    from shock import shock_analysis

    session_count = verify_inputs(repo)
    records = example_rows()
    request = request_for(records)
    response = process(request)
    if response["status"] != "OK":
        raise RuntimeError(f"Основной вымышленный пример не принят {response}")
    cases = status_examples(records)
    grid = price_weight_grid()
    grid_summary = {"cases": len(grid), "cheap_mark_cents": CHEAP_MARK, "costly_mark_cents": COSTLY_MARK,
                    "cheap_moves_cents": list(CHEAP_MOVES), "costly_moves_cents": list(COSTLY_MOVES),
                    "cheap_shares": CHEAP_SHARES, "costly_shares": list(COSTLY_SHARES),
                    "opposite_sign_vs_row_bp": sum(row["opposite_sign_vs_row_bp"] for row in grid),
                    "opposite_sign_vs_row_cents": sum(row["opposite_sign_vs_row_cents"] for row in grid)}
    shocks = shock_analysis()
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "example.json", {"request": request, "response": response})
    write_json(target / "status_examples.json", cases)
    write_json(target / "summary.json", {
        "base_sha": BASE_SHA, "inputs_sha256": INPUTS_SHA256, "scope": "SYNTHETIC_ONLY",
        "first_sessions": dict(FIRST_SESSIONS), "calendar_transitions": session_count,
        "strict": "STOP", "annual_slots": "NOT_GRANTED", "fee_bp": FEE_BP, "start_micro": START_MICRO,
        "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN", "market_depth": "UNKNOWN",
        "signal_move_grid": grid_summary, "shocks": shocks["summary"],
        "status_examples": {name: case["response"]["status"] for name, case in cases.items()},
    })
    for filename, rows in {"price_weight_grid.csv": grid, **shocks["rows"]}.items():
        write_csv(target / filename, rows)
    (target / "section.md").write_text(render(response, grid, grid_summary, shocks), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
