"""Проверки на закрепленных ключах разработки без расчета новой стратегии"""
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MOP = ROOT / "research/mop_dynamic_policy"


def table(columns, lines):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(columns.split())
    w.writerows(lines)
    return out.getvalue().encode()


def rows(file):
    return list(csv.DictReader(io.StringIO(file.read_text(encoding="utf-8-sig"))))


def dividends():
    queue = rows(HERE.parent/"r15/terra_b_2020.csv")
    ledger = rows(ROOT/"research/individual_d20/dividend_register.csv")
    indexed = {(x["security_id"], x["ex_date"]): x for x in ledger}
    assert len(ledger) == len(indexed) == len(queue) == 50
    raw, legacy, over, follow = set(), set(), set(), []
    for row in queue:
        key = row["security_id"], row["ex_date"]
        x = indexed.pop(key)
        amount = Decimal(row["model_usd_per_share"])
        assert Decimal(x["gross_per_historical_share"]) == amount
        assert x["scheduled_pay_date"] == row["model_pay_date"] and x["symbol"] == row["symbol"]
        assert x["account_credit_date_time"] == x["available_amount"] == "UNKNOWN"
        if Decimal(x["provider_raw_usd"]) != amount:
            raw.add(key)
        gap = abs(Decimal(x["provider_legacy_nominal_usd"])-amount)
        if gap:
            legacy.add(key)
        if gap > Decimal("0.00000005"):
            over.add(key)
        if x["ex_scope"] in ("OTHER_VENUE_SAME_ISIN", "INDEX_ONLY", "SECONDARY_ONLY"):
            follow.append((*key, x["symbol"], x["ex_scope"], x["scheduled_pay_date"], x["scheduled_pay_qualifier"]))
    assert legacy-over == {("CUSIP.58933Y105", "2020-12-14")}
    assert len(follow) == 30 and len(raw | over) == len(raw | legacy)
    print("D20 raw / legacy / above 5e-8 / union", len(raw), len(legacy), len(over), len(raw | legacy))
    return table("security_id ex_date symbol ex_scope model_pay_date qualifier", follow)


