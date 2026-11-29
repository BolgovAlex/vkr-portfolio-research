"""Сверь выписку по WK Kellogg с двумя записями KRS."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import csv
import json
import subprocess


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def check_hash(path, expected):
    with path.open("rb") as source:
        assert sha256(source.read()).hexdigest() == expected, path.name


def check_ocr(raw, receipt):
    source = receipt["source"]
    assert raw.stat().st_size == source["bytes"]
    check_hash(raw, source["sha256"])
    result = subprocess.run(["swift", str(HERE / "ocr.swift"), str(raw)],
                            check=True, capture_output=True, text=True)
    rows = Counter(tuple(line.split("\t")) for line in result.stdout.splitlines())
    transfer, cash = receipt["broker_transfer"], receipt["broker_fraction"]
    transfer_date = date.fromisoformat(transfer["date"]).strftime("%m/%d/%Y")
    cash_date = date.fromisoformat(cash["date"]).strftime("%m/%d/%Y")
    expected = Counter((str(transfer["physical_page"]), value) for value in (
        "WK KELLOGG COMPANY COM", f"{transfer_date} {transfer['type']}",
        transfer["shares"], f"${transfer['amount_usd']}",
    ))
    expected.update((str(cash["physical_page"]), value) for value in (
        "WK KELLOGG COMPANY COM", f"{cash_date} {cash['type']}", f"${cash['amount_usd']}",
        f"Cash in lieu ${cash['per_share_usd']} per share x", f"{cash['shares'][1:]} shares",
        f"Page {cash['printed_page']} of 44",
    ))
    assert rows == expected, rows


def check_custody(receipt):
    path = ROOT / receipt["krs"]["path"]
    check_hash(path, receipt["krs"]["sha256"])
    with path.open(encoding="utf-8", newline="") as source:
        rows = [row for row in csv.DictReader(source) if row["event"] == "K_KLG"]
    cash_rows = [row for row in rows if row["code"] == "CD" and row["security_id"] == "487836108"]
    withdrawals = {row["account"]: row for row in rows
                   if row["code"] == "SW" and row["security_id"] == "92942W107"}
    assert len(cash_rows) == len(withdrawals) == 2
    broker = receipt["broker_fraction"]
    price = Decimal(broker["per_share_usd"])
    assert Decimal(broker["shares"]) * price == Decimal(broker["amount_usd"])
    assert (date.fromisoformat(broker["date"]) - date.fromisoformat(receipt["krs_cash_date"])).days == (
        receipt["between_cash_record_dates_calendar_days"]
    )
    pairs = []
    for cash in cash_rows:
        assert cash["trade_date"] == cash["reported_date"] == receipt["krs_cash_date"]
        assert not cash["contract_settle_date"]
        shares = withdrawals[cash["account"]]
        assert shares["contract_settle_date"] == receipt["broker_transfer"]["date"]
        quantity = -Decimal(shares["shares"])
        amount = Decimal(cash["base_amount"])
        assert amount == quantity * price
        pairs.append((cash["base_amount"], str(quantity)))
    assert sorted(pairs) == sorted(map(tuple, receipt["krs_cash_and_same_account_shares"]))
    assert receipt["broker_cash_available_date"] is None and receipt["model_account_entries_added"] == 0


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    receipt = json.loads((HERE / "receipt.json").read_bytes())
    if args.raw:
        check_ocr(args.raw, receipt)
    check_custody(receipt)
    print("Две пары KRS по $10,08, 0 модельных проводок")
