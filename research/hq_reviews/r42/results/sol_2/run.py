"""Прием полной очереди прав R42 для сверки денежного баланса."""

import argparse
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as money
from research.hq_reviews.r34.results.sol_2 import inputs
from research.hq_reviews.r41.results.sol_2 import run as r41


HERE = Path(__file__).resolve().parent
PRIOR = "research/hq_reviews/r34/results/terra_b/output/prior.csv"
ACTIONS = "research/hq_reviews/r41/results/sol_3/output/actions.csv"
POSTINGS = "research/hq_reviews/r41/results/sol_2/output/ledger.csv"
CASH = "research/hq_reviews/r42/inputs/cash.csv"

PAIR_FIELDS = ("model", "mode")
RIGHT_FIELDS = ("security_id", "origin", "planned_date")
VERSION_FIELDS = ("account_sha256", "queue_sha256")
CASH_FIELDS = ("credit_close_usd", "available_today_usd", "available_next_usd")
QUEUE_FIELDS = (
    *PAIR_FIELDS, *RIGHT_FIELDS, "amount_usd", *VERSION_FIELDS, "action", *CASH_FIELDS,
)
OUTPUT_FIELDS = (
    "model", "mode", "status", "rights_before_count", "rights_after_count",
    "rights_before_usd", "rights_after_usd", "cash_before_usd", "cash_after_close_usd",
    "reserve_usd", "unused_usd", "available_after_reserve_today_usd",
    "available_after_reserve_next_usd", "nav_delta_usd", "actual_credit",
    "actual_available", "submission",
)
FE_ACTION = {"STRICT": "STOP", "KEEP": "PRESERVE", "PLAN_CLOSE": "CLOSE"}
CASH_INPUT_FIELDS = {
    "status": "status",
    "claim_usd": "claim_usd",
    "unused_usd": "unused_usd",
    "available_today_usd": "available_after_reserve_today_usd",
    "available_next_usd": "available_after_reserve_next_usd",
    "nav_delta_usd": "nav_delta_usd",
    "actual_available": "actual_available",
    "submission": "submission",
}


@dataclass(frozen=True)
class Sources:
    prior: dict
    actions: dict
    postings: dict
    cash: dict


