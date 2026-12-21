"""Независимая сверка R23 по префиксным суммам встречной стороны."""
import argparse
import csv
from collections import Counter
from fractions import Fraction as F
from hashlib import sha256
from itertools import accumulate, product
import json
from pathlib import Path

SYMBOLS = ("AMZN", "INTC", "MSFT")
SIGNALS = range(36000, 55801, 1800)
DELAYS, QUANTITIES, OFFSETS = (0, 100, 1000), (100, 500, 2000, 10000), (0, 10, 100)
FIELDS = ("case_id", "status", "visible_shares", "unfilled_visible", "gross_usd", "fee_usd", "vwap_usd", "reason")
FEE = F(3, 10_000)


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream, strict=True)
        return tuple(r.fieldnames), list(r)


def index(rows, name):
    out = {}
    for row in rows:
        key = row[name]
        assert key not in out, ("duplicate", key)
        out[key] = row
    return out


def usd(ticks):
    return F(ticks, 10_000)


def quote_mid(s):
    return usd(s["asks"][0][0] + s["bids"][0][0]) / 2


def order_limit(snapshot, side, offset):
    if snapshot["status"] != "OK":
        return None
    d = 1 if side == "BUY" else -1
    base = snapshot["asks" if d == 1 else "bids"][0][0]
    cents = F(base * (10_000 + d * offset), 1_000_000)
    return 100 * (cents.__floor__() if d == 1 else cents.__ceil__())


def calculate(order, signal, arrival):
    if signal["status"] != "OK" or arrival["status"] != "OK":
        return ("UNKNOWN", None, None, None, None, None,
                "SIGNAL" if signal["status"] != "OK" else "ARRIVAL")
    side, size, price = order["side"], int(order["shares"]), int(order["limit_1e4"])
    d = 1 if side == "BUY" else -1
    levels = arrival["asks" if d == 1 else "bids"]
    eligible = [(p, v) for p, v in levels if d * (p - price) <= 0]
    if not eligible:
        return ("REJECT", 0, size, F(0), F(0), None, "")
    prices, sizes = zip(*eligible)
    sums = list(accumulate(sizes))
    q = min(size, sums[-1])
    # Каждая ценовая ступень оплачивается в пределах пересечения [0,q] с ее интервалом
    amount = usd(sum(p * max(0, min(q, hi) - lo) for p, lo, hi in zip(prices, (0, *sums), sums)))
    exact = len(eligible) < len(levels) or eligible[-1][0] == price
    status = "FULL" if q == size else "PARTIAL" if exact else "UNKNOWN"
    return (status, q, size - q, amount, amount * FEE, amount / q,
            "DEPTH" if status == "UNKNOWN" else "")


def snapshot_rules(s, expected_symbol):
    assert s["symbol"] == expected_symbol
    if s["reason"] == "NO_PREVIOUS":
        assert s["status"] == "UNKNOWN" and all(s[k] is None for k in ("row", "time_ps", "age_ps"))
    else:
        assert type(s["row"]) is int and s["row"] >= 1
        assert type(s["time_ps"]) is int and 0 <= s["time_ps"] < s["bound_ns"] * 1000
        assert s["age_ps"] == s["bound_ns"] * 1000 - s["time_ps"]
    if s["status"] == "OK":
        assert not s["reason"] and s["age_ps"] <= 60 * 10**12
        for direction, levels in ((1, s["asks"]), (-1, s["bids"])):
            assert 0 < len(levels) <= 10
            assert all(type(p) is type(q) is int and 0 < p < 9999999999 and q > 0 for p, q in levels)
            assert all(direction * (b[0] - a[0]) > 0 for a, b in zip(levels, levels[1:]))
        assert s["asks"][0][0] > s["bids"][0][0]
    else:
        assert s["status"] == "UNKNOWN" and not s["bids"] and not s["asks"]
        assert s["reason"] in {"NO_PREVIOUS", "HALTED", "STALE", "EMPTY_SIDE", "LOCKED_OR_CROSSED"}
        if s["reason"] == "STALE":
            assert s["age_ps"] > 60 * 10**12


