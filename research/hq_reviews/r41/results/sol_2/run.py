"""Прием действий FE и сверка денежных изменений на замороженном срезе"""

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r34.results.sol_2 import inputs


HERE = Path(__file__).resolve().parent
NOTICES = inputs.HQ / "r40/results/terra_b/output/notices.csv"
BOUNDARY = inputs.HQ / "r40/results/sol_2/output/boundary.csv"
CASH = inputs.HQ / "r41/inputs/cash.csv"
MODELS = inputs.MODELS
MODES = ("STRICT", "KEEP", "PLAN_CLOSE")
UNKNOWN = "UNKNOWN"
STOP = "STOP"
CONDITIONAL = "CONDITIONAL"
IDENTITY_FIELDS = ("security_id", "origin", "planned_date", "session", "account_sha256", "queue_sha256")
DELTA_FIELDS = ("claim_delta_close_usd", "credit_close_usd", "available_today_usd", "available_next_usd")
ACTION_FIELDS = ("model", "mode", *IDENTITY_FIELDS, "status", "claim_usd", *DELTA_FIELDS)
OUTPUT_FIELDS = (
    "model", "mode", "status", "claim_usd", "cash_before_usd", "reserve_usd", "unused_usd",
    "claim_delta_close_usd", "credit_close_usd", "nav_delta_usd", "cash_after_close_usd",
    "available_after_reserve_today_usd", "available_after_reserve_next_usd",
    "actual_credit", "actual_available", "submission",
)
KEYS = tuple((model, mode) for mode in MODES for model in MODELS)


class Refusal(ValueError):
    def __init__(self, reason, status=STOP):
        super().__init__(reason)
        self.status = status


def _require(ok, reason):
    if not ok:
        raise Refusal(reason)


