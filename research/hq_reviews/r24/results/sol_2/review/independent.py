"""Независимая точная сверка R24 по ценам каждой акции и проводкам каждой заявки"""

from collections import Counter, defaultdict
from csv import DictReader
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
import sys


ASSIGNMENT = "5a955206ba601a0da34e2921781e3841cddefc82"
BASE = Path("research/hq_reviews/r24")
SIGNALS = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
RATES = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
FEE = F(3, 10_000)
ORDER = ("execution", "security_id", "side", "model")
PACKET = ("signal", "execution", "model")
CONTROL = ORDER + ("radius", "mode", "qty", "capacity", "filled", "walk_usd", "gross_usd", "fee_usd")
FILE_PATHS = (
    "r20/prefix/archive_orders.csv",
    "r22/results/terra_a/first_answer/full/fills.csv",
    "r22/results/terra_a/first_answer/full/expected_cost.csv",
    "r22/results/sol_2/output/full/holdings.csv",
    "r22/results/sol_2/output/full/state.csv",
    "r23/cash.csv",
    "r22/results/sol_2/output/full/expected_daily.csv",
    "r21/market/2019-12-31/closes.csv",
    "r21/market/2020-01-31/closes.csv",
)


def rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(DictReader(file, strict=True))


def key(row, fields):
    return tuple(row[name] for name in fields)


def index(records, fields, count=None):
    mapped = {key(row, fields): row for row in records}
    assert len(mapped) == len(records), fields
    assert count is None or count == len(mapped), (fields, len(mapped))
    return mapped


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def manifest(repo, prepared):
    published = repo / BASE / "inputs"
    source_root = published.parents[1]
    for name in ("sources.csv", "kit.csv"):
        manifest_path = BASE / "inputs" / name
        raw = subprocess.check_output(["git", "-C", repo, "show", f"{ASSIGNMENT}:{manifest_path}"])
        assert raw == (published / name).read_bytes() == (prepared / name).read_bytes()
    kit = {r["file"]: r["sha256"] for r in rows(prepared / "kit.csv")}
    assert kit.keys() == {"orders.csv", "positions.csv", "accounts.csv"}
    for name, sha in kit.items():
        assert digest(published / name) == digest(prepared / name) == sha
    source_spec = {r["file"]: r["sha256"] for r in rows(prepared / "sources.csv")}
    assert source_spec.keys() == set(FILE_PATHS)
    for name, sha in source_spec.items():
        assert digest(source_root / name) == sha
    print("PASS 3 SHA подготовленных файлов и 9 SHA разрешенных источников")


def match(name, observed, expected):
    assert observed == expected, (name, observed, expected)


def source_data(repo, prepared):
    source_root = repo / BASE.parent
    archived, fills, fees, holdings, states, cash, daily, first, second = [
        rows(source_root / path) for path in FILE_PATHS
    ]
    trades = ("model", "signal", "security_id")
    original, expected_fill, expected_fees = (index(table, trades, 67) for table in (archived, fills, fees))
    closed = {
        s: index(data, ("date", "security_id"))
        for s, data in zip(SIGNALS, (first, second))
    }
    orders = rows(prepared / "orders.csv")
    assert set(index(orders, trades, 67)) == set(original) == set(expected_fill) == set(expected_fees)
    for order in orders:
        k = key(order, trades)
        sid, execution = order["security_id"], order["execution"]
        assert execution == SIGNALS[order["signal"]]
        for table in (original, expected_fill, expected_fees):
            assert table[k]["execution"] == execution
        quantity = int(order["qty"])
        signed = quantity if order["side"] == "BUY" else -quantity
        assert order["side"] in ("BUY", "SELL") and quantity > 0
        assert signed == int(original[k]["signed_order"]) == int(expected_fill[k]["archived_fill"])
        assert F(order["limit_usd"]) == F(original[k]["order_limit_usd"])
        assert F(order["close_usd"]) == F(expected_fill[k]["fill_price_usd"]) == F(closed[k[1]][execution, sid]["close_usd"])
        assert int(order["held"]) == int(original[k]["held_at_signal"])
        assert F(order["archive_fee_usd"]) == F(expected_fees[k]["commission_usd"]) == FEE * quantity * F(order["close_usd"])
    positions = index(rows(prepared / "positions.csv"), trades, 106)
    archived_positions = index(holdings, trades, 106)
    assert positions.keys() == archived_positions.keys()
    for k, p in positions.items():
        a = archived_positions[k]
        assert p["execution"] == SIGNALS[k[1]]
        assert int(p["held"]) == int(a["held_shares"])
        assert F(p["signal_mark_usd"]) == F(a["mark_usd"])
        assert F(p["close_usd"]) == F(closed[k[1]][p["execution"], k[2]]["close_usd"])
    open_states = index(states, ("signal", "model"), 6)
    cash_facts = index(cash, ("signal", "model"), 6)
    daily_records = index(daily, ("date", "book"))
    accounts = index(rows(prepared / "accounts.csv"), PACKET, 6)
    assert set(accounts) == {(s, ex, m) for s, ex in SIGNALS.items() for m in "HBM"}
    for (s, ex, m), a in accounts.items():
        facts = cash_facts[s, m]
        opening = open_states[s, m]
        closing = daily_records[ex, m]
        assert facts["execution"] == ex
        assert F(opening["unsettled_usd"]) == 0
        assert F(a["signal_nav_usd"]) == F(opening["nav_usd"])
        assert F(a["signal_cash_usd"]) == F(opening["settled_usd"]) == F(facts["cash_usd"])
        assert F(a["payment_after_trades_usd"]) == F(facts["payment_usd"])
        assert F(a["closing_rights_usd"]) == F(closing["archive_rights_usd"])
        for here, source in (("cash", "settled"), ("pending", "unsettled"), ("equity", "equity"), ("nav", "nav")):
            assert F(a[f"archive_{here}_usd"]) == F(closing[f"archive_{source}_usd"])
    print("PASS 67 исходных заявок, 106 позиций, 6 счетов с правами и отдельными выплатами")
    return orders, positions, accounts, open_states


