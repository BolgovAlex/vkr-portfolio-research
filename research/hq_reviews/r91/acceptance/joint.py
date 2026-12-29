"""Сборка экрана по архивным счетам США и пяти согласованным разделам"""

import csv
import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = HERE.parent
HQ = R.parent
YEARS = ("2019", "2020", "2021")
BOOKS = ("H", "B", "M")
PAIRS = ("B-H", "H-M", "B-M")
WINDOWS = ("YEAR", "CORE", *map(str, range(13)))


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def index(rows, columns, expected):
    by_key = {tuple(r[s] for s in columns.split()): r for r in rows}
    assert len(rows) == len(by_key) == expected, columns
    return by_key


def section(role, labels):
    columns = "year window " + ("pair" if labels == PAIRS else "model")
    data = index(read(R / "results" / role / "output" / "screen.csv"), columns, 135)
    assert list(data) == [(y, k, l) for y in YEARS for k in WINDOWS for l in labels], role
    return data


def close(got, want):
    assert abs(F(got) - F(want)) <= F(1, 10**9), (got, want)


def log_bp(ratio):
    with localcontext() as ctx:
        ctx.prec = 50
        return D(10000) * (D(ratio.numerator) / ratio.denominator).ln()


def check_drawdown(series, row):
    peak, high = series[0]
    depth = F(0)
    top = bottom = back = ""
    for date, value in series[1:]:
        if value >= high:
            peak, high = date, value
        dd = 1 - value / high
        if dd > depth:
            top, bottom, depth = peak, date, dd
    if depth:
        threshold = dict(series)[top]
        back = next((d for d, v in series if d > bottom and v >= threshold), "")
    close(row["max_drawdown_pct"], 100 * depth)
    assert (top, bottom, back) == tuple(row[c] for c in ("peak_date", "trough_date", "recovery_date")), (
        row,
        top,
        bottom,
        back,
    )


def orders(rows, item):
    executed = [r for r in rows if r["outcome"] == "FILLED" and r["fill_record"] == "PRESENT"]
    assert (len(rows), len(executed), len(rows) - len(executed)) == tuple(
        int(item[s]) for s in ("submitted", "recorded", "missing")
    )
    for side in ("BUY", "SELL"):
        assert F(item[side.lower() + "_usd"]) == sum(
            F(r["nominal_usd"]) for r in executed if r["side"] == side
        )
    assert F(item["fee_usd"]) == sum(F(r["fee_usd"]) for r in executed)


