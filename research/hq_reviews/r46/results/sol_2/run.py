"""Точный счет условного прохода по стакану и сравнение с MARK."""

import argparse
import csv
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r46.results.sol_2.scenarios import (
    CASES, DEPTH, MARK, MODELS, NO_FILL, PACKETS, RATE, SCOPE, SLICES, CONDITIONS,
    Fill, digest, distributions, index, load, openings,
)


ACCOUNT_FIELDS = (
    "case", "model", "cash_usd", "sales_due_usd", "rights_usd", "equity_usd", "fees_usd",
    "nav_usd", "slack80_usd", "slack10_usd", "tightest", "failed_exits", "scope",
)
POSITION_FIELDS = (
    "case", "model", "security_id", "held", "change", "filled_signed", "after", "mark_usd",
    "value_usd", "gross_usd", "price_cost_usd", "fees_usd", "required_exit", "failed_exit", "scope",
)
DELTA_FIELDS = (
    "case", "model", "mark_nav_usd", "price_cost_usd", "fee_price_delta_usd",
    "filled_price_effect_usd", "unfilled_fee_saving_usd", "nav_delta_usd",
    "slack80_delta_usd", "slack10_delta_usd", "scope",
)


def usd(value):
    ratio = Fraction(value)
    sign = "-" if ratio < 0 else ""
    whole, remainder = divmod(abs(ratio.numerator), ratio.denominator)
    denominator = ratio.denominator
    for factor in (2, 5):
        while denominator % factor == 0:
            denominator //= factor
    if denominator != 1:
        raise ValueError("non-terminating USD amount")
    digits = []
    while remainder:
        digit, remainder = divmod(10 * remainder, ratio.denominator)
        digits.append(str(digit))
    return f"{sign}{whole}" + ("." + "".join(digits) if digits else "")


@dataclass(frozen=True)
class Account:
    cash: Fraction
    sales_due: Fraction
    rights: Fraction
    equity: Fraction
    fees: Fraction
    nav: Fraction
    slack80: Fraction
    slack10: Fraction
    tightest: str
    failed_exits: int
    buy_debit: Fraction
    price_cost: Fraction
    filled_fee_at_mark: Fraction


@dataclass(frozen=True)
class Reconciliation:
    accounts: list[dict[str, str]]
    positions: list[dict[str, str]]
    mark_delta: list[dict[str, str]]


def _account(book, case, fills):
    debit = sales = fees = price_cost = fee_at_mark = Fraction(0)
    initial_equity = 0
    values = {}
    detail = []
    failed_exits = 0
    for sid, ticket in book.tickets.items():
        fill = fills[sid] if ticket.change else NO_FILL
        after = ticket.held + fill.signed
        if after < 0:
            raise ValueError(f"negative holding: {case} {book.model} {sid}")
        gross, cost = Fraction(fill.gross, 100), Fraction(fill.price_cost, 100)
        fee = gross * RATE
        if fill.signed > 0:
            debit += gross + fee
        elif fill.signed < 0:
            sales += gross - fee
        fees += fee
        price_cost += cost
        fee_at_mark += Fraction(abs(fill.signed) * ticket.mark, 100) * RATE
        initial_equity += ticket.held * ticket.mark
        values[sid] = after * ticket.mark
        failed = ticket.required_exit and after > 0
        failed_exits += failed
        detail.append(dict(
            case=case, model=book.model, security_id=sid, held=str(ticket.held), change=str(ticket.change),
            filled_signed=str(fill.signed), after=str(after), mark_usd=usd(Fraction(ticket.mark, 100)),
            value_usd=usd(Fraction(values[sid], 100)), gross_usd=usd(gross), price_cost_usd=usd(cost),
            fees_usd=usd(fee), required_exit="YES" if ticket.required_exit else "NO",
            failed_exit="YES" if failed else "NO", scope=SCOPE,
        ))

    if not 0 <= debit <= book.reserve <= book.cash:
        raise ValueError(f"buy debit exceeds opening reserve: {case} {book.model}")
    cash = book.cash - debit
    equity = Fraction(sum(values.values()), 100)
    nav = cash + sales + book.rights + equity
    initial_nav = book.cash + book.rights + Fraction(initial_equity, 100)
    if nav != initial_nav - price_cost - fees:
        raise ValueError(f"NAV reconciliation differs: {case} {book.model}")
    largest = max(values.values())
    tightest = "|".join(sorted(sid for sid, value in values.items() if value == largest))
    return Account(
        cash=cash, sales_due=sales, rights=book.rights, equity=equity, fees=fees, nav=nav,
        slack80=Fraction(4, 5) * nav - equity, slack10=nav / 10 - Fraction(largest, 100),
        tightest=tightest, failed_exits=failed_exits, buy_debit=debit, price_cost=price_cost,
        filled_fee_at_mark=fee_at_mark,
    ), detail