def inventory(inputs):
    before, after = [], []
    for year, ticker, sid, expected in [(2019, "LNT", "CUSIP.018802108", 23),
                                       (2020, "EXPD", "CUSIP.302130109", 22)]:
        path, key = ("transfer_annual_2019", "books") if year == 2019 else ("nominal_backtest", "branches")
        all_books = json.loads((MOP/path/"result.json").read_bytes())[key]
        book = all_books["boosted_standard"]
        first = [(s, int(q)) for s, _, orders in book["submitted"] for k, q, _ in orders if k == sid][:2]
        fills = [(d, int(q)) for d, k, q, *_ in book["fills"] if k == sid][:2]
        assert len(first) == len(fills) == 2 and sid not in book["signals"][first[0][0]]["positions"]
        volumes = []
        for (signal, request), (day, fill) in zip(first, fills):
            early, late, execution, symbol, lag = inputs[year][signal, sid]
            assert execution == day and fill == request and symbol == ticker
            before.append((year, lag, signal, day, sid, ticker, "critical_pair"))
            volumes.append((early, late))
        assert first[0][1] == -first[1][1] > 0
        # Между покупкой и продажей единица количества не меняется
        filters = [("signal_date", "==", datetime.fromisoformat(first[0][0])), ("security_id", "==", sid),
                   ("date", ">=", datetime.fromisoformat(fills[0][0])), ("date", "<=", datetime.fromisoformat(fills[1][0]))]
        folder = ROOT/"research/data_foundation/s04"
        paths = pq.read_table(folder/"development_daily_paths.parquet", filters=filters,
                              columns=["date", "share_factor_from_anchor", "basis_failure"]).to_pylist()
        assert len(paths) == expected
        assert {str(x["date"])[:10] for x in paths} == {x["date"] for x in book["daily"]
                                                        if fills[0][0] <= x["date"] <= fills[1][0]}
        assert all(x["share_factor_from_anchor"] == 1 and not x["basis_failure"] for x in paths)
        assert not pq.read_table(folder/"development_path_events.parquet", filters=filters, columns=["date"]).num_rows
        for timing, (buy_volume, sale_volume) in zip(("lag", "execution"), zip(*volumes)):
            buy = min(first[0][1], buy_volume//1000)
            sell = min(-first[1][1], sale_volume//1000)
            after.append((year, ticker, timing, fills[0][0], fills[1][0], buy, sell, max(0, sell-buy)))
    return before, table("year ticker timing buy_date sale_date buy sale deficit", after)


def auctions():
    a19 = rows(MOP/"a19_r15/lag_2019.csv")
    a21 = MOP/"auction_capacity_a21/output"
    queue = rows(HERE.parent/"r15/terra_a_2019.csv")
    assert len(a19) == len(queue) == 218
    assert {(x["signal"], x["security_id"]) for x in a19} == {(x["signal"], x["security_id"]) for x in queue}
    inputs = {2019: {}, 2020: {}}
    for x in a19:
        if x["next_session_assumption"] == "assumed_next_session_not_proven":
            assert x["volume_status"] == "Q_positive" and x["execution_reported_listing_diagnostic"] == "Q"
            assert x["earlier_symbol"] == x["execution_symbol"] == x["signal_symbol"]
            inputs[2019][x["signal"], x["security_id"]] = (int(x["nasdaq_q_closing_shares"]),
                int(x["execution_nasdaq_shares_diagnostic"]), x["execution"], x["earlier_symbol"], x["lag"])
    assert len(inputs[2019]) == 25
    books = json.loads((MOP/"transfer_annual_2019/result.json").read_bytes())["books"]
    orders = [(d, i, abs(int(q))) for book in books.values() for d, _, batch in book["submitted"] for i, q, _ in batch]
    assert len(orders) == 584
    pairs = [(q, *inputs[2019][d, i][:2]) for d, i, q in orders if (d, i) in inputs[2019]]
    data = rows(a21/"orders_2020.csv")
    assert Counter(x["coverage"] for x in data) == {"paired": 135, "execution_only": 15, "neither": 447}
    current = []
    for x in data:
        if x["coverage"] == "paired":
            key = x["signal"], x["security_id"]
            pair = int(x["lag_volume"]), int(x["execution_volume"]), x["execution"], x["lag_symbol"], x["lag"]
            assert inputs[2020].setdefault(key, pair) == pair
            current.append((abs(int(x["signed_order"])), *pair[:2]))
    for year, cohort in ((2019, pairs), (2020, current)):
        print(year, "rows / shares", len(cohort), sum(x[0] for x in cohort))
        for bp in (1, 10):
            print(bp, "bp cuts, lag / execution",
                  [sum(max(0, x[0]-x[j]*bp//10000) for x in cohort) for j in (1, 2)])
    follow, cases = inventory(inputs)
    x = inputs[2020]["2020-07-31", "CUSIP.302130109"]
    follow.append((2020, x[4], "2020-07-31", x[2], "CUSIP.302130109", x[3], "critical_sale"))
    for x in rows(a21/"orders_2021.csv"):
        if x["scope"] == "unresolved_active":
            assert int(x["quantity_after_5pct"]) != 0
            follow.append((2021, x["lag"], x["signal"], x["execution"], x["security_id"], x["prior_symbol"], x["volume_status"]))
    assert len(follow) == len({(x[2], x[4]) for x in follow}) == 108
    return table("year lag signal execution security_id prior_symbol group", follow), cases


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Нужны включенные проверки")
    for path, digest in json.loads((HERE/"support_pins.json").read_bytes()).items():
        assert sha256((ROOT/path).read_bytes()).hexdigest() == digest, path
    universe, sales = auctions()
    for name, result in (("terra_a.csv", universe), ("two_sales.csv", sales), ("terra_b.csv", dividends())):
        if sys.argv[1:] == ["--write"]:
            (HERE/name).write_bytes(result)
        else:
            assert not sys.argv[1:] and (HERE/name).read_bytes() == result, name
        print(name, sha256(result).hexdigest())
