"""Статическая сетка исполнения Sol 4 и один искусственный пример"""

import argparse
import csv
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import (
    CENT_MICRO, FEE_BP, MODELS, MarketIssue, close_cents, limits_for_mark, mark_cents,
    process, require,
)
from gaps import gap_tables
from limits import limit_tables

BASE = "a244ab27e77a31bbaf8646dca5916e8eb1e9ed59"
R58 = "research/hq_reviews/r58"
R25 = "research/hq_reviews/r25"
R58_FILES = {
    f"{R58}/common.py": "c1fe1bca6fecf5816b4f28536af53cb2585dd28574a18fede959e90fceb39157",
    f"{R58}/inputs/manifest.csv": "ec22ba6bceea9f9174d11afbb9eb6addb9dae6d2272aaf5738a65ca1e0994862",
    f"{R58}/inputs/annual/windows.csv": "ced8d420bbaa60407f5deac464d934f31286723d4f6f69bd26c469dccbe424ba",
    f"{R58}/inputs/annual/H.json": "e8ec3d140f336953c97b69bcae2f724911017c8d1e7e72b7e5236dea5e89622b",
    f"{R58}/inputs/annual/B.json": "497867fcef4d0a5bb883db67d8476fa2cba5a07132681d62fbadd4f3b3363a6b",
    f"{R58}/inputs/annual/M.json": "8afca8bc5ce03a171804131a190a5c9de0fc0462c3242a08ff272e0285c5f878",
}
R25_FILES = {
    "windows": f"{R25}/inputs/windows.csv",
    "sessions": f"{R25}/inputs/sessions.csv",
    "universe": f"{R25}/inputs/universe.csv",
    "marks": f"{R25}/results/sol_1/output/marks.csv",
    "closes": f"{R25}/results/terra_a/closes.csv",
    "execution": f"{R25}/results/terra_a/execution.csv",
    "coverage": f"{R25}/results/terra_b/final/coverage.csv",
    "events": f"{R25}/results/terra_b/final/events.csv",
    "settlement": f"{R25}/results/terra_b/final/settlements.csv",
}
SHORT_FILLS = {model: f"{R25}/pilot/nominal/{model}/fills.csv" for model in MODELS}
DAILY_KEY = ("signal", "date", "security_id")
SIGNAL_KEY = ("signal", "security_id")


def hq_common(repo):
    for path, digest in R58_FILES.items():
        try:
            actual = sha256((repo / path).read_bytes()).hexdigest()
        except OSError as error:
            raise MarketIssue("UNKNOWN", path, "PINNED_FILE_MISSING") from error
        require(actual == digest, path, "HASH_MISMATCH")
    spec = importlib.util.spec_from_file_location("r58_hq_market_common", repo / f"{R58}/common.py")
    if spec is None or spec.loader is None:
        raise MarketIssue("STOP", f"{R58}/common.py", "IMPORT_UNAVAILABLE")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_tape(repo, shared):
    def read(name):
        return shared.read(repo / R25_FILES[name])

    grid = shared.calendar()
    universe = shared.index(read("universe"), *SIGNAL_KEY)
    marks = shared.index(read("marks"), *SIGNAL_KEY)
    closes = shared.index(read("closes"), *DAILY_KEY)
    execution = shared.index(read("execution"), *DAILY_KEY)
    coverage = shared.index(read("coverage"), *DAILY_KEY)
    settlement = shared.index(read("settlement"), "sale_date")
    events = defaultdict(list)
    for row in read("events"):
        events[tuple(row[field] for field in DAILY_KEY)].append(row)
    for key, mark in marks.items():
        signal, issue = key
        require(key in universe and mark["active"] == universe[key]["active"]
                and mark["next_session"] == grid[signal][0][0],
                f"marks/{signal}/{issue}", "SIGNAL_KEY_CONFLICT")
    return grid, universe, marks, closes, execution, coverage, events, settlement


