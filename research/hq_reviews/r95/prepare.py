"""Входы R95 из годовых архивов США. Окно месяца и пакет имеют разные даты"""

import csv
import sys
from collections import defaultdict
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
YEARS = ("2019", "2020", "2021")
FIELDS = (
    "nav_usd",
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)
DRAW_HASH = "15c99dc2b4fa4a2a87ef1eaa261a4d3a667e7ce9d6401636e549db1f36d8d3cd"


def guard(test, *context):
    if not test:
        raise ValueError(context)


def rows(path):
    with path.open(newline="", encoding="utf-8") as src:
        items = list(csv.DictReader(src))
    guard(items and all(None not in r and None not in r.values() for r in items), path, "schema")
    return items


def key(r):
    return r["year"], r["model"]


def index(items, field):
    result = {(*key(r), r[field]): r for r in items}
    guard(len(items) == len(result), field, "duplicate")
    return result


def emit(target, items):
    with target.open("w", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(items[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(items)


def check_starts(draws):
    lookup = {(int(r["block"]), int(r["draw"])): list(map(int, r["starts"].split())) for r in draws}
    guard(len(draws) == len(lookup) == 30000, "count")
    for block, draw in product((3, 6, 12), range(10000)):
        values = lookup.get((block, draw), [])
        guard(len(values) == 12 // block and all(0 <= i < 12 for i in values), block, draw)


def dates(year, grid):
    guard(
        grid == sorted(set(grid)) and grid[0] == f"{int(year) - 1}-12-31" and grid[-1] == f"{year}-12-31",
        year,
        "range",
    )
    bounds = [grid[0]]
    for m in range(1, 13):
        selected = [d for d in grid if d.startswith(f"{year}-{m:02}-")]
        guard(selected, year, m, "missing month")
        bounds.append(selected[-1])
    guard(all(d.startswith(year + "-") for d in grid[1:]), year, "foreign day")
    return bounds


def reserve(orders):
    total = Q()
    for r in orders:
        qty = int(r["submitted_signed"])
        limit = Q(r["limit_usd"])
        guard(qty and limit > 0 and r["side"] == ("BUY" if qty > 0 else "SELL"), r["execution"], "side")
        if qty > 0:
            total += qty * limit
    return total


def account(r):
    amounts = [Q(r[k]) for k in FIELDS]
    guard(
        amounts[0] > 0 and min(amounts[1:]) >= 0 and sum(amounts[1:]) == amounts[0],
        key(r),
        r["date"],
        "articles",
    )
    return amounts


def prepare(out):
    starts = HQ / "r68/shared/starts_12.csv"
    guard(sha256(starts.read_bytes()).hexdigest() == DRAW_HASH, "draw hash")
    check_starts(rows(starts))
    daily = index(rows(HQ / "r70/archive/daily.csv"), "date")
    controls = index(rows(HQ / "r94/shared/days.csv"), "date")
    guard(len(daily) == 2280 and daily.keys() == controls.keys(), "ledger")
    grid = defaultdict(list)
    for k, r in daily.items():
        guard(account(r)[0] == Q(controls[k]["nav_usd"]), k)
        grid[key(r)].append(r["date"])
    yearly = {key(r): r for r in rows(HQ / "r94/shared/windows.csv") if r["window"] == "YEAR"}
    signals = index(rows(HQ / "r70/archive/signals.csv"), "signal")
    batches = index(rows(HQ / "r78/shared/batches.csv"), "signal")
    orders = defaultdict(list)
    for r in rows(HQ / "r91/results/sol_4/output/submissions.csv"):
        orders[*key(r), r["signal"]].append(r)
    guard(len(signals) == 108 and signals.keys() == batches.keys() == orders.keys(), "batches")
    months, packets = [], []
    for y, m in product(YEARS, "HBM"):
        days = grid[y, m]
        guard(days == grid[y, "H"], y, m, "unmatched")
        dates_m = dates(y, days)
        yr = yearly[y, m]
        guard(
            (yr["start"], yr["end"]) == (dates_m[0], dates_m[-1])
            and Q(yr["start_usd"]) == Q(daily[y, m, dates_m[0]]["nav_usd"]) == 100000
            and Q(yr["end_usd"]) == Q(daily[y, m, dates_m[-1]]["nav_usd"]),
            y,
            m,
            "bounds",
        )
        for i, (a, b) in enumerate(zip(dates_m, dates_m[1:]), 1):
            ident = (y, m, a)
            start, end = daily[ident], daily[y, m, b]
            signal, batch, submitted = signals[ident], batches[ident], orders[ident]
            ex = batch["execution"]
            guard(
                ex == days[days.index(a) + 1] <= b and all(r["execution"] == ex for r in submitted),
                ident,
                "time",
            )
            guard(all(Q(signal[k]) == Q(start[k]) for k in FIELDS[:-1]), ident, "signal")
            done = [r for r in submitted if r["recorded"] == "1"]
            gross = Q(batch["gross_usd"])
            fees = Q(batch["fees_usd"])
            guard(
                gross
                == sum(Q(r["nominal_usd"]) for r in done)
                == Q(batch["buy_usd"]) + Q(batch["sell_usd"])
                and gross * Q(3, 10000) == fees == sum(Q(r["fee_usd"]) for r in done),
                ident,
                "fills",
            )
            guard(
                Q(batch["pre_proxy_usd"])
                == Q(batch["nav_after_usd"]) + fees
                == Q(daily[y, m, ex]["nav_usd"]) + fees,
                ident,
                "proxy",
            )
            guard(batch["strict_status"] == ("OK" if i == 1 else "UNKNOWN"), ident, "strict")
            if i == 1:
                guard(Q(batch["pre_proxy_usd"]) == 100000, ident, "initial")
            common = dict(
                year=y,
                model=m,
                month=i,
                start=a,
                end=b,
                transitions=days.index(b) - days.index(a),
                submitted=len(submitted),
                recorded=len(done),
                missing=len(submitted) - len(done),
            )
            months.append(
                {
                    **common,
                    **{
                        prefix + "_" + k: r[k]
                        for prefix, r in (("start", start), ("end", end))
                        for k in FIELDS
                    },
                }
            )
            packets.append(
                dict(
                    **common,
                    execution=ex,
                    signal_cash_usd=signal["settled_cash_usd"],
                    buy_limits_usd=reserve(submitted),
                    buy_usd=batch["buy_usd"],
                    sell_usd=batch["sell_usd"],
                    gross_usd=gross,
                    fees_usd=fees,
                    nav_after_usd=batch["nav_after_usd"],
                    pre_proxy_usd=batch["pre_proxy_usd"],
                    strict_status=batch["strict_status"],
                )
            )
    guard(sum(r["submitted"] for r in months) == 1412 and sum(r["missing"] for r in months) == 25, "orders")
    out.mkdir()
    emit(out / "months.csv", months)
    emit(out / "packets.csv", packets)
    print("R95", len(months), "месяцев по книгам,", len(packets), "партий, 9 годовых счетов")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
