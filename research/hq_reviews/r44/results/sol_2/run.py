"""Сверка условного счета R44 и строгая остановка до чтения цен."""

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r26.results.sol_2 import month_ledger as money
from research.hq_reviews.r34.results.sol_2 import inputs
from research.hq_reviews.r41.results.sol_2 import run as r41
from research.hq_reviews.r44.results.sol_2.baseline import (
    CASES, CASH_CHANGES, K, SCOPE, PinnedInputs, authority, openings, select, synthetic_prices,
)


FILL_KEY = (*K, "case", "security_id")
TRANSFER_KEY = (*K, "mode", "security_id", "origin")
FILL_FIELDS = (*FILL_KEY, "close_cents", "filled_signed", "gross_usd", "fee_usd", "scope")
TRANSFER_FIELDS = (*TRANSFER_KEY, "action", "amount_usd", *CASH_CHANGES, "rights_after_usd", "scope")
MONEY_FIELDS = ("cash_close_usd", "unsettled_usd", "rights_usd", "equity_usd", "fees_usd", "nav_usd")
OUTPUT_FIELDS = (*K, "mode", "case", "status", *MONEY_FIELDS, "submission", "scope")
FE_ACTION = {"STRICT": "STOP", "KEEP": "PRESERVE", "PLAN_CLOSE": "CLOSE"}


def _strict_rows(gate):
    return [
        dict(
            **select(gate.preflight[model,], K), mode="STRICT", case="NOT_RUN", status="STOP",
            **dict.fromkeys(MONEY_FIELDS, r41.UNKNOWN), submission="STOP", scope=SCOPE,
        )
        for model in r41.MODELS
    ]


def strict(root: Path) -> list[dict[str, str]]:
    """Вернуть три остановки, используя только утвержденную границу и права."""
    return _strict_rows(authority(PinnedInputs(root)))


def _fill_reference(books, prices):
    result = []
    for case in CASES:
        for book in books.values():
            for sid, ticket in book.tickets.items():
                if not ticket.change:
                    continue
                cents = prices[case, sid]
                close = Fraction(cents, 100)
                passes = close <= ticket.limit if ticket.change > 0 else close >= ticket.limit
                signed = ticket.change if passes else 0
                gross = abs(signed) * close
                result.append(dict(
                    **book.identity, case=case, security_id=sid, close_cents=str(cents),
                    filled_signed=str(signed), gross_usd=money.text(gross),
                    fee_usd=money.text(gross * money.RATE), scope=SCOPE,
                ))
    return result


def _transfer_reference(gate):
    result = []
    for model in r41.MODELS:
        initial = gate.queue[model, "STRICT"]
        fe = next(key for key, row in initial.items() if row["action"] == "STOP")
        amount_before = r41._amount(initial[fe]["amount_usd"])
        balance_before = gate.balances[model, "STRICT"]
        for mode, action in FE_ACTION.items():
            queued = gate.queue[model, mode]
            balance = gate.balances[model, mode]
            if queued.keys() != initial.keys():
                raise ValueError(f"rights coverage differs: {model} {mode}")
            for key, row in queued.items():
                if (
                    r41._amount(row["amount_usd"]) != r41._amount(initial[key]["amount_usd"])
                    or row["action"] != (action if key == fe else "PRESERVE")
                    or (key != fe and any(r41._amount(row[field]) != 0 for field in CASH_CHANGES))
                ):
                    raise ValueError(f"right differs: {model} {mode} {key}")

            reference = queued[fe]
            rights_after = balance["rights_after_usd"]
            if mode == "STRICT":
                if rights_after != r41.UNKNOWN or any(reference[field] != r41.UNKNOWN for field in CASH_CHANGES):
                    raise ValueError(f"STRICT continuation: {model}")
            else:
                close = amount_before if mode == "PLAN_CLOSE" else Fraction(0)
                changes = tuple(r41._amount(reference[field]) for field in CASH_CHANGES)
                if (
                    changes != (close, 0, close)
                    or r41._amount(rights_after) != r41._amount(balance_before["rights_before_usd"]) - close
                    or int(balance["rights_after_count"]) != len(initial) - (mode == "PLAN_CLOSE")
                    or balance["status"] != "CONDITIONAL" or balance["submission"] != "STOP"
                ):
                    raise ValueError(f"FE transfer differs: {model} {mode}")
            result.append(dict(
                **select(gate.preflight[model,], K), mode=mode,
                **select(reference, ("security_id", "origin", "action", "amount_usd", *CASH_CHANGES)),
                rights_after_usd=rights_after, scope=SCOPE,
            ))
    return result


