"""Единственное соединение пяти разрешенных результатов R23."""

import csv
import io
import sys
from collections import Counter, defaultdict
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r186 import feed


def require(test, label):
    if not test:
        raise ValueError(f"STOP {label}")


def table(file):
    with (feed.HERE.parent / file).open(encoding="utf-8", newline="") as src:
        items = {}
        for row in csv.DictReader(src):
            key = row["case_id"]
            require(key and key not in items, key)
            items[key] = row
        return items


def combine(case, cost, fill, book, partial, m0):
    key = case["case_id"]
    status = case["status"]
    unknown = status == "UNKNOWN"
    require(
        unknown == (partial is not None)
        and case["reason"] == ("DEPTH" if unknown else ""),
        key,
    )
    require(cost["scope"] == ("VISIBLE_ONLY" if unknown else "COMPLETE"), key)
    require(book["basis"] == ("UNRESOLVED" if unknown else "FINAL"), key)
    record = book
    if unknown:
        require(partial["basis"] == "VISIBLE_ONLY" and not book["final_nav_usd"], key)
        require(
            all(partial[k] == book[k] for k in book if k != "basis" and book[k]), key
        )
        record = partial
    require(
        all(
            (case["status"], case["reason"]) == (r["status"], r["reason"])
            for r in (cost, fill, book)
        ),
        key,
    )
    require(
        case["shares"] == record["requested_shares"] and case["side"] == record["side"],
        key,
    )
    require(
        int(case["arrival_ns"]) - int(case["signal_ns"])
        == int(case["delay_ms"]) * 1_000_000,
        key,
    )
    require(case["q_lo"] == cost["visible_shares"] == fill["visible_shares"], key)
    n, q, hi = map(int, (case["shares"], case["q_lo"], case["q_hi"]))
    require(
        0 <= q <= hi <= n
        and (q != hi) == unknown
        and (q == 0) == (status == "REJECT")
        and (q == n) == (status == "FULL"),
        key,
    )
    d = {"BUY": 1, "SELL": -1}[case["side"]]
    fee = Q(cost["fee_usd"])
    gross = Q(fill["gross_usd"])
    ma = Q(record["mark_usd"])
    require(fee == Q(fill["fee_usd"]) == Q(record["fee_usd"]) == gross * 3 / 10000, key)
    price = Q(cost["pre_fee_usd"])
    total = Q(cost["total_usd"])
    require(
        price
        == d * (gross - q * m0)
        == sum(Q(cost[f + "_usd"]) for f in ("movement", "spread", "depth")),
        key,
    )
    movement = d * q * (ma - m0)
    require(movement == Q(cost["movement_usd"]), key)
    require(total == price + fee == movement - Q(record["nav_change_usd"]), key)
    if q:
        v = Q(fill["vwap_usd"])
        require(m0 > 0 and ma > 0 and v * q == gross, key)
        require(
            Q(cost["slippage_bps_arrival"])
            == Q(case["bp"])
            == d * 10000 * (v - ma) / ma,
            key,
        )
        require(Q(cost["total_bps_signal"]) == 10000 * total / (q * m0), key)
    else:
        require(
            gross == total == 0
            and not (
                fill["vwap_usd"]
                or cost["slippage_bps_arrival"]
                or cost["total_bps_signal"]
            ),
            key,
        )
    values = case | record | cost | fill | {"signal_mid_usd": m0, "arrival_mid_usd": ma}
    return {f: values[f] for f in feed.FIELDS}


def prepare():
    orders, costs, fills, books, visible = map(table, feed.INPUTS)
    require(orders.keys() == costs.keys() == fills.keys() == books.keys(), "case_id")
    require(
        visible.keys() == {k for k, r in orders.items() if r["status"] == "UNKNOWN"},
        "visible",
    )
    # В архивном счете обе оценки даны по середине при приходе
    # Для нулевой задержки это также середина при сигнале
    mid = {
        r["order_id"]: Q(books[k]["mark_usd"])
        for k, r in orders.items()
        if r["delay_ms"] == "0"
    }
    rows = [
        combine(row, costs[k], fills[k], books[k], visible.get(k), mid[row["order_id"]])
        for k, row in sorted(orders.items())
    ]
    counts = Counter(r["status"] for r in rows)
    require(counts == dict(FULL=2025, PARTIAL=288, REJECT=28, UNKNOWN=251), "R23")
    grid = defaultdict(list)
    for r in rows:
        grid[r["order_id"]].append(r)
    require(len(grid) == 864, "orders")
    for key, group in grid.items():
        require(sorted(int(r["delay_ms"]) for r in group) == [0, 100, 1000], key)
        for f in (
            "signal_mid_usd",
            "signal_ns",
            "side",
            "symbol",
            "shares",
            "offset_bp",
        ):
            require(len({r[f] for r in group}) == 1, key)
    dest = io.StringIO()
    writer = csv.DictWriter(dest, fieldnames=feed.FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    print("coverage", len(grid), len(rows), dict(counts))
    return dest.getvalue().encode()


if __name__ == "__main__":
    data = prepare()
    if sys.argv[1:] == ["--write"]:
        with feed.SHARED.open("xb") as file:
            file.write(data)
    else:
        require(len(sys.argv) == 1 and data == feed.SHARED.read_bytes(), "shared")
