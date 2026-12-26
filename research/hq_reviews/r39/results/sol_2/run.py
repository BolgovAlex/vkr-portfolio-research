"""Условная перекладка требования FE в модельную кассу на отдельной копии"""

import argparse
import csv
from dataclasses import dataclass, replace
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r34.results.sol_2 import fe, inputs


HERE = Path(__file__).resolve().parent
BETWEEN = inputs.HQ / "r37/inputs/between.csv"
MODES = ("STRICT", "KEEP", "PLAN_CLOSE")
UNKNOWN = "UNKNOWN"
SCHEDULE_FIELDS = {
    "model", "security_id", "origin", "planned_date", "session", "claim_usd", "actual_credit", "actual_available",
}
AFTER_FIELDS = (
    "rights_after_usd", "cash_after_usd", "spendable_delta_today_usd", "spendable_delta_next_usd", "nav_delta_usd",
)
FIELDS = (
    "model", "mode", "status", "claim_usd", "rights_before_usd", "rights_after_usd",
    "cash_before_usd", "cash_after_usd", "spendable_delta_today_usd", "spendable_delta_next_usd", "nav_delta_usd",
)


class Refusal(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.status = status


def _require(condition, reason):
    if not condition:
        raise Refusal(reason)


def _amount(raw):
    if raw == UNKNOWN:
        raise Refusal("claim_amount_unknown", UNKNOWN)
    _require(isinstance(raw, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw), "invalid_claim_amount")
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


def _calendar_row(root):
    rows = inputs.csv_rows(_read(root, BETWEEN))
    matches = [row for row in rows if row["security_id"] == fe.FE and row["symbol"] == "FE"]
    _require(len(matches) == 1, "calendar_fe_key")
    row, = matches
    _require((row["previous_session"], row["next_session"], row["account_credit"], row["cash_available"])
             == (inputs.SIGNAL, fe.NEXT, UNKNOWN, UNKNOWN)
             and row["origin"] <= row["previous_session"] < row["planned_date"] < row["next_session"],
             "calendar_fe_dates_or_actual_status")
    return row


def build_schedule(root):
    """Подготовить контроль на трех книгах с помощью закрепленной строки FE"""
    anchor = _calendar_row(Path(root))
    return [
        dict(model=model, security_id=anchor["security_id"], origin=anchor["origin"], planned_date=anchor["planned_date"],
             session=anchor["next_session"], claim_usd=anchor[model], actual_credit=anchor["account_credit"],
             actual_available=anchor["cash_available"])
        for model in inputs.MODELS
    ]


def _schedule(schedule, anchor):
    _require(isinstance(schedule, list), "schedule_shape")
    result = {}
    for row in schedule:
        _require(isinstance(row, dict) and row.keys() == SCHEDULE_FIELDS
                 and all(isinstance(value, str) for value in row.values()), "schedule_fields")
        model = row["model"]
        _require(model in inputs.MODELS, "schedule_model")
        _require(model not in result, "duplicate_schedule_key")
        _require((row["security_id"], row["origin"]) == (anchor["security_id"], anchor["origin"]), "schedule_right_key")
        _require((row["planned_date"], row["session"]) == (anchor["planned_date"], anchor["next_session"]),
                 "schedule_dates")
        _require((row["actual_credit"], row["actual_available"]) == (UNKNOWN, UNKNOWN), "schedule_actual_status")
        claim = _amount(row["claim_usd"])
        _require(claim == _amount(anchor[model]), "schedule_amount_mismatch")
        result[model] = claim
    _require(result.keys() == set(inputs.MODELS), "missing_schedule_key")
    return result


@dataclass(frozen=True)
class Balances:
    cash: Fraction
    rights: tuple[ledger.Right, ...]
    closed_keys: frozenset[tuple[str, str]]
    next_open_delta: Fraction = ledger.ZERO

    @property
    def rights_total(self):
        return sum((right.amount for right in self.rights), ledger.ZERO)


def _opening(root, model, anchor):
    state = ledger.restore(json.loads(_read(root, inputs.R34 / f"{model}.account.json")), None)
    queue = json.loads(_read(root, inputs.R34 / f"{model}.queue.json"))
    _require(state.model == model, "snapshot_model")
    calendar = ledger.Calendar((anchor["previous_session"], anchor["next_session"]), {})
    gate = fe.inspect_due(state, queue, calendar)
    _require((gate["origin"], gate["planned_date"], gate["live_status"], _amount(gate["right_usd"]))
             == (anchor["origin"], anchor["planned_date"], "STOP", _amount(anchor[model])), "fe_binding")

    body = queue["ledger_state"]
    _require((queue["scope"], body["last_closed_date"], body["rights_complete"]) == ("ARCHIVE", inputs.SIGNAL, True),
             "queue_checkpoint")
    opens, paid = {}, set()
    for row in body["rights"]:
        key = row["security_id"], row["origin"]
        _require(row["model"] == model and key not in opens and key not in paid, "queue_right_key")
        if row["status"] == "OPEN":
            opens[key] = ledger.Right(*key, row["scheduled_date"], _amount(row["amount_usd"]))
        else:
            _require(row["status"] == "PAID_CONDITIONAL", "queue_right_status")
            paid.add(key)
    _require(opens == {right.key: right for right in state.rights}
             and paid == set(state.paid_rights), "queue_account_mismatch")
    return Balances(state.cash, state.rights, frozenset(state.paid_rights))


def _conditional(before, key, claim, mode):
    _require(mode in ("KEEP", "PLAN_CLOSE"), "conditional_mode")
    _require(key not in before.closed_keys, "repeated_claim_close")
    matches = [right for right in before.rights if right.key == key]
    _require(len(matches) == 1 and matches[0].amount == claim, "missing_or_wrong_open_claim")
    if mode == "KEEP":
        return replace(before)
    return replace(
        before, cash=before.cash + claim, rights=tuple(right for right in before.rights if right.key != key),
        closed_keys=before.closed_keys | {key}, next_open_delta=before.next_open_delta + claim,
    )


def bridge(root, schedule, mode):
    """Принять три строки FE и вернуть состояния STOP или условные изменения"""
    _require(mode in MODES, "bridge_mode")
    root = Path(root)
    anchor = _calendar_row(root)
    claims = _schedule(schedule, anchor)
    key = anchor["security_id"], anchor["origin"]
    rows = []
    for model in inputs.MODELS:
        before = _opening(root, model, anchor)
        claim = claims[model]
        common = dict(
            model=model, mode=mode, status="STOP" if mode == "STRICT" else "CONDITIONAL",
            claim_usd=ledger.text(claim), rights_before_usd=ledger.text(before.rights_total),
            cash_before_usd=ledger.text(before.cash),
        )
        if mode == "STRICT":
            rows.append(common | dict.fromkeys(AFTER_FIELDS, UNKNOWN))
            continue
        after = _conditional(before, key, claim, mode)
        nav_delta = after.cash - before.cash + after.rights_total - before.rights_total
        remaining_before = tuple(right for right in before.rights if right.key != key)
        remaining_after = tuple(right for right in after.rights if right.key != key)
        _require(nav_delta == 0 and remaining_before == remaining_after, "claim_conservation")
        rows.append(common | dict(
            rights_after_usd=ledger.text(after.rights_total), cash_after_usd=ledger.text(after.cash),
            spendable_delta_today_usd="0", spendable_delta_next_usd=ledger.text(after.next_open_delta),
            nav_delta_usd=ledger.text(nav_delta),
        ))
    return [{field: row[field] for field in FIELDS} for row in rows]


def run(root, output):
    verify_inputs(root)
    schedule = build_schedule(root)
    result = [row for mode in MODES for row in bridge(root, schedule, mode)]
    output.mkdir(parents=True)
    table = output / "bridge.csv"
    with table.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
    (output / "output.sha256").write_text(f"{inputs.digest(table.read_bytes())}  bridge.csv\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = run(args.root.resolve(), args.output.resolve())
    print(f"PASS: {len(rows)} строк, STRICT STOP, условные KEEP и PLAN_CLOSE")
