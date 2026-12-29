"""Совместный разбор полных месяцев архивных опытов США без пересчета решений"""

import csv
import sys
from collections import Counter, defaultdict
from decimal import Decimal as D
from decimal import getcontext
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
HQ = ROUND.parent
getcontext().prec = 64
YEARS = ("2019", "2020", "2021")
PAIRS = ("B-M", "B-H", "H-M")
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
RATES = (0, 3, 5, 10, 25, 50)
DELTA = D("1.005").ln() * 10000 / 12


def check(ok, *why):
    if not ok:
        raise ValueError(why)


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        data = list(csv.DictReader(file))
    check(data and all(None not in r and None not in r.values() for r in data), str(path))
    return data


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        dst = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        dst.writeheader()
        dst.writerows(rows)


def results(role, name):
    return read(ROUND / "results" / role / "output" / (name + ".csv"))


def unique(items, fields, domain):
    result = {tuple(r[s] for s in fields): r for r in items}
    check(len(result) == len(items) and set(domain) == result.keys(), fields, "keys")
    return result


def near(value, reference, *info):
    check(abs(D(value) - D(reference)) < D("1e-10"), *info, value, reference)


def dec(v):
    return D(v.numerator) / v.denominator


def logbp(v):
    return dec(v).ln() * 10000


def fmt(x):
    return f"{x:.12f}"


def drawdown(values):
    high = values[0]
    worst = Q(0)
    for v in values:
        check(v > 0, "NAV")
        high = max(high, v)
        worst = max(worst, (high - v) / high)
    return worst


def account(year, model, months, packets, days, fees_table):
    key = year, model
    path = days[key]
    grid = sorted(path)
    check(
        grid == list(path) and grid[0] == f"{int(year) - 1}-12-31" and grid[-1] == year + "-12-31",
        key,
        "calendar",
    )
    boundaries = [grid[0]]
    trades = {}
    cash = {}
    rest = {}
    early = Q(0)
    unknown = Q(0)
    missing = 0
    for i in range(1, 13):
        k = year, model, str(i)
        r, b = months[k], packets[k]
        series = [d for d in grid if d.startswith(f"{year}-{i:02d}-")]
        check(
            len(series) == int(r["transitions"])
            and series[0] == b["execution"]
            and r["start"] == b["start"] == boundaries[-1]
            and r["end"] == b["end"] == series[-1],
            k,
        )
        boundaries.append(series[-1])
        for prefix, d in zip(("start", "end"), boundaries[-2:], strict=True):
            pieces = tuple(
                Q(r[f"{prefix}_{s}_usd"])
                for s in ("settled_cash", "unsettled_sales", "dividend_receivables", "marked_positions")
            )
            check(
                sum(pieces) == Q(r[prefix + "_nav_usd"]) == path[d]
                and rest.setdefault(d, pieces) == pieces
                and min(pieces) >= 0,
                k,
                d,
            )
        check(Q(b["signal_cash_usd"]) == rest[r["start"]][0], k, "cash")
        fee = Q(b["fees_usd"])
        nominal = Q(b["gross_usd"])
        pre = path[series[0]] + fee
        check(
            nominal == Q(b["buy_usd"]) + Q(b["sell_usd"])
            and fee == nominal * Q(3, 10000)
            and pre == Q(b["pre_proxy_usd"])
            and int(b["recorded"]) + int(b["missing"]) == int(b["submitted"]),
            k,
        )
        trades[series[0]] = nominal
        missing += int(b["missing"])
        if b["strict_status"] == "OK":
            check(i == 1 and pre == 100000, k, "initial")
            early += nominal / pre
        else:
            check(i > 1 and b["strict_status"] == "UNKNOWN", k, "denominator")
            unknown += nominal / pre
        cash[series[0]] = b["start"], Q(b["signal_cash_usd"]), Q(b["buy_limits_usd"])
    check(sum(int(months[year, model, str(i)]["transitions"]) for i in range(1, 13)) == len(grid) - 1, key)
    monthly = [path[d] for d in boundaries]
    growth = [v / u for u, v in zip(monthly, monthly[1:])]
    check(monthly[0] == 100000 and monthly[-1] == monthly[0] * multiply(growth), key, "chain")
    altered = {}
    for convention, remove in (("no_rights", (2,)), ("no_sales", (1,)), ("neither", (1, 2))):
        values = [path[d] - sum(rest[d][i] for i in remove) for d in boundaries]
        check(min(values) > 0, key, convention)
        altered[convention] = values[-1] / values[0]
    fees = {}
    # Только арифметика на сохраненных денежных статьях. Счета не перестраиваются
    for bp in RATES:
        shifted = []
        gaps = {}
        volume = Q(0)
        for day in grid:
            if day in cash:
                signal, balance, need = cash[day]
                gaps[signal] = balance + volume * Q(3 - bp, 10000) - need * Q(10000 + bp, 10000)
                volume += trades[day]
            shifted.append(path[day] + volume * Q(3 - bp, 10000))
        check(bp != 3 or shifted == list(path.values()), key, bp, "archive")
        first = next((d for d in gaps if gaps[d] < 0), None)
        fees[bp] = (shifted[-1] / shifted[0], drawdown(shifted))
        fees_table.append(
            dict(
                year=year,
                model=model,
                fee_bp=bp,
                end_usd=dec(shifted[-1]),
                dd_q=fees[bp][1],
                min_reserve_margin_usd=dec(min(gaps.values())),
                first_model_deficit=first,
                at_first_usd=dec(gaps[first]) if first else "",
                actual_cash="UNKNOWN",
            )
        )
    return dict(
        raw=monthly[-1] / monthly[0],
        growth=growth,
        dd=fees[3][1],
        dd_month=drawdown(monthly),
        initial=sum(trades.values()) / 100000,
        proved=early,
        proxy=unknown,
        missing=missing,
        fees=fees,
        adjusted=altered,
    )