def load(input_dir, kit):
    expected = {}
    for symbol in SYMBOLS:
        root = input_dir / symbol
        for basename, label in (("orders.csv", "orders_sha256"), ("snapshots.jsonl", "snapshots_sha256")):
            assert sha256((root / basename).read_bytes()).hexdigest() == kit[symbol][label]
        snapshots = [json.loads(x) for x in (root / "snapshots.jsonl").read_text().splitlines()]
        by_bound = index(snapshots, "bound_ns")
        assert set(by_bound) == {s * 10**9 + d * 10**6 for s, d in product(SIGNALS, DELAYS)}
        for s in snapshots:
            snapshot_rules(s, symbol)
        orders = index(records(root / "orders.csv")[1], "case_id")
        assert len(orders) == 864
        for s, side, n, offset, delay in product(SIGNALS, ("BUY","SELL"), QUANTITIES, OFFSETS, DELAYS):
            order_id = f"{symbol}-{s}-{side}-{n}-{offset}"
            key = f"{order_id}-{delay}"
            begin, end = s * 10**9, s * 10**9 + delay * 10**6
            sig, arr = by_bound[begin], by_bound[end]
            bound = order_limit(sig, side, offset)
            required = dict(case_id=key, order_id=order_id, symbol=symbol, signal_ns=str(begin), arrival_ns=str(end),
                            delay_ms=str(delay), side=side, shares=str(n), offset_bp=str(offset),
                            limit_1e4=str(bound) if bound is not None else "")
            assert orders[key] == required, ("order fields", key)
            expected[key] = required, sig, arr, calculate(required, sig, arr)
    return expected


def maybe_number(text):
    return F(text) if text != "" else None


def verify_fills(path, expected):
    fields, cases = records(path)
    assert fields == FIELDS and [r["case_id"] for r in cases] == sorted(expected)
    for row in cases:
        key = row["case_id"]
        observed = (row["status"], *(maybe_number(row[f]) for f in fields[2:-1]), row["reason"])
        assert observed == expected[key][3], ("fills", key, observed, expected[key][3])


def account_values(order, arrival, fill):
    _, q, _, gross, fee, _, _ = fill
    buy = order["side"] == "BUY"
    size = int(order["shares"])
    mark = quote_mid(arrival)
    cash = usd(int(order["limit_1e4"])) * size * (1 + FEE) if buy else F(0)
    held = 0 if buy else size
    end = q if buy else held - q
    released = cash - gross - fee if buy else F(0)
    after_cash = released if buy else F(0)
    pending = F(0) if buy else gross - fee
    before_nav = cash + held * mark
    after_nav = after_cash + end * mark + pending
    price_effect = (1 if buy else -1) * (q * mark - gross)
    assert after_nav - before_nav == price_effect - fee
    return dict(mark_usd=mark, initial_shares=held, initial_settled_usd=cash,
                initial_reserved_usd=cash, final_shares=end, final_settled_usd=after_cash,
                final_unsettled_usd=pending, released_reserve_usd=released,
                initial_nav_usd=before_nav, final_nav_usd=after_nav, nav_change_usd=after_nav-before_nav,
                mark_effect_usd=price_effect, fee_usd=fee)


ACCOUNT = ("case_id", "status", "reason", "basis", "side", "requested_shares", "mark_usd", "initial_shares",
           "initial_settled_usd", "initial_reserved_usd", "initial_nav_usd", "final_shares", "final_settled_usd",
           "final_unsettled_usd", "released_reserve_usd", "final_nav_usd", "nav_change_usd", "mark_effect_usd",
           "fee_usd")