def _amount(raw):
    _require(isinstance(raw, str) and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", raw), "invalid_decimal")
    return ledger.money(raw)


def _pins():
    return json.loads((HERE / "input_pins.json").read_bytes())


def _read(root, name):
    key = Path(name).as_posix()
    path = root / key
    if not path.is_file():
        raise Refusal(f"input_missing: {key}", UNKNOWN)
    raw = path.read_bytes()
    _require(not path.is_symlink() and inputs.digest(raw) == _pins()["files"][key], f"input_hash: {key}")
    return raw


def verify_inputs(root):
    for name in _pins()["files"]:
        _read(root, name)


def _index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        _require(all(key) and key not in result, f"duplicate_or_empty_key: {label}")
        result[key] = row
    return result


@dataclass(frozen=True)
class Book:
    notice: dict
    claim: Fraction
    cash: Fraction
    reserve: Fraction
    unused: Fraction


@dataclass(frozen=True)
class Movement:
    right: Fraction
    credit: Fraction
    today: Fraction
    next_open: Fraction


def _sources(root):
    notices = _index(inputs.csv_rows(_read(root, NOTICES)), ("model",), "notices")
    bounds = _index(inputs.csv_rows(_read(root, BOUNDARY)), ("model",), "boundary")
    states = _index(inputs.csv_rows(_read(root, CASH)), ("model", "mode"), "cash")
    _require(notices.keys() == bounds.keys() == {(model,) for model in MODELS} and states.keys() == set(KEYS),
             "source_coverage")

    books = {}
    for model in MODELS:
        notice, bound = notices[model,], bounds[model,]
        _require((notice["security_id"], notice["origin"], notice["planned_date"], notice["session"])
                 == ("CUSIP.337932107", "2020-02-06", "2020-03-01", "2020-03-02")
                 and (bound["signal"], bound["session"], bound["transition"], bound["submission"])
                 == (inputs.SIGNAL, notice["session"], STOP, STOP), f"source_boundary: {model}")
        for key in ("account_sha256", "queue_sha256"):
            _require(re.fullmatch(r"[a-f0-9]{64}", notice[key]) and notice[key] == bound[key],
                     f"source_version: {model} {key}")
        _require(all(notice[key] == bound[key] == UNKNOWN for key in ("actual_credit", "actual_available")),
                 f"source_actual_status: {model}")
        claim = _amount(notice["claim_usd"])
        cash, reserve, unused = (_amount(bound[key]) for key in ("cash_before_usd", "reserve_usd", "unused_usd"))
        _require(min(claim, reserve, unused) >= 0 and cash - reserve == unused, f"source_reserve: {model}")
        books[model] = Book(notice, claim, cash, reserve, unused)

        for mode in MODES:
            state = states[model, mode]
            _require((_amount(state["reserve_usd"]), _amount(state["unused_usd"]), state["nonzero"], state["submission"])
                     == (reserve, unused, bound["nonzero"], STOP), f"cash_boundary: {model} {mode}")
            status, today, next_open = (state[field] for field in ("status", "delta_today_usd", "delta_next_usd"))
            if mode == "STRICT":
                _require((status, today, next_open) == (STOP, UNKNOWN, UNKNOWN), f"strict_cash: {model}")
            else:
                release = claim if mode == "PLAN_CLOSE" else ledger.ZERO
                _require(status == CONDITIONAL and (_amount(today), _amount(next_open)) == (ledger.ZERO, release),
                         f"conditional_cash: {model} {mode}")
    return books, states


def build_actions(root):
    """Собрать вход для собственного повтора по проверенным таблицам R40 и R41"""
    books, states = _sources(Path(root))
    result = []
    for model, mode in KEYS:
        book, state = books[model], states[model, mode]
        credit = UNKNOWN if mode == "STRICT" else state["delta_next_usd"]
        delta = UNKNOWN if mode == "STRICT" else ledger.text(-_amount(credit))
        result.append(dict(
            model=model, mode=mode, **{key: book.notice[key] for key in IDENTITY_FIELDS},
            status=state["status"], claim_usd=book.notice["claim_usd"],
            claim_delta_close_usd=delta, credit_close_usd=credit,
            available_today_usd=state["delta_today_usd"], available_next_usd=state["delta_next_usd"],
        ))
    return result


def _validate(rows, books, states):
    _require(isinstance(rows, list), "actions_shape")
    for row in rows:
        _require(isinstance(row, dict) and row.keys() == set(ACTION_FIELDS)
                 and all(isinstance(value, str) for value in row.values()), "action_fields")
    actions = _index(rows, ("model", "mode"), "actions")
    _require(actions.keys() == set(KEYS), "action_coverage")
    result = {}
    for model, mode in KEYS:
        key = model, mode
        row, state, book = actions[key], states[key], books[model]
        if any(row[field] != book.notice[field] for field in ("account_sha256", "queue_sha256")):
            raise Refusal(f"action_version: {model} {mode}")
        _require(all(row[field] == book.notice[field] for field in IDENTITY_FIELDS[:-2]), f"action_right_key: {model} {mode}")
        _require(_amount(row["claim_usd"]) == book.claim and row["status"] == state["status"], f"action_claim_or_status: {model} {mode}")
        if mode == "STRICT":
            _require(all(row[field] == UNKNOWN for field in DELTA_FIELDS), f"strict_action: {model}")
            result[key] = None
            continue
        moved = Movement(*(_amount(row[field]) for field in DELTA_FIELDS))
        planned = book.claim if mode == "PLAN_CLOSE" else ledger.ZERO
        expected = Movement(-planned, planned, _amount(state["delta_today_usd"]), _amount(state["delta_next_usd"]))
        _require(moved == expected, f"action_amounts: {model} {mode}")
        result[key] = moved
    return result


def _ledger_row(model, mode, book, moved):
    row = dict(
        model=model, mode=mode, status=STOP if moved is None else CONDITIONAL, claim_usd=ledger.text(book.claim),
        cash_before_usd=ledger.text(book.cash), reserve_usd=ledger.text(book.reserve), unused_usd=ledger.text(book.unused),
        actual_credit=book.notice["actual_credit"], actual_available=book.notice["actual_available"], submission=STOP,
    )
    after = dict.fromkeys((
        "claim_delta_close_usd", "credit_close_usd", "nav_delta_usd", "cash_after_close_usd",
        "available_after_reserve_today_usd", "available_after_reserve_next_usd",
    ), UNKNOWN)
    if moved is not None:
        nav = moved.right + moved.credit
        today = book.unused + moved.today
        next_open = book.unused + moved.next_open
        cash_close = book.cash + moved.credit
        _require(nav == 0 and today == book.unused and next_open == cash_close - book.reserve,
                 f"ledger_conservation: {model} {mode}")
        after.update(
            claim_delta_close_usd=ledger.text(moved.right), credit_close_usd=ledger.text(moved.credit),
            nav_delta_usd=ledger.text(nav), cash_after_close_usd=ledger.text(cash_close),
            available_after_reserve_today_usd=ledger.text(today), available_after_reserve_next_usd=ledger.text(next_open),
        )
    row.update(after)
    return {field: row[field] for field in OUTPUT_FIELDS}


def apply_actions(root, rows):
    """Проверить все девять действий перед расчетом на замороженных остатках"""
    books, states = _sources(Path(root))
    validated = _validate(rows, books, states)
    return [_ledger_row(model, mode, books[model], validated[model, mode]) for model, mode in KEYS]


def run(root, output):
    verify_inputs(root)
    result = apply_actions(root, build_actions(root))
    output.mkdir(parents=True)
    table = output / "ledger.csv"
    with table.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
    (output / "output.sha256").write_text(f"{inputs.digest(table.read_bytes())}  ledger.csv\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = run(args.root.resolve(), args.output.resolve())
    print(f"PASS: {len(rows)} строк, NAV в условных режимах сохранен, подача STOP")