def _load(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    tables = {}
    for path, expected_hash in pins.items():
        raw = (root / path).read_bytes()
        if inputs.digest(raw) != expected_hash:
            raise ValueError(f"input_hash: {path}")
        if path in (PRIOR, ACTIONS, POSTINGS, CASH):
            tables[path] = inputs.csv_rows(raw)
    return Sources(
        r41._index(tables[PRIOR], ("model", *RIGHT_FIELDS), "prior"),
        r41._index(tables[ACTIONS], PAIR_FIELDS, "R41 actions"),
        r41._index(tables[POSTINGS], PAIR_FIELDS, "R41 ledger"),
        r41._index(tables[CASH], PAIR_FIELDS, "R42 cash"),
    )


def _right_key(row):
    return tuple(row[field] for field in RIGHT_FIELDS)


def _expected_queue(sources):
    expected = {}
    for model, mode in r41.KEYS:
        fe = sources.actions[model, mode]
        fe_key = _right_key(fe)
        fe_prior = sources.prior[(model, *fe_key)]
        if r41._amount(fe_prior["amount_usd"]) != r41._amount(fe["claim_usd"]):
            raise ValueError(f"FE claim differs from prior: {model} {mode}")
        for (owner, *right), prior in sources.prior.items():
            if owner != model:
                continue
            action = FE_ACTION[mode] if tuple(right) == fe_key else "PRESERVE"
            expected[model, mode, *right] = {
                "model": model,
                "mode": mode,
                **{field: prior[field] for field in RIGHT_FIELDS},
                "amount_usd": prior["amount_usd"],
                **{field: fe[field] for field in VERSION_FIELDS},
                "action": action,
                **{field: "0" if action == "PRESERVE" else fe[field] for field in CASH_FIELDS},
            }
    return expected


def _validate(rows, expected):
    snapshots = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("queue row must be a dict")
        snapshot = row.copy()
        if snapshot.keys() != set(QUEUE_FIELDS) or any(
            not isinstance(value, str) for value in snapshot.values()
        ):
            raise ValueError("invalid queue fields")
        snapshots.append(snapshot)

    queue = r41._index(snapshots, (*PAIR_FIELDS, *RIGHT_FIELDS), "R42 queue")
    if queue.keys() != expected.keys():
        raise ValueError(f"queue keys: missing={len(expected.keys() - queue.keys())}, "
                         f"extra={len(queue.keys() - expected.keys())}")

    groups = {key: [] for key in r41.KEYS}
    for key, row in queue.items():
        reference = expected[key]
        for field in (*VERSION_FIELDS, "action"):
            if row[field] != reference[field]:
                raise ValueError(f"queue {field}: {key}")
        for field in ("amount_usd", *CASH_FIELDS):
            value, target = row[field], reference[field]
            if target == r41.UNKNOWN:
                matches = value == target
            else:
                matches = r41._amount(value) == r41._amount(target)
            if not matches:
                raise ValueError(f"queue {field}: {key}")
        groups[key[:2]].append(row)
    return groups


def _sum_usd(rows, field):
    return sum(r41._amount(row[field]) for row in rows)


def _balance(sources, key, rows):
    model, mode = key
    reference = sources.postings[key]
    cash = sources.cash[key]
    prior_fe = sources.actions[key]
    book = r41.Book(
        notice=reference,
        claim=r41._amount(prior_fe["claim_usd"]),
        cash=r41._amount(reference["cash_before_usd"]),
        reserve=r41._amount(reference["reserve_usd"]),
        unused=r41._amount(cash["unused_usd"]),
    )
    if book.cash - book.reserve != book.unused:
        raise ValueError(f"cash before reserve: {key}")
    rights_before = _sum_usd(rows, "amount_usd")
    rights_after_count = rights_after_usd = r41.UNKNOWN
    moved = None
    if mode != "STRICT":
        kept = [row for row in rows if row["action"] == "PRESERVE"]
        rights_after = _sum_usd(kept, "amount_usd")
        rights_after_count, rights_after_usd = str(len(kept)), money.text(rights_after)
        moved = r41.Movement(
            right=rights_after - rights_before,
            credit=_sum_usd(rows, "credit_close_usd"),
            today=_sum_usd(rows, "available_today_usd"),
            next_open=_sum_usd(rows, "available_next_usd"),
        )

    posting = r41._ledger_row(model, mode, book, moved)
    if posting != reference or any(
        posting[field] != cash[cash_field] for cash_field, field in CASH_INPUT_FIELDS.items()
    ):
        raise ValueError(f"R41 ledger or R42 cash differs: {key}")

    posting.update(
        rights_before_count=str(len(rows)),
        rights_after_count=rights_after_count,
        rights_before_usd=money.text(rights_before),
        rights_after_usd=rights_after_usd,
    )
    return {field: posting[field] for field in OUTPUT_FIELDS}


def _apply(sources, rows, expected):
    groups = _validate(rows, expected)
    return [_balance(sources, key, groups[key]) for key in r41.KEYS]


def apply_queue(root: Path, rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Сверить весь пакет на исходной копии и вернуть девять строк балансов."""
    sources = _load(root)
    return _apply(sources, rows, _expected_queue(sources))


def run(root, output):
    sources = _load(root)
    expected = _expected_queue(sources)
    balances = _apply(sources, list(expected.values()), expected)
    output.mkdir(parents=True, exist_ok=False)
    path = output / "balances.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(balances)
    (output / "output.sha256").write_text(
        f"{inputs.digest(path.read_bytes())}  balances.csv\n", encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
