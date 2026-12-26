"""Предварительная сверка трех книг R43 на закрепленном сигнале."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as money
from research.hq_reviews.r34.results.sol_2 import inputs
from research.hq_reviews.r41.results.sol_2 import run as r41


HERE = Path(__file__).resolve().parent
TICKETS = "research/hq_reviews/r43/inputs/tickets.csv"
CASH = "research/hq_reviews/r43/inputs/cash.csv"
BOUNDARY = "research/hq_reviews/r40/results/sol_2/output/boundary.csv"
QUEUE = "research/hq_reviews/r42/results/sol_3/output/queue.csv"
WITNESSES = "research/hq_reviews/r40/results/terra_a/output/witnesses.csv"

VERSIONS = ("account_sha256", "queue_sha256", "targets_sha256")
K = ("model", "signal", *VERSIONS)
TICKET_KEY = ("model", "security_id")
RIGHT_KEY = ("security_id", "origin", "planned_date")
FUNDS_FIELDS = (*K, "rows", "nonzero", "cash_before_usd", "reserve_usd", "unused_usd")
RIGHTS_FIELDS = (*K, *RIGHT_KEY, "amount_usd", "action", "actual_credit", "actual_available")
QUOTE_FIELDS = ("security_id", "trade_side", "quantity", "mark_usd", "limit_usd", "actual_depth")
PRICES_FIELDS = (*K, *QUOTE_FIELDS, "actual_execution")
OUTPUT_FIELDS = (
    *K, "rows", "nonzero", "open_rights", "blocking_rights", "reserve_usd", "unused_usd",
    "transition", "submission", "price_reads",
)
BUY_WITH_FEE = Fraction("1.0003")


@dataclass(frozen=True)
class Reference:
    funds: list
    rights: list
    prices: list
    cash: dict


def _select(row, fields):
    return {field: row[field] for field in fields}


def _tables(root):
    pins = json.loads((HERE / "input_pins.json").read_text(encoding="utf-8"))["files"]
    tables = {}
    for path, digest in pins.items():
        raw = (root / path).read_bytes()
        if inputs.digest(raw) != digest:
            raise ValueError(f"input_hash: {path}")
        if path in (TICKETS, CASH, BOUNDARY, QUEUE, WITNESSES):
            rows = inputs.csv_rows(raw)
            if path in (CASH, QUEUE):
                rows = [row for row in rows if row["mode"] == "STRICT"]
            tables[path] = rows
    return tables


def _price_reference(changed, witnesses):
    known = r41._index(
        [row for row in witnesses if (row["side"], row["witness"]) == ("ALL", "minimum")],
        TICKET_KEY, "R40 witnesses",
    )
    if changed.keys() != known.keys():
        raise ValueError("R40 witnesses do not cover the R43 changes")
    prices = []
    for key, ticket in changed.items():
        witness = known[key]
        change = int(ticket["change"])
        side = "BUY" if change > 0 else "SELL"
        if (
            witness["signal"] != ticket["signal"]
            or witness["trade_side"] != side
            or int(witness["quantity"]) != abs(change)
            or r41._amount(witness["mark_usd"]) != r41._amount(ticket["mark_usd"])
            or witness["actual_depth"] != r41.UNKNOWN
            or witness["execution"] != r41.UNKNOWN
            or witness["authorization"] != "NOT_GRANTED"
        ):
            raise ValueError(f"R40 witness differs from the accepted change: {key}")
        prices.append({
            **_select(ticket, K),
            **_select(witness, QUOTE_FIELDS),
            "actual_execution": witness["execution"],
        })
    return prices


def _rights_reference(queue, bounds):
    rights = []
    for row in queue:
        book = bounds[(row["model"],)]
        if (
            row["account_sha256"] != book["account_sha256"]
            or row["queue_sha256"] != book["queue_sha256"]
            or row["action"] not in ("STOP", "PRESERVE")
        ):
            raise ValueError(f"R42 STRICT right differs from the book: {row['model']} {row['security_id']}")
        rights.append({
            **_select(book, K),
            **_select(row, (*RIGHT_KEY, "amount_usd", "action")),
            **_select(book, ("actual_credit", "actual_available")),
        })
    return rights


def _reference(root):
    tables = _tables(root)
    bounds = r41._index(tables[BOUNDARY], ("model",), "R40 boundary")
    cash = r41._index(tables[CASH], ("model",), "R43 STRICT cash")
    models = {(model,) for model in r41.MODELS}
    if bounds.keys() != cash.keys() or bounds.keys() != models:
        raise ValueError("incomplete book boundaries")
    tickets = r41._index(tables[TICKETS], TICKET_KEY, "R43 tickets")
    changed = {key: row for key, row in tickets.items() if int(row["change"])}
    counts = Counter(model for model, _ in tickets)
    nonzero = Counter(model for model, _ in changed)

    for (model, security_id), row in tickets.items():
        book = bounds[(model,)]
        if _select(row, K) != _select(book, K) or row["signal"] != inputs.SIGNAL or row["submission"] != "STOP":
            raise ValueError(f"R43 ticket differs from the book: {model} {security_id}")

    funds = []
    for model in r41.MODELS:
        book = bounds[(model,)]
        if (
            int(book["rows"]) != counts[model]
            or int(book["nonzero"]) != nonzero[model]
            or (book["transition"], book["submission"]) != ("STOP", "STOP")
            or (book["actual_credit"], book["actual_available"]) != (r41.UNKNOWN, r41.UNKNOWN)
        ):
            raise ValueError(f"R40 boundary differs from the R43 tickets: {model}")
        funds.append(_select(book, FUNDS_FIELDS))

    return Reference(
        funds, _rights_reference(tables[QUEUE], bounds),
        _price_reference(changed, tables[WITNESSES]), cash,
    )


def _accept(rows, reference, fields, key_fields, label):
    allowed = set(fields)
    snapshots = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label} row must be a dict")
        snapshot = row.copy()
        if snapshot.keys() != allowed or any(not isinstance(value, str) for value in snapshot.values()):
            raise ValueError(f"{label} row has invalid fields")
        snapshots.append(snapshot)

    accepted = r41._index(snapshots, key_fields, label)
    expected = r41._index(reference, key_fields, f"{label} reference")
    if accepted.keys() != expected.keys():
        missing = len(expected.keys() - accepted.keys())
        extra = len(accepted.keys() - expected.keys())
        raise ValueError(f"{label} keys: missing={missing}, extra={extra}")

    checked_fields = [field for field in fields if field not in key_fields]
    for key, row in accepted.items():
        for field in checked_fields:
            value, target = row[field], expected[key][field]
            if field.endswith("_usd"):
                matches = r41._amount(value) == r41._amount(target)
            elif field in ("rows", "nonzero", "quantity"):
                matches = re.fullmatch(r"[+-]?[0-9]+", value) and int(value) == int(target)
            else:
                matches = value == target
            if not matches:
                raise ValueError(f"{label} {field} differs: {key}")
    return list(accepted.values())


def _summaries(reference, funds, rights, prices):
    result = []
    by_model = {row["model"]: row for row in funds}
    for model in r41.MODELS:
        fund = by_model[model]
        book_prices = [row for row in prices if row["model"] == model]
        book_rights = [row for row in rights if row["model"] == model]
        blocking = sum(row["action"] == "STOP" for row in book_rights)
        amounts = [r41._amount(row["amount_usd"]) for row in book_rights]
        cash = reference.cash[(model,)]
        if (
            not blocking
            or len(book_rights) != int(cash["open_before"])
            or sum(amount == 0 for amount in amounts) != int(cash["zero_before"])
            or sum(amounts) != r41._amount(cash["value_before_usd"])
            or (cash["status"], cash["submission"], cash["actual_available"])
            != ("STOP", "STOP", r41.UNKNOWN)
        ):
            raise ValueError(f"STRICT cash differs from the queue: {model}")

        reserve = sum(
            int(row["quantity"]) * r41._amount(row["limit_usd"]) * BUY_WITH_FEE
            for row in book_prices if row["trade_side"] == "BUY"
        )
        unused = r41._amount(fund["cash_before_usd"]) - reserve
        if (
            reserve != r41._amount(fund["reserve_usd"])
            or unused < 0
            or unused != r41._amount(fund["unused_usd"])
            or len(book_prices) != int(fund["nonzero"])
        ):
            raise ValueError(f"limit reserve differs from the cash boundary: {model}")

        result.append(dict(
            **_select(fund, K), rows=str(int(fund["rows"])), nonzero=str(len(book_prices)),
            open_rights=str(len(book_rights)), blocking_rights=str(blocking),
            reserve_usd=money.text(reserve), unused_usd=money.text(unused),
            transition="STOP", submission="STOP", price_reads="0",
        ))
    return result


def _preflight(reference, funds, rights, prices):
    funds = _accept(funds, reference.funds, FUNDS_FIELDS, K, "funds")
    rights = _accept(rights, reference.rights, RIGHTS_FIELDS, (*K, *RIGHT_KEY), "rights")
    prices = _accept(prices, reference.prices, PRICES_FIELDS, (*K, "security_id", "trade_side"), "prices")
    return _summaries(reference, funds, rights, prices)


def preflight(root: Path, funds: list[dict[str, str]], rights: list[dict[str, str]],
              prices: list[dict[str, str]]) -> list[dict[str, str]]:
    """Сверить полный пакет до проверки допуска к продолжению учета."""
    return _preflight(_reference(root), funds, rights, prices)


def run(root, output):
    reference = _reference(root)
    rows = _preflight(reference, reference.funds, reference.rights, reference.prices)
    output.mkdir(parents=True, exist_ok=False)
    path = output / "preflight.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "output.sha256").write_text(
        f"{inputs.digest(path.read_bytes())}  preflight.csv\n", encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
