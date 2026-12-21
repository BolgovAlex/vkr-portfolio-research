"""Искусственное исполнение и подмены учета и табличных входов R24"""

import csv
from dataclasses import replace
from fractions import Fraction as F
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROLE = Path("research/hq_reviews/r24/results/sol_2")
TRADE_PK = ("execution", "security_id", "side", "model")
LEDGER_PK = ("signal", "execution", "model")
FEE = F(3, 10_000)


def records(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def rejected(expected, func, *args):
    try:
        func(*args)
    except ValueError as exc:
        assert str(exc) == expected, str(exc)
    else:
        raise AssertionError(f"Подмена не остановлена: {expected}")


def synthetic(repo):
    sys.path.insert(0, str(repo / ROLE))
    from controls import Control, Order, prefix_execution
    from ledger import Account, Position, flows_for, post, validate_posting

    price = F(100)
    low = price - F(1, 10)
    high = price + F(1, 10)
    levels = ((1, F(0)), (1, F(1, 10)))
    expected_buy = (2, F(1, 10), price + high, F("0.06003"))
    expected_sell = (2, F(1, 10), price + low, F("0.05997"))
    assert prefix_execution("BUY", 3, price, high, levels) == expected_buy
    assert prefix_execution("SELL", 3, price, low, levels) == expected_sell
    assert prefix_execution("BUY", 1, price, high, levels) == (1, 0, price, F("0.03"))
    assert prefix_execution("BUY", 2, price, high, levels) == expected_buy
    assert prefix_execution("BUY", 3, price, high, ()) == (0, 0, 0, 0)
    assert prefix_execution("SELL", 3, price, price, ((1, F(0)),)) == (1, 0, price, F("0.03"))
    rejected("invalid_level_order_or_limit", prefix_execution, "BUY", 1, price, high, tuple(reversed(levels)))

    trade_date, signal, model = "2020-01-02", "2019-12-31", "H"
    buy = Order(trade_date, "X", "BUY", model, signal, 0, price, 3, high, 3 * price * FEE)
    sale = Order(trade_date, "Y", "SELL", model, signal, 2, price, 2, low, 2 * price * FEE)
    buy_row = Control(*buy.key, "LIMIT", "FREE_CAP", 3, 2, *expected_buy)
    sale_row = Control(*sale.key, "LIMIT", "FULL_CAP", 2, 2, *expected_sell)
    positions = {"X": Position(0, F(90), price), "Y": Position(2, F(95), price)}
    openings = Account(
        cash=F(500), reserve=3 * high * (1 + FEE), signal_rights=F(4), signal_equity=F(190),
        signal_nav=F(694), payment=F(2), closing_rights=F(3), before_trade_close_equity=F(200),
        archive_cash=F(0), archive_pending=F(0), archive_equity=F(0), archive_fee=F(0), archive_nav=F(0),
    )
    flows = flows_for(positions, [buy, sale], [buy_row, sale_row])
    posting = post(openings, flows)
    assert posting.pending == F("199.84003") and posting.cash == F("301.83997")
    assert posting.nav == F("704.68")
    rejected("fill_keys", flows_for, positions, [buy, sale], [buy_row])
    rejected("oversold_position:Y", flows_for, {**positions, "Y": Position(1, F(95), price)},
             [buy, sale], [buy_row, sale_row])
    early = replace(posting, cash=posting.cash + posting.pending, pending=F(0))
    assert early.nav == posting.nav and early.equity == posting.equity
    rejected("payment_or_premature_sale_cash", validate_posting, openings, flows, early)
    double_fee = replace(posting, buy_debit=posting.buy_debit + flows.buy.fee, fee=posting.fee + flows.buy.fee)
    rejected("buy_debit_or_double_commission", validate_posting, openings, flows, double_fee)
    rejected("fill_commission:X", flows_for, positions, [buy, sale],
             [replace(buy_row, fee_usd=buy_row.fee_usd * 2), sale_row])
    print("PASS синтетика: обе стороны, ноль, равенство лимиту, общий порядок, преждевременная касса и двойная комиссия")


def pk(row, names):
    return tuple(row[c] for c in names)


def edit_table(folder, filename, mutate):
    path = folder / filename
    data = records(path)
    headers = tuple(data[0])
    edited = mutate(data)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(headers)
        for row in edited:
            if isinstance(row, dict):
                writer.writerow(row[h] for h in headers)
            else:
                writer.writerow(row)


def validate_stop(repo, prepared, unmodified, work, name, filename, mutate, bad_pk, bad_pool=None):
    original_ledger = records(unmodified / "ledger.csv")
    original_trade = records(unmodified / "controls.csv")
    altered = work / f"in_{name}"
    shutil.copytree(prepared, altered)
    edit_table(altered, filename, mutate)
    output = work / f"out_{name}"
    tested = subprocess.run(
        [sys.executable, "-I", "-B", repo / ROLE / "run.py", altered, output],
        text=True, capture_output=True,
    )
    assert tested.returncode == 1, (name, tested.returncode, tested.stdout, tested.stderr)
    state = json.loads((output / "status.json").read_bytes())
    assert state["status"] == "STOP" and any(d.get("source") == filename and
        (d.get("reason") in ("missing_row", "changed_row") or len(d) > 3) for d in state["diagnostics"]), (name, state)
    actual_ledger = records(output / "ledger.csv")
    assert len(actual_ledger) == 60
    assert [r for r in actual_ledger if r["status"] == "PASS"] == [
        r for r in original_ledger if pk(r, LEDGER_PK) not in bad_pk
    ], name
    stopped = [r for r in actual_ledger if pk(r, LEDGER_PK) in bad_pk]
    assert len(stopped) == 10 * len(bad_pk)
    for row in stopped:
        assert row["status"] == "STOP" and row["reason"] and all(
            not value for col, value in row.items()
            if col not in (*LEDGER_PK, "radius", "mode", "status", "reason")
        )
    expected_rows = [r for r in original_trade if pk(r, TRADE_PK[:3]) != bad_pool]
    assert records(output / "controls.csv") == expected_rows, name
    print(f"PASS STOP {name}: {len(expected_rows)} исполнений и {60-len(stopped)} независимых счетов совпадают")


def cli(repo, prepared, unmodified):
    orders = records(prepared / "orders.csv")
    sale = next(o for o in orders if o["side"] == "SELL" and
                sum(pk(r, TRADE_PK[:3]) == pk(o, TRADE_PK[:3]) for r in orders) > 1)
    pool = pk(sale, TRADE_PK[:3])
    bad_pk = {pk(r, LEDGER_PK) for r in orders if pk(r, TRADE_PK[:3]) == pool}
    position = records(prepared / "positions.csv")[0]
    account = records(prepared / "accounts.csv")[0]
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        validate_stop(repo, prepared, unmodified, work, "missing_order", "orders.csv",
                      lambda rows: [r for r in rows if r != sale], bad_pk, pool)
        validate_stop(repo, prepared, unmodified, work, "oversale", "orders.csv",
                      lambda rows: [{**r, "qty": str(int(r["held"]) + 1)} if r == sale else r for r in rows],
                      bad_pk, pool)
        validate_stop(repo, prepared, unmodified, work, "missing_position", "positions.csv",
                      lambda rows: rows[1:], {pk(position, LEDGER_PK)})
        validate_stop(repo, prepared, unmodified, work, "account_extra_field", "accounts.csv",
                      lambda rows: [[*rows[0].values(), "EXTRA"], *rows[1:]], {pk(account, LEDGER_PK)})
        validate_stop(repo, prepared, unmodified, work, "account_missing_field", "accounts.csv",
                      lambda rows: [list(rows[0].values())[:-1], *rows[1:]], {pk(account, LEDGER_PK)})


if __name__ == "__main__":
    repository = Path(sys.argv[1])
    synthetic(repository)
    if len(sys.argv) == 4:
        cli(repository, Path(sys.argv[2]), Path(sys.argv[3]))