def _accept(rows, reference, fields, keys, label):
    allowed = set(fields)
    snapshots = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label} row must be a dict")
        snapshot = row.copy()
        if snapshot.keys() != allowed or any(not isinstance(value, str) for value in snapshot.values()):
            raise ValueError(f"{label} row has invalid fields")
        snapshots.append(snapshot)
    received = r41._index(snapshots, keys, label)
    expected = r41._index(reference, keys, f"{label} reference")
    if received.keys() != expected.keys():
        missing = len(expected.keys() - received.keys())
        extra = len(received.keys() - expected.keys())
        raise ValueError(f"{label} keys: missing={missing}, extra={extra}")

    value_fields = [field for field in fields if field not in keys]
    for key, row in received.items():
        for field in value_fields:
            value, target = row[field], expected[key][field]
            if field.endswith("_usd") and target != r41.UNKNOWN:
                matches = r41._amount(value) == r41._amount(target)
            elif field in ("close_cents", "filled_signed"):
                matches = re.fullmatch(r"[+-]?[0-9]+", value) and int(value) == int(target)
            else:
                matches = value == target
            if not matches:
                raise ValueError(f"{label} {field} differs: {key}")
    return list(received.values())


@dataclass(frozen=True)
class Activity:
    unspent: Fraction
    unsettled: Fraction
    equity: Fraction
    fees: Fraction
    nav_check: Fraction


def _activity(book, case, fills, prices):
    buys = sales = equity = fees = revaluation = Fraction(0)
    model = book.identity["model"]
    for sid, ticket in book.tickets.items():
        if not (ticket.held or ticket.change):
            continue
        close = Fraction(prices[case, sid], 100)
        signed = 0
        if ticket.change:
            fill = fills[model, case, sid]
            signed = int(fill["filled_signed"])
            gross = r41._amount(fill["gross_usd"])
            fee = r41._amount(fill["fee_usd"])
            if signed > 0:
                buys += gross + fee
            elif signed < 0:
                sales += gross - fee
            fees += fee

        after = ticket.held + signed
        if after < 0:
            raise ValueError(f"negative closing position: {model} {case} {sid}")
        equity += after * close
        revaluation += ticket.held * (close - ticket.mark)

    if not 0 <= buys <= book.reserve <= book.cash:
        raise ValueError(f"buy funding exceeds the opening reserve: {model} {case}")
    released = book.reserve - buys
    return Activity(book.unused + released, sales, equity, fees, book.nav + revaluation - fees)


def _close(book, case, activity, transfer):
    credit = r41._amount(transfer["credit_close_usd"])
    rights = r41._amount(transfer["rights_after_usd"])
    if (
        rights + credit != book.rights or r41._amount(transfer["available_today_usd"]) != 0
        or r41._amount(transfer["available_next_usd"]) != credit
    ):
        raise ValueError(f"FE conservation differs: {book.identity['model']} {case} {transfer['mode']}")
    cash = activity.unspent + credit
    nav = cash + activity.unsettled + rights + activity.equity
    if nav != activity.nav_check:
        raise ValueError(f"closing NAV differs: {book.identity['model']} {case} {transfer['mode']}")
    return dict(
        **book.identity, mode=transfer["mode"], case=case, status="CONDITIONAL",
        cash_close_usd=money.text(cash), unsettled_usd=money.text(activity.unsettled),
        rights_usd=money.text(rights), equity_usd=money.text(activity.equity),
        fees_usd=money.text(activity.fees), nav_usd=money.text(nav), submission="STOP", scope=SCOPE,
    )


@dataclass(frozen=True)
class Prepared:
    stops: list
    books: dict
    prices: dict
    fills: list
    transfers: list


def _prepare(root):
    files = PinnedInputs(root)
    gate = authority(files)
    stops = _strict_rows(gate)
    books = openings(files, gate)
    prices = synthetic_prices(files, books)
    return Prepared(stops, books, prices, _fill_reference(books, prices), _transfer_reference(gate))


def _conditional(prepared, fills, transfers):
    fills = _accept(fills, prepared.fills, FILL_FIELDS, FILL_KEY, "fills")
    transfers = _accept(transfers, prepared.transfers, TRANSFER_FIELDS, TRANSFER_KEY, "transfers")
    fill_index = r41._index(fills, ("model", "case", "security_id"), "fills")
    transfer_index = r41._index(transfers, ("model", "mode"), "transfers")
    result = []
    for case in CASES:
        for model, book in prepared.books.items():
            activity = _activity(book, case, fill_index, prepared.prices)
            for mode in ("KEEP", "PLAN_CLOSE"):
                result.append(_close(book, case, activity, transfer_index[model, mode]))
    return result


def reconcile(root: Path, fills: list[dict[str, str]], transfers: list[dict[str, str]]) -> list[dict[str, str]]:
    """Проверить два пакета и вернуть строгую остановку и тестовые балансы."""
    prepared = _prepare(root)
    return prepared.stops + _conditional(prepared, fills, transfers)


def run(root, output):
    prepared = _prepare(root)
    rows = prepared.stops + _conditional(prepared, prepared.fills, prepared.transfers)
    output.mkdir(parents=True, exist_ok=False)
    path = output / "ledger.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "output.sha256").write_text(
        f"{inputs.digest(path.read_bytes())}  ledger.csv\n", encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