def _mark(book, control):
    complete = {
        sid: Fill(ticket.change, abs(ticket.change) * ticket.mark, 0)
        for sid, ticket in book.tickets.items() if ticket.change
    }
    mark, _ = _account(book, "MARK", complete)
    amounts = dict(
        buy_debit_usd=mark.buy_debit, sales_due_usd=mark.sales_due, fees_usd=mark.fees,
        equity_usd=mark.equity, nav_usd=mark.nav, slack80_usd=mark.slack80, slack10_usd=mark.slack10,
    )
    if (
        any(Fraction(control[field]) != amount for field, amount in amounts.items())
        or int(control["passed"]) != len(complete) or int(control["rejected"]) != 0
        or int(control["failed_exits"]) != mark.failed_exits or control["tightest"] != mark.tightest
        or Fraction(control["repricing_usd"]) != 0 or control["scope"] != SCOPE
    ):
        raise ValueError(f"MARK control differs: {book.model}")
    return mark


def _account_row(case, model, item):
    return dict(
        case=case, model=model, cash_usd=usd(item.cash), sales_due_usd=usd(item.sales_due),
        rights_usd=usd(item.rights), equity_usd=usd(item.equity), fees_usd=usd(item.fees),
        nav_usd=usd(item.nav), slack80_usd=usd(item.slack80), slack10_usd=usd(item.slack10),
        tightest=item.tightest, failed_exits=str(item.failed_exits), scope=SCOPE,
    )


def _mark_delta(case, model, mark, item):
    fee_price_delta = item.fees - item.filled_fee_at_mark
    price_effect = -item.price_cost - fee_price_delta
    unfilled_fee_saving = mark.fees - item.filled_fee_at_mark
    delta = item.nav - mark.nav
    if delta != price_effect + unfilled_fee_saving:
        raise ValueError(f"MARK decomposition differs: {case} {model}")
    return dict(
        case=case, model=model, mark_nav_usd=usd(mark.nav), price_cost_usd=usd(item.price_cost),
        fee_price_delta_usd=usd(fee_price_delta), filled_price_effect_usd=usd(price_effect),
        unfilled_fee_saving_usd=usd(unfilled_fee_saving), nav_delta_usd=usd(delta),
        slack80_delta_usd=usd(item.slack80 - mark.slack80), slack10_delta_usd=usd(item.slack10 - mark.slack10),
        scope=SCOPE,
    )


def _reconcile(tables, slices, packets):
    books = openings(tables, packets)
    fills = distributions(slices, tables[DEPTH], books, tables[CONDITIONS])
    controls = index(tables[MARK], ("model",), "MARK")
    mark = {model: _mark(books[model], controls[model,]) for model in MODELS}
    accounts, positions, deltas = [], [], []
    for case in CASES:
        for model in MODELS:
            book = books[model]
            orders = {sid: fills[case, model, sid] for sid, ticket in book.tickets.items() if ticket.change}
            account, detail = _account(book, case, orders)
            accounts.append(_account_row(case, model, account))
            positions.extend(detail)
            deltas.append(_mark_delta(case, model, mark[model], account))
    return Reconciliation(accounts, positions, deltas)


def reconcile(root: Path, slices: list[dict[str, str]],
              *, packets: list[dict[str, str]] | None = None) -> Reconciliation:
    """Сверить распределения и вернуть три таблицы без записи состояния."""
    tables = load(root)
    return _reconcile(tables, slices, tables[PACKETS] if packets is None else packets)


def run(root, output):
    tables = load(root)
    result = _reconcile(tables, tables[SLICES], tables[PACKETS])
    output.mkdir(parents=True, exist_ok=False)
    digests = []
    for name, fields, rows in (
        ("accounts.csv", ACCOUNT_FIELDS, result.accounts),
        ("positions.csv", POSITION_FIELDS, result.positions),
        ("mark_delta.csv", DELTA_FIELDS, result.mark_delta),
    ):
        path = output / name
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        digests.append(f"{digest(path.read_bytes())}  {name}\n")
    (output / "output.sha256").write_text("".join(digests), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
