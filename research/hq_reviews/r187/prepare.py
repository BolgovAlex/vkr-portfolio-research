"""Выделить известную при решении часть уже опубликованной сетки R23."""

import csv
from fractions import Fraction as Q
import io
from math import floor, ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r186 import feed as source
from r187 import feed


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def limit(best, d, b):
    cents = best * (10000 + d * b) / 100
    return Q(floor(cents) if d == 1 else ceil(cents), 100)


def extract(rows):
    signals = {}
    for r in rows:
        if r["delay_ms"] != 0:
            continue
        sym, ns, side = k = feed.key(r)
        require(ns == r["arrival_ns"] and ns % 10**9 == 0 and r["q_lo"] > 0, k)
        d = {"BUY": 1, "SELL": -1}[side]
        mid = r["signal_mid_usd"]
        best = mid + d * r["spread_usd"] / r["q_lo"]
        require(mid == r["arrival_mid_usd"] and d * (best - mid) > 0, k)
        s = dict(
            signal_id=f"{sym}-{ns // 10**9}-{side}",
            symbol=sym,
            signal_ns=ns,
            side=side,
            mid_usd=mid,
            best_usd=best,
        )
        s.update({f"limit_{b}_usd": limit(best, d, b) for b in feed.OFFSETS})
        require(signals.setdefault(k, s) == s, k)
    return signals


def build():
    rows = source.cases()
    signals = extract(rows)
    require(len(signals) == 72 and len(rows) == 2592, "grid")
    unique = set()
    orders = {}
    for r in rows:
        k = feed.key(r)
        b = r["offset_bp"]
        ms = r["delay_ms"]
        n = r["shares"]
        s = signals[k]
        triple = (k, n, b, ms)
        require(
            triple not in unique
            and b in feed.OFFSETS
            and ms in feed.DELAYS
            and n in feed.SIZES,
            triple,
        )
        unique.add(triple)
        require(orders.setdefault((k, n, b), r["order_id"]) == r["order_id"], triple)
        require(
            r["signal_mid_usd"] == s["mid_usd"]
            and r["arrival_ns"] == s["signal_ns"] + ms * 10**6,
            triple,
        )
        price = s[f"limit_{b}_usd"]
        buy = r["side"] == "BUY"
        if r["q_lo"]:
            require((1 if buy else -1) * (price - r["vwap_usd"]) >= 0, triple)
        if buy:
            require(r["initial_reserved_usd"] == price * n * Q(10003, 10000), triple)
    require(len(set(orders.values())) == 864, "orders")
    out = io.StringIO()
    writer = csv.DictWriter(
        out, fieldnames=list(next(iter(signals.values()))), lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(signals[k] for k in sorted(signals))
    print("coverage 72 signals 288 tasks 864 orders 2592 cases")
    return out.getvalue().encode()


if __name__ == "__main__":
    data = build()
    if sys.argv[1:] == ["--write"]:
        with feed.SHARED.open("xb") as file:
            file.write(data)
    else:
        require(len(sys.argv) == 1 and data == feed.SHARED.read_bytes(), "shared")