def combine():
    growth = section("astra", PAIRS)
    stocks = section("sol_1", PAIRS)
    capital = section("sol_2", BOOKS)
    cash = section("sol_3", BOOKS)
    trades = section("sol_4", BOOKS)
    windows = index(read(R / "shared/windows.csv"), "year period model", 117)
    daily = index(read(R / "results/sol_2/output/daily.csv"), "year date model", 2280)
    old = index(read(HQ / "r70/archive/daily.csv"), "year date model", 2280)
    counts = index(read(HQ / "r79/shared/sessions.csv"), "year date model", 2280)
    assert old.keys() == daily.keys() == counts.keys()
    held = defaultdict(set)
    assets = index(read(HQ / "r79/shared/holdings.csv"), "year date security_id", 10660)
    for (year, date, code), r in assets.items():
        for m in BOOKS:
            n = int(r["post_" + m])
            assert n >= 0 and (year, date, m) in daily
            if n:
                held[year, date, m].add(code)
    for key, r in daily.items():
        assert F(r["nav_usd"]) == F(old[key]["nav_usd"]) > 0
        assert int(counts[key]["positions"]) == len(held[key]) == int(old[key]["position_count"])
    submitted = read(HQ / "r70/results/sol_4/output/execution.csv")
    assert len(submitted) == 1412
    table = {}
    year_rows = []
    r90 = index(read(HQ / "r90/acceptance/output/pairs.csv"), "year period pair", 99)
    summaries = index(read(HQ / "r90/acceptance/output/accounts.csv"), "year period model", 99)
    for year in YEARS:
        dates = sorted(d for y, d, m in daily if y == year and m == "H")
        points = [[d, *[daily[year, d, m]["nav_usd"] for m in BOOKS]] for d in dates]
        panels = {}
        for w in WINDOWS:
            lo, hi = {"YEAR": (0, 12), "CORE": (1, 11)}.get(w, (w, w))
            start = windows[year, str(lo), "H"]["start"]
            end = windows[year, str(hi), "H"]["end"]
            a, b = dates.index(start), dates.index(end)
            assert b - a == sum(
                int(windows[year, str(i), "H"]["transitions"]) for i in range(int(lo), int(hi) + 1)
            )
            for items, labels in (
                (growth, PAIRS),
                (stocks, PAIRS),
                (capital, BOOKS),
                (cash, BOOKS),
                (trades, BOOKS),
            ):
                assert all(
                    (items[year, w, k]["start"], items[year, w, k]["end"]) == (start, end) for k in labels
                )
            books = {}
            pairs = {}
            for m in BOOKS:
                k = year, w, m
                row, components, flow = capital[k], cash[k], trades[k]
                series = [(d, F(daily[year, d, m]["nav_usd"])) for d in dates[a : b + 1]]
                assert F(row["start_usd"]) == series[0][1] and F(row["end_usd"]) == series[-1][1]
                check_drawdown(series, row)
                terms = ("cash_usd", "sales_usd", "rights_usd", "equity_usd")
                fields = (
                    "settled_cash_usd",
                    "unsettled_sales_usd",
                    "dividend_receivables_usd",
                    "marked_positions_usd",
                )
                amounts = [F(components[z]) for z in terms]
                assert amounts == [F(old[year, end, m][z]) for z in fields]
                assert sum(amounts) == F(components["nav_usd"]) == series[-1][1]
                activity = [
                    r
                    for r in submitted
                    if r["year"] == year and r["model"] == m and start < r["execution"] <= end
                ]
                orders(activity, flow)
                assert F(flow["fee_usd"]) == sum(
                    F(windows[year, str(i), m]["fee_usd"]) for i in range(int(lo), int(hi) + 1)
                )
                if w.isdigit() and 1 <= int(w) <= 11:
                    assert F(summaries[k]["change_usd"]) == series[-1][1] - series[0][1]
                books[m] = {**row, **components, **flow, "positions": len(held[year, end, m])}
            for p in PAIRS:
                k = year, w, p
                l, r = p.split("-")
                u, v = held[year, end, l], held[year, end, r]
                overlap = stocks[k]
                assert (len(u), len(v), len(u & v), len(u | v)) == tuple(
                    int(overlap[z]) for z in ("left_positions", "right_positions", "common", "union")
                )
                if u | v:
                    close(overlap["jaccard_pct"], F(100 * len(u & v), len(u | v)))
                else:
                    assert not overlap["jaccard_pct"]
                result = growth[k]
                x, y, z, t = [F(books[m][s]) for m in (l, r) for s in ("start_usd", "end_usd")]
                close(result["left_growth_bp"], log_bp(y / x))
                close(result["right_growth_bp"], log_bp(t / z))
                close(result["diff_bp"], log_bp(y * z / (x * t)))
                assert (x - z, y - t, y - t - x + z) == tuple(
                    F(result[s]) for s in ("start_gap_usd", "end_gap_usd", "change_gap_usd")
                )
                if w.isdigit() and 1 <= int(w) <= 11:
                    close(r90[k]["log_bp"], log_bp(y * z / (x * t)))
                pairs[p] = {**result, **overlap}
            panels[w] = dict(first=a, last=b, books=books, pairs=pairs)
        for p in PAIRS:
            for tag in ("diff_bp", "change_gap_usd"):
                vals = {w: D(panels[w]["pairs"][p][tag]) for w in WINDOWS}
                close(vals["CORE"], sum(vals[str(i)] for i in range(1, 12)))
                close(vals["YEAR"], vals["0"] + vals["CORE"] + vals["12"])
            annual = panels["YEAR"]["pairs"][p]
            core = panels["CORE"]["pairs"][p]
            year_rows.append(
                [
                    year,
                    p,
                    *[panels[w]["pairs"][p]["diff_bp"] for w in ("0", "CORE", "12", "YEAR")],
                    D(annual["diff_bp"]) - D(core["diff_bp"]),
                    annual["end_gap_usd"],
                    core["change_gap_usd"],
                ]
            )
        table[year] = dict(points=points, windows=panels)
    return table, year_rows


def build(out):
    data, rows = combine()
    out.mkdir()
    with (out / "annual.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(
            "year pair opening_bp core_bp closing_bp annual_bp edges_bp annual_gap_usd core_change_gap_usd".split()
        )
        writer.writerows(rows)
    template = (HERE / "viewer.html").read_text(encoding="utf-8")
    assert template.count("__DATA__") == template.count("__REFS__") == 1
    refs = json.loads((HERE / "inputs.json").read_text(encoding="utf-8"))["roles"]
    links = {r: s["commit"] for r, s in refs.items()}
    text = template.replace("__REFS__", json.dumps(links, sort_keys=True)).replace(
        "__DATA__", json.dumps(data, sort_keys=True, separators=(",", ":")).replace("<", "\\u003c")
    )
    (out / "portfolio.html").write_text(text, encoding="utf-8")
    print("R91 3 starts, 45 windows, 675 screen rows, 2280 balances, 1412 orders")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    build(Path(sys.argv[1]))