def multiply(seq):
    x = Q(1)
    for v in seq:
        x *= v
    return x


def interval(pop):
    total = sum(pop.values())
    ordered = sorted(pop.items())

    def at(index):
        for v, n in ordered:
            if index < n:
                return v
            index -= n
        raise IndexError(index)

    def quantile(p):
        j, r = divmod((total - 1) * p, 40)
        return (at(j) * (40 - r) + at(j + 1) * r) / 40

    return quantile(1), quantile(39)


def effect(mean, low, high):
    if mean >= DELTA and low > 0:
        return "POSITIVE"
    if mean <= -DELTA and high < 0:
        return "CONTROL"
    if low > -DELTA and high < DELTA:
        return "EQUIVALENT"
    return "UNCERTAIN"


def distribution(ratios, length, indices):
    # Точные отношения для круговых блоков. Равные произведения сохраняют кратности
    block = [multiply((ratios * 2)[i : i + length]) for i in range(12)]
    by_start = [logbp(v) for v in block]

    def make(counter):
        values = Counter()
        for starts, count in counter.items():
            value = sum(by_start[i] for i in starts) / 12
            values[value] += count
        return interval(values)

    exact = make(Counter(tuple(sorted(s)) for s in product(range(12), repeat=12 // length)))
    mc = make(indices[length])
    return mc, exact


def check_draws():
    data = read(HQ / "r68/shared/starts_12.csv")
    samples = {k: Counter() for k in (3, 6, 12)}
    for r in data:
        samples[int(r["block"])][tuple(sorted(map(int, r["starts"].split())))] += 1
    check(all(sum(c.values()) == 10000 for c in samples.values()), "draws")
    return samples


def calculate(key, books, panels, old, starts, spreads):
    year, pair = key
    x, y = [books[year, m] for m in pair.split("-")]
    ast, limits, screen, money, cost = [p[key] for p in panels]
    check(all(p[key]["status"] == "OK" for p in panels), key, "status")
    ratios = [u / v for u, v in zip(x["growth"], y["growth"], strict=True)]
    average = logbp(x["raw"] / y["raw"]) / 12
    near(sum(map(logbp, ratios)) / 12, average, key, "chain")
    near(old[key]["log_diff_bp"], average * 12, key, "R94")
    for r in (ast, screen, money, cost):
        near(r["mean_bp"], average, key, "mean")
    for length in (3, 6, 12):
        mc, exact = distribution(ratios, length, starts)
        if length == 12:
            for v in mc + exact:
                near(v, average, key, "degenerate")
        row = dict(
            year=year,
            pair=pair,
            block=length,
            mean_bp=fmt(average),
            mc_low_bp=fmt(mc[0]),
            mc_high_bp=fmt(mc[1]),
            exact_low_bp=fmt(exact[0]),
            exact_high_bp=fmt(exact[1]),
            mc_case=effect(average, *mc) if length < 12 else "DEGENERATE",
            exact_case=effect(average, *exact) if length < 12 else "DEGENERATE",
        )
        spreads.append(row)
        if length == 6:
            primary = row
            for name in ("mc", "exact"):
                for side in ("low", "high"):
                    near(ast[name + "6_" + side + "_bp"], row[name + "_" + side + "_bp"], key, name, side)
            check(row["mc_case"] == ast["effect_case"], key, "class")
    for values, flag in (
        ([v for v in ratios if v > 1], "left_positive_months"),
        ([v for v in ratios if v < 1], "left_negative_months"),
        ([v for v in ratios if v == 1], "equal_months"),
    ):
        check(len(values) == int(screen[flag]), key, flag)
    dd = x["dd"] - y["dd"]
    start = x["initial"] - y["initial"]
    proxy = x["proved"] - y["proved"] + x["proxy"] - y["proxy"]
    check(
        Q(old[key]["turnover_gap_q"]) == start == Q(limits["turnover_start_diff_q"])
        and proxy == Q(limits["turnover_proxy_diff_q"])
        and limits["strict_turnover_status"] == "UNKNOWN"
        and int(limits["proxy_within_25"]) == int(proxy <= Q(1, 4)),
        key,
        "turnover",
    )
    check(
        all(dd == Q(r["dd_diff_q"]) for r in (limits, screen, cost))
        and dd == Q(old[key]["dd_gap_q"])
        and int(limits["dd_within_5"]) == int(dd <= Q(1, 20))
        and x["dd_month"] - y["dd_month"] == Q(screen["monthly_dd_diff_q"]),
        key,
        "drawdowns",
    )
    for k in x["adjusted"]:
        near(money[k + "_bp"], logbp(x["adjusted"][k] / y["adjusted"][k]) / 12, key, k)
    fees = logbp(x["fees"][10][0] / y["fees"][10][0]) / 12
    near(cost["mean_10_bp"], fees, key, "10 bp")
    check(
        int(cost["missing_left"]) == x["missing"]
        and int(cost["missing_right"]) == y["missing"]
        and Q(cost["dd_10_diff_q"]) == x["fees"][10][1] - y["fees"][10][1],
        key,
        "charges",
    )
    return dict(
        year=year,
        pair=pair,
        mean_bp=fmt(average),
        threshold_bp=fmt(DELTA),
        mc6_low_bp=primary["mc_low_bp"],
        mc6_high_bp=primary["mc_high_bp"],
        effect=ast["effect_case"],
        positive_months=screen["left_positive_months"],
        dd_gap_pp=fmt(100 * dec(dd)),
        monthly_dd_gap_pp=fmt(100 * dec(x["dd_month"] - y["dd_month"])),
        initial_turnover_gap_pp=fmt(100 * dec(start)),
        proxy_turnover_gap_pp=fmt(100 * dec(proxy)),
        strict_turnover="UNKNOWN",
        neither_bp=fmt(D(money["neither_bp"])),
        charge_10_bp=fmt(fees),
        missing_left=x["missing"],
        missing_right=y["missing"],
        s01="UNKNOWN",
    )


def inputs():
    source = ROUND / "shared"
    domain = list(product(YEARS, "HBM", map(str, range(1, 13))))
    months, packets = [
        unique(read(source / f"{name}.csv"), ("year", "model", "month"), domain)
        for name in ("months", "packets")
    ]
    days = defaultdict(dict)
    for r in read(HQ / "r94/shared/days.csv"):
        grid = days[r["year"], r["model"]]
        check(r["date"] not in grid, r)
        grid[r["date"]] = Q(r["nav_usd"])
    check(all(days[y, m].keys() == days[y, "H"].keys() for y, m in product(YEARS, "BM")), "calendar")
    costs = []
    books = {(y, m): account(y, m, months, packets, days, costs) for y, m in product(YEARS, "HBM")}
    return books, costs, check_draws()


def match_details(books, costs):
    monthly = unique(
        results("sol_2", "months"),
        ("year", "pair", "month"),
        product(YEARS, PAIRS, map(str, range(1, 13))),
    )
    limits = unique(
        results("sol_1", "attainment"),
        ("year", "pair", "dependence", "radius_q"),
        product(YEARS, PAIRS, ("COMMON", "INDEPENDENT"), ("0", "1/100", "1/20", "1/10", "1/4")),
    )
    for year, pair in product(YEARS, PAIRS):
        x, y = [books[year, m] for m in pair.split("-")]
        for i, (u, v) in enumerate(zip(x["growth"], y["growth"], strict=True), 1):
            k = year, pair, str(i)
            check(u / v == Q(monthly[k]["ratio_q"]), k, "monthly")
            near(monthly[k]["diff_bp"], logbp(u / v), k, "contribution")
        for label in ("0", "1/100", "1/20", "1/10", "1/4"):
            e = Q(label)
            fixed = x["proved"] - y["proved"]
            for mode in ("COMMON", "INDEPENDENT"):
                k = year, pair, mode, label
                gaps = [
                    fixed + x["proxy"] / (1 + a) - y["proxy"] / (1 + b)
                    for a, b in product((-e, e), repeat=2)
                    if mode == "INDEPENDENT" or a == b
                ]
                check(
                    (min(gaps), max(gaps))
                    == tuple(Q(limits[k]["turnover_" + t + "_q"]) for t in ("lower", "upper")),
                    k,
                    "gap",
                )
    funding = unique(
        results("sol_4", "funding"), ("year", "model", "rate_bp"), product(YEARS, "HBM", map(str, RATES))
    )
    for row in costs:
        k = row["year"], row["model"], str(row["fee_bp"])
        result = funding[k]
        check(
            Q(result["minimum_known_margin_usd_exact"]) == row["min_reserve_margin_usd"]
            and result["first_known_deficit_signal"] == (row["first_model_deficit"] or "")
            and result["spendability"] == row["actual_cash"],
            k,
            "cash",
        )
        if row["first_model_deficit"]:
            check(Q(result["first_deficit_usd_exact"]) == -row["at_first_usd"], k, "deficit")


def assemble(out):
    keys = list(product(YEARS, PAIRS))
    source = read(HQ / "r94/acceptance/output/comparison.csv")
    old = unique([r for r in source if r["window"] == "YEAR"], ("year", "pair"), keys)
    panels = [unique(results(role, "panel"), ("year", "pair"), keys) for role in ROLES]
    books, costs, starts = inputs()
    match_details(books, costs)
    spreads = []
    joint = [calculate(key, books, panels, old, starts, spreads) for key in keys]
    average = []
    for pair in PAIRS:
        effects = [D(r["mean_bp"]) for r in joint if r["pair"] == pair]
        average.append(
            dict(
                pair=pair,
                mean_bp=fmt(sum(effects) / 3),
                min_bp=fmt(min(effects)),
                max_bp=fmt(max(effects)),
                pooled_interval="NOT_CALCULATED",
                s01="UNKNOWN",
            )
        )
    out.mkdir()
    for name, rows in [
        ("comparison", joint),
        ("intervals", spreads),
        ("charges", costs),
        ("years", average),
    ]:
        write(out, name, rows)
    print(
        "R95",
        len(joint),
        "сравнений,",
        len(spreads),
        "интервалов по блокам,",
        len(costs),
        "проверок ставок",
    )


if __name__ == "__main__":
    assemble(Path(sys.argv[1]))