def independent_fills(orders):
    pools = defaultdict(list)
    for order in orders:
        pools[key(order, ORDER[:3])].append(order)
    assert len(pools) == 32
    assert Counter(o["execution"] for o in orders) == {"2020-01-02": 30, "2020-02-03": 37}
    out = {}
    for pool, requests in pools.items():
        n = max(int(r["qty"]) for r in requests)
        marks = {(F(r["close_usd"]), F(r["limit_usd"])) for r in requests}
        assert len(marks) == 1
        close, limit = marks.pop()
        sign = 1 if pool[-1] == "BUY" else -1
        assert close > 0 and limit > 0 and sign * (limit - close) >= 0
        for radius, mode in product(RATES, MODES):
            capacity = n if mode == "FULL_CAP" else n // 2
            edge = limit
            if radius != "LIMIT":
                restricted = close * (1 + sign * F(radius) / 10_000)
                edge = min(limit, restricted) if sign == 1 else max(limit, restricted)
            book = [close] * (capacity // 2) + [edge] * (capacity - capacity // 2)
            for request in requests:
                q = int(request["qty"])
                prefix = book[:q]
                gross = sum(prefix)
                walk = sign * (gross - close * len(prefix))
                receipt = (q, capacity, len(prefix), walk, gross, FEE * gross)
                out[(*pool, request["model"], radius, mode)] = receipt
    return out


def verify_fills(path, expected):
    assert b"\r" not in path.read_bytes()
    expected = [
        {label: str(value) for label, value in zip(CONTROL, (*k, *fill))}
        for k, fill in sorted(expected.items())
    ]
    actual = rows(path)
    assert len(actual) == len(expected) == 670
    for a, b in zip(actual, expected):
        assert tuple(a) == CONTROL, tuple(a)
        match(key(b, CONTROL[:6]), a, b)
    print("PASS все поля 670 исполнений и сортировка строк, точные числа и LF")


def expected_ledger(orders, positions, accounts, states, fills):
    ledgers = {}
    packets = defaultdict(list)
    for order in orders:
        packets[key(order, PACKET)].append(order)
    for packet, own in packets.items():
        signal, execution, model = packet
        rows_by_sid = {sid: p for (m, s, sid), p in positions.items() if (s, m) == (signal, model)}
        account = accounts[packet]
        opening = states[signal, model]
        original_holdings = {sid: int(p["held"]) for sid, p in rows_by_sid.items()}
        assert len(own) == int(account["orders"])
        cash = F(account["signal_cash_usd"])
        rights_on_signal = F(opening["rights_usd"])
        original_signal_value = sum(original_holdings[sid] * F(p["signal_mark_usd"]) for sid, p in rows_by_sid.items())
        original_close_value = sum(original_holdings[sid] * F(p["close_usd"]) for sid, p in rows_by_sid.items())
        assert cash + rights_on_signal + original_signal_value == F(account["signal_nav_usd"])
        assert all(int(o["held"]) == original_holdings[o["security_id"]] for o in own)
        assert all(F(o["close_usd"]) == F(rows_by_sid[o["security_id"]]["close_usd"]) for o in own)
        assert all(int(o["qty"]) <= original_holdings[o["security_id"]] for o in own if o["side"] == "SELL")
        reserve = sum(F(o["limit_usd"]) * int(o["qty"]) * (1 + FEE) for o in own if o["side"] == "BUY")
        assert reserve == F(account["reserved_usd"]) <= cash
        payment = F(account["payment_after_trades_usd"])
        rights_at_close = F(account["closing_rights_usd"])
        full_cost = sum(int(o["qty"]) * F(o["close_usd"]) * FEE for o in own)
        assert full_cost == F(account["archive_fee_usd"])
        for radius, mode in product(RATES, MODES):
            holdings_at_close = original_holdings.copy()
            buyposts, sellposts = [], []
            for order in own:
                row = fills[(*key(order, ORDER), radius, mode)]
                qty, _, f, pass_price, gross, fee = row
                sid = order["security_id"]
                if order["side"] == "BUY":
                    holdings_at_close[sid] += f
                    buyposts.append((qty, f, pass_price, gross, fee))
                    assert gross + fee <= qty * F(order["limit_usd"]) * (1 + FEE)
                else:
                    holdings_at_close[sid] -= f
                    sellposts.append((qty, f, pass_price, gross, fee))
                assert holdings_at_close[sid] >= 0
            values = {}
            debit = pending = walk = all_fees = 0
            for side, postings in (("buy", buyposts), ("sell", sellposts)):
                q, filled, pass_cost, gross, fees = (sum(x[i] for x in postings) for i in range(5))
                values.update({f"{side}_requested": q, f"{side}_filled": filled, f"{side}_canceled": q-filled,
                               f"{side}_gross_usd": gross, f"{side}_fee_usd": fees})
                walk += pass_cost
                all_fees += fees
                if side == "buy":
                    debit = gross + fees
                else:
                    pending = gross - fees
            closing_cash = cash - debit + payment
            close_equity = sum(holdings_at_close[sid] * F(p["close_usd"]) for sid, p in rows_by_sid.items())
            nav = closing_cash + pending + rights_at_close + close_equity
            independent_positions_net = cash + payment + rights_at_close + original_close_value - walk - all_fees
            archive_net = F(account["archive_nav_usd"]) + full_cost - walk - all_fees
            assert nav == independent_positions_net == archive_net
            if (radius, mode) == ("0", "FULL_CAP"):
                assert walk == 0
                keys = ("cash", "pending", "equity", "fee", "nav")
                assert (closing_cash, pending, close_equity, all_fees, nav) == tuple(F(account[f"archive_{f}_usd"]) for f in keys)
            values.update(
                status="PASS", reason="", signal_cash_usd=cash, signal_equity_usd=original_signal_value,
                signal_rights_usd=rights_on_signal, signal_nav_usd=F(account["signal_nav_usd"]),
                reserved_usd=reserve, free_after_reserve_usd=cash-reserve, buy_debit_usd=debit,
                released_reserve_usd=reserve-debit, cash_before_payment_usd=cash-debit, sales_pending_usd=pending,
                payment_after_trades_usd=payment, closing_cash_usd=closing_cash, closing_rights_usd=rights_at_close,
                opening_positions_at_close_usd=original_close_value, closing_equity_usd=close_equity,
                walk_usd=walk, fee_usd=all_fees, nav_usd=nav,
                nav_from_positions_usd=independent_positions_net, nav_from_archive_usd=archive_net,
            )
            ledgers[(*packet, radius, mode)] = values
    return ledgers


def verify_ledgers(out, expected):
    ledger_keys = PACKET + ("radius", "mode")
    actual = index(rows(out / "ledger.csv"), ledger_keys, 60)
    match("LEDGER keys", set(actual), set(expected))
    for k, values in expected.items():
        got = actual[k]
        assert set(values) | set(ledger_keys) == got.keys()
        match(k, {name: got[name] for name in values}, {name: str(v) for name, v in values.items()})
    status = json.loads((out / "status.json").read_bytes())
    match("status", status["status"], "PASS")
    match("coverage", [status[k] for k in ("control_rows", "ledger_rows", "verified_ledgers", "verified_archive_packages")], [670, 60, 60, 6])
    assert not status["diagnostics"]
    assert status["market_depth"]["status"] == "UNKNOWN" and status["market_depth"]["archived_orders"] == 67
    print("PASS все поля 60 счетов, 6 полных нулевых сверок и 60 тождеств NAV")


def main():
    repo, prepared, out = map(Path, sys.argv[1:])
    manifest(repo, prepared)
    orders, positions, accounts, states = source_data(repo, prepared)
    fills = independent_fills(orders)
    verify_fills(out / "controls.csv", fills)
    verify_ledgers(out, expected_ledger(orders, positions, accounts, states, fills))


if __name__ == "__main__":
    main()