def example_request(grid, marks, closes, execution, settlements):
    signal = "2020-03-31"
    session = grid[signal][0][0]
    stock = {"CUSIP.233331107": 4, "CUSIP.478160104": 2, "CUSIP.92343V104": 5}
    # Искусственные количества для трех заявок, четвертый выпуск только переоценивается
    changes = {"CUSIP.233331107": -4, "CUSIP.58933Y105": 3, "CUSIP.92343V104": -2}
    referenced = stock.keys() | changes.keys()
    signal_marks = {
        issue: mark_cents(marks.get((signal, issue)), f"marks/{signal}/{issue}")
        for issue in sorted(referenced)
    }
    orders = []
    reserve = 0
    for issue, change in sorted(changes.items()):
        buy, sell = limits_for_mark(signal_marks[issue])
        limit = buy if change > 0 else sell
        if change > 0:
            reserve += (CENT_MICRO + FEE_BP) * change * limit
        orders.append({
            "security_id": issue, "held": stock.get(issue, 0), "change": change, "limit_cents": limit,
            "required_exit": issue == "CUSIP.233331107",
        })
    return {
        "op": "close", "model": "H", "date": session, "signal": signal,
        "days": [day for dates, _ in grid.values() for day in dates],
        "account": {
            "model": "H", "date": signal, "cash_micro": reserve, "unsettled": [], "rights": [],
            "stock": stock, "marks_cents": {issue: signal_marks[issue] for issue in stock},
            "nav_micro": reserve + CENT_MICRO * sum(stock[issue] * signal_marks[issue] for issue in stock),
        },
        "orders": orders,
        "closes": [closes[signal, session, issue] for issue in sorted(referenced)],
        "execution": [execution[signal, session, issue] for issue in sorted(changes)],
        "settlement": [settlements[(session,)]],
    }


def check_hq_windows(repo, shared, grid, gap_windows):
    expected = shared.index(shared.read(repo / f"{R58}/inputs/annual/windows.csv"), "signal")
    require(set(expected) == {(signal,) for signal in grid}, "annual/windows", "WINDOW_KEY_CONFLICT")
    for row in gap_windows:
        signal = row["signal"]
        dates, ids = grid[signal]
        anchor = expected[(signal,)]
        found = (
            row["execution"], row["end"], row["sessions"], len(ids),
            row["active_daily_keys"] + row["old_daily_keys"], row["signal_mark_unknown"],
            row["active_close_unknown"] + row["old_close_unknown"], row["active_close_unknown"],
        )
        expected_values = tuple(anchor[name] for name in (
            "execution", "end", "sessions", "known", "keys", "mark_gaps", "close_gaps", "active_close_gaps",
        ))
        require(dates[0] == row["execution"] and tuple(map(str, found)) == expected_values,
                f"annual/windows/{signal}", "WINDOW_COVERAGE_CONFLICT")


def check_archived_fills(repo, shared, limit_rows):
    """Сверка опубликованных строк двух пакетов без переходов счета"""
    wanted = {"2019-12-31", "2020-01-31"}
    by_key = {(r["signal"], r["execution"], r["security_id"]): r for r in limit_rows if r["signal"] in wanted}
    checked = 0
    for model, path in SHORT_FILLS.items():
        rows = shared.index(shared.read(repo / path), "signal", "execution", "security_id")
        for key, row in rows.items():
            limit = by_key.get(key)
            issue = f"pilot/{model}/" + "/".join(key)
            if limit is None or row["model"] != model:
                raise MarketIssue("STOP", issue, "INVALID_ARCHIVED_FILL_KEY")
            quantity = int(row["archived_fill"])
            price = 100 * Fraction(row["fill_price_usd"])
            fee = 1_000_000 * Fraction(row["commission_usd"])
            side = "buy" if quantity > 0 else "sell"
            require(quantity != 0 and limit["execution_cents"] == price
                    and limit[f"{side}_status"] == "PASS" and fee == FEE_BP * abs(quantity) * price,
                    issue, "ARCHIVED_FILL_CONTROL_CONFLICT")
            checked += 1
    require(checked == 64, "pilot", "ARCHIVED_FILL_COUNT_CONFLICT")
    return checked