def verify_ledger(out, expected):
    def row_source(name, keys):
        fields, rows = records(out / name)
        assert fields == ACCOUNT and [r["case_id"] for r in rows] == sorted(keys), name
        return index(rows, "case_id")
    main_rows = row_source("ledger.csv", expected)
    visible = row_source("visible_ledger.csv", [k for k, e in expected.items() if e[3][-1] == "DEPTH"])
    for key, (order, signal, arrival, fill) in expected.items():
        status, _, _, _, _, _, reason = fill
        base = dict(case_id=key, status=status, reason=reason, side=order["side"], requested_shares=order["shares"])
        row = main_rows[key]
        for col, value in base.items():
            assert row[col] == value, ("ledger labels", key, col)
        if status != "UNKNOWN":
            assert row["basis"] == "FINAL", key
            want = account_values(order, arrival, fill)
        else:
            assert row["basis"] == "UNRESOLVED", key
            shares = int(order["shares"]) if order["side"] == "SELL" else 0
            limit = order_limit(signal, order["side"], int(order["offset_bp"]))
            initial = F(0) if order["side"] == "SELL" else (
                usd(limit) * int(order["shares"]) * (1 + FEE) if limit is not None else None
            )
            mark = quote_mid(arrival) if reason == "DEPTH" else None
            nav = None if shares and mark is None else (
                initial + shares * mark if shares else initial
            )
            want = dict.fromkeys(ACCOUNT[6:])
            want.update(mark_usd=mark, initial_shares=shares, initial_settled_usd=initial,
                        initial_reserved_usd=initial, initial_nav_usd=nav)
            if reason == "DEPTH":
                shadow = visible[key]
                assert shadow["basis"] == "VISIBLE_ONLY", key
                for col, value in base.items():
                    assert shadow[col] == value, ("visible ledger labels", key, col)
                for col, value in account_values(order, arrival, fill).items():
                    assert maybe_number(shadow[col]) == value, ("visible cash/NAV", key, col)
        for col, value in want.items():
            assert maybe_number(row[col]) == value, ("cash/NAV", key, col, row[col], value)
    print("PASS 2592 ledger keys, exact inventory, reserve, pending, fee and NAV")
    print(f"PASS {len(visible)} separate visible-only balances without final-account claim")


def verify_summary(out, expected):
    groups, statuses, unknown = {}, Counter(), Counter()
    for order, _, _, fill in expected.values():
        status, reason = fill[0], fill[-1]
        group = groups.setdefault((order["symbol"], int(order["delay_ms"])), Counter())
        statuses[status] += 1
        group["cases"] += 1
        group[status.lower() if status != "UNKNOWN" else "unknown_" + reason.lower()] += 1
        if status != "UNKNOWN":
            group["final_balances"] += 1
        else:
            unknown[reason] += 1
            if reason == "DEPTH":
                group["visible_balances"] += 1
    labels = ("cases", "full", "partial", "reject", "unknown_depth", "unknown_signal", "unknown_arrival",
              "final_balances", "visible_balances")
    header, rows = records(out / "coverage.csv")
    assert header == ("symbol", "delay_ms", *labels)
    assert [(r["symbol"], int(r["delay_ms"])) for r in rows] == sorted(groups)
    for row in rows:
        key = row["symbol"], int(row["delay_ms"])
        assert all(int(row[c]) == groups[key][c] for c in labels), ("coverage", key)
    report = json.loads((out / "status.json").read_text())
    assert report == dict(status="PASS", cases=len(expected), classifications=dict(statuses), unknown=dict(unknown),
                          final_balances=len(expected) - statuses["UNKNOWN"], visible_balances=unknown["DEPTH"],
                          diagnostics=[])
    print("PASS nine coverage groups and receipt agree with independently reconstructed classifications")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    kit = index(records(args.repo / "research/hq_reviews/r23/kit.csv")[1], "symbol")
    expected = load(args.input, kit)
    verify_fills(args.output / "fills.csv", expected)
    verify_ledger(args.output, expected)
    verify_summary(args.output, expected)
    print("PASS 2592 independent keys and fills, six official prepared SHA-256")
    print("PASS statuses", dict(sorted(Counter(x[3][0] for x in expected.values()).items())))
    for symbol in SYMBOLS:
        print("PASS", symbol, dict(sorted(Counter(x[3][0] for x in expected.values() if x[0]["symbol"] == symbol).items())))


if __name__ == "__main__":
    main()