def check_march_marks(repo, closes):
    """Сверка отметок из опубликованных счетов на 31 марта"""
    signal, end = "2020-02-28", "2020-03-31"
    checked = {}
    for model in MODELS:
        path = repo / f"{R58}/inputs/annual/{model}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        marks = data["marks_cents"]
        require(data["date"] == end and data["model"] == model and marks.keys() == data["stock"].keys(),
                model, "MARCH_CONTROL_KEYS_CONFLICT")
        for issue, price in marks.items():
            key = signal, end, issue
            require(close_cents(closes.get(key), "/".join(key)) == price, "/".join(key), "MARCH_MARK_CONFLICT")
        checked[model] = len(marks)
    return checked


def input_versions(repo, shared):
    paths = {*R25_FILES.values(), *SHORT_FILLS.values()}
    manifest = shared.read(repo / f"{R58}/inputs/manifest.csv")
    wanted = {row["path"]: row["sha256"] for row in manifest if row["path"] in paths}
    require(set(wanted) == paths, "inputs/manifest", "R25_INPUT_NOT_PINNED")
    return [
        {"path": path, "sha256": digest}
        for path, digest in sorted({**wanted, **R58_FILES}.items())
    ]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, output):
    output.mkdir(parents=True, exist_ok=True)
    status = {
        "base_sha": BASE, "contract": "R58.1", "model": "PLAN_CLOSE",
        "year_start": "2019-12-31", "year_end": "2020-12-30",
        "annual_slots": "NOT_GRANTED", "annual_result": "UNKNOWN",
        "strict_2020_03_02": "STOP", "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN",
        "actual_cash_available": "UNKNOWN", "new_portfolio_decisions": 0, "new_trading_paths": 0,
    }
    try:
        shared = hq_common(repo)
        shared.pins("calendar", "marks", "close", "actions", "control")
        grid, universe, marks, closes, execution, coverage, events, settlements = load_tape(repo, shared)
        limits = limit_tables(grid, universe, marks, closes, execution)
        gaps = gap_tables(grid, universe, marks, closes, execution, coverage, events)
        check_hq_windows(repo, shared, grid, gaps["gaps_by_window.csv"])
        archived = check_archived_fills(repo, shared, limits["limits.csv"])
        march = check_march_marks(repo, closes)
        request = example_request(grid, marks, closes, execution, settlements)
        response = process(request)
        if response["status"] != "OK":
            first = response["issues"][0]
            raise MarketIssue(response["status"], first["key"], first["reason"])
        tables = {**limits, **gaps, "input_versions.csv": input_versions(repo, shared)}
    except MarketIssue as error:
        write_json(output / "status.json", {
            **status, "analysis": error.status, "issues": [{"key": error.key, "reason": error.reason}],
        })
        return 2
    except (OSError, KeyError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        write_json(output / "status.json", {
            **status, "analysis": "STOP", "issues": [{"key": "static_inputs", "reason": reason}],
        })
        return 2

    for name, rows in tables.items():
        write_csv(output / name, rows)
    write_json(output / "example.json", {"scope": "SYNTHETIC_ONLY", "request": request, "response": response})
    write_json(output / "status.json", {
        **status, "analysis": "OK", "windows": len(grid),
        "sessions": sum(len(dates) for dates, _ in grid.values()),
        "signal_issues": len(universe), "daily_price_keys": len(closes),
        "static_price_gaps": len(gaps["gaps.csv"]),
        "first_dependencies": gaps["first_dependencies.csv"],
        "archived_fills_checked": archived, "march_marks_checked": march,
        "example_fills": dict(sorted(Counter(
            "FILLED" if row["filled"] else "LIMIT_FAIL" for row in response["fills"]
        ).items())),
    })
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
