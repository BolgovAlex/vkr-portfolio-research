"""Совместное сравнение по R94. Только опубликованные таблицы разработки"""

import csv
import sys
from collections import defaultdict
from decimal import Decimal as D
from decimal import getcontext
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
PAIRS = ("B-H", "H-M", "B-M")
YEARS = ("2019", "2020", "2021")
WINDOWS = ("YEAR", "CORE", *map(str, range(13)))
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
getcontext().prec = 60


def check(ok, *ctx):
    if not ok:
        raise ValueError(ctx)


def dec(v):
    return D(v.numerator) / v.denominator


def logbp(v):
    return 10000 * dec(v).ln()


def read(path):
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    check(rows and all(None not in r and None not in r.values() for r in rows), path)
    return rows


def role(i, name):
    return read(ROUND / "results" / ROLES[i] / "output" / (name + ".csv"))


def write(out, filename, rows):
    with (out / filename).open("w", encoding="utf-8", newline="") as file:
        dst = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        dst.writeheader()
        dst.writerows(rows)


def indexed(rows, keys, domain):
    result = {tuple(r[k] for k in keys): r for r in rows}
    check(len(rows) == len(result) and result.keys() == set(domain), keys, "coverage")
    return result


def leaders(scores):
    return {k for k in scores if scores[k] == max(scores.values())}


def sign(x):
    return "+" if x > 0 else "-" if x < 0 else "0"


def assess(row, ledger, orders):
    year, model, a, b = (row[k] for k in ("year", "model", "start", "end"))
    start, end = map(Q, (row["start_usd"], row["end_usd"]))
    path = {d: x for d, x in ledger[year, model].items() if a <= d <= b}
    check(
        list(path) == sorted(path) and path[a] == start and path[b] == end and min(path.values()) > 0, row
    )
    peak = start
    dd = {}
    for d, nav in path.items():
        peak = max(nav, peak)
        dd[d] = 1 - nav / peak
    attempts = [r for r in orders[year, model] if a < r["execution"] <= b]
    fills = [r for r in attempts if r["recorded"] == "1"]
    check(
        len(attempts) == int(row["submitted"])
        and len(fills) == int(row["recorded"])
        and len(attempts) - len(fills) == int(row["missing"]),
        year,
        model,
        a,
        "count",
    )
    gross = Q()
    for side in ("buy", "sell"):
        amount = sum((Q(r["nominal_usd"]) for r in fills if r["side"] == side.upper()), Q())
        check(amount == Q(row[side + "_usd"]), year, a, model, side)
        gross += amount
    check(
        sum(Q(r["fee_usd"]) for r in fills) == Q(row["fee_usd"]) == gross * Q(3, 10000),
        year,
        model,
        a,
        "fees",
    )
    base = (Q(row["cash_usd"]) + Q(row["equity_usd"])) / start
    sales = Q(row["sales_usd"]) / start
    rights = Q(row["rights_usd"]) / start
    check(base + sales + rights == end / start and min(sales, rights) >= 0, year, model, "articles")
    return dict(
        g=end / start,
        t=gross / start,
        d=max(dd.values()),
        daily=dd,
        path={d: x / start for d, x in path.items()},
        first=start,
        last=end,
        base=base,
        sales=sales,
        rights=rights,
        missing=int(row["missing"]),
        gross=gross,
        orders=len(attempts),
    )


def classify(a, b):
    if a == b:
        return "EQUAL"
    if all(x >= y for x, y in zip(a, b, strict=True)):
        return "LEFT"
    if all(x <= y for x, y in zip(a, b, strict=True)):
        return "RIGHT"
    return "TRADEOFF"


def value(x, s, r):
    return x["base"] + x["sales"] * s + x["rights"] * r


def extra_cost(x, y):
    # Равенство допустимо лишь при двух строго положительных капиталах
    gap = x["g"] - y["g"]
    delta = x["t"] - y["t"]
    if not delta:
        return ("COINCIDENT" if not gap else "PARALLEL_ORDER"), None
    c = gap / delta
    if c < 0:
        return "NEGATIVE_CROSSING", None
    level = x["g"] - c * x["t"]
    if level <= 0:
        return ("AT_CAPITAL_LIMIT" if not level else "ABOVE_CAPITAL_LIMIT"), None
    return ("TIE_AT_ZERO" if not c else "LEADER_SWITCH"), c


def probes():
    def book(g, t):
        return dict(g=Q(g), t=Q(t))

    for a, b, target in (
        ((1, 0), (1, 0), ("COINCIDENT", None)),
        ((1, 2), (1, 1), ("TIE_AT_ZERO", 0)),
        ((2, 2), (1, 1), ("AT_CAPITAL_LIMIT", None)),
        ((2, 3), (1, 1), ("LEADER_SWITCH", Q(1, 2))),
        ((1, 0), (2, 2), ("LEADER_SWITCH", Q(1, 2))),
        ((3, 2), (2, 2), ("PARALLEL_ORDER", None)),
        ((3, 2), (1, 1), ("ABOVE_CAPITAL_LIMIT", None)),
        ((1, 2), (2, 1), ("NEGATIVE_CROSSING", None)),
    ):
        check(extra_cost(book(*a), book(*b)) == target, "cost", a, b)
    idle = {m: book(1, 0) for m in "HBM"}
    check(
        cost_grid(
            idle,
            "test",
            "idle",
            [
                dict(kind="POINT", lower_q="0", upper_q="0", leaders="H=B=M"),
                dict(kind="OPEN_INTERVAL", lower_q="0", upper_q="", leaders="H=B=M"),
            ],
        )
        == "",
        "idle",
    )


def compare(key, models, panels):
    year, w, pair = key
    left, right = pair.split("-")
    x, y = models[left], models[right]
    days = x["path"].keys()
    check(days == y["path"].keys(), key, "common days")
    a, b = min(days), max(days)
    ast, front, draw, money, cost = [p[key] for p in panels]
    check(
        all((r["start"], r["end"], r["status"]) == (a, b, "OK") for r in (ast, front, draw, money, cost)),
        key,
    )
    for name, obj in (("left", x), ("right", y)):
        check(
            all(Q(r[f"growth_{name}_q"]) == obj["g"] for r in (ast, front, cost))
            and all(Q(r[f"dd_{name}_q"]) == obj["d"] for r in (front, draw))
            and all(Q(r[f"turnover_{name}_q"]) == obj["t"] for r in (front, cost))
            and int(cost["missing_" + name]) == obj["missing"],
            key,
            name,
        )
    dg, dd, dt = [x[c] - y[c] for c in ("g", "d", "t")]
    log = logbp(x["g"] / y["g"])
    check(
        abs(log - D(ast["growth_diff_bp"])) < D("1e-16")
        and sign(dg) == ast["growth_sign"]
        and abs(log - D(front["growth_diff_bp"])) < D("1e-9"),
        key,
        "growth",
    )
    decision = classify((dg, -dd, -dt), (0, 0, 0))
    check(decision == front["dominance"], key, "frontier")
    dd_gap = [x["daily"][d] - y["daily"][d] for d in days]
    rel = [x["path"][d] - y["path"][d] for d in days]
    behind = sum(g < 0 for g in rel)
    check(
        max(dd_gap) == Q(draw["max_daily_dd_gap_q"])
        and min(dd_gap) == Q(draw["min_daily_dd_gap_q"])
        and behind == int(draw["left_behind_days"])
        and sum(g > 0 for g in rel) == int(draw["right_behind_days"])
        and rel.count(0) == int(draw["equal_days"])
        and max(rel) == Q(draw["max_capital_gap_q"])
        and min(rel) == Q(draw["min_capital_gap_q"]),
        key,
        "daily",
    )
    lo = x["base"] - y["g"]
    hi = x["g"] - y["base"]
    corners = [value(x, s, r) - value(y, s, r) for s, r in product((0, 1), repeat=2)]
    signs = {sign(lo), sign(hi)}
    if lo <= 0 <= hi:
        signs.add("0")
    check(
        (lo, hi, dg, min(corners), max(corners))
        == tuple(Q(money[c + "_diff_q"]) for c in ("low", "high", "full", "shared_low", "shared_high"))
        and set(money["sign_set"].split(",")) == signs,
        key,
        "cash",
    )
    kind, root = extra_cost(x, y)
    check(
        kind == cost["cost_case"] and (Q(cost["crossing_q"]) if cost["crossing_q"] else None) == root,
        key,
        "cost",
    )
    return dict(
        year=year,
        window=w,
        start=a,
        end=b,
        pair=pair,
        closes=len(days),
        log_diff_bp=f"{log:.12f}",
        growth_gap_q=dg,
        dd_gap_q=dd,
        turnover_gap_q=dt,
        dominance=decision,
        left_behind=behind,
        right_behind=sum(g > 0 for g in rel),
        equal=rel.count(0),
        min_daily_dd_gap_q=min(dd_gap),
        max_daily_dd_gap_q=max(dd_gap),
        low_diff_q=lo,
        high_diff_q=hi,
        shared_low_diff_q=min(corners),
        shared_high_diff_q=max(corners),
        cost_case=kind,
        crossing_bp=f"{dec(root) * 10000:.12f}" if root is not None else "",
        missing_left=x["missing"],
        missing_right=y["missing"],
    )


def split(text, token="|"):
    return set(text.split(token)) if text else set()


def limits(models, year, w, cells):
    d = sorted({Q(0)} | {x["d"] for x in models.values()})
    t = sorted({Q(0)} | {x["t"] for x in models.values()})

    def bands(values):
        return dict(zip(values, [*values[1:], None], strict=True))

    ds, ts = bands(d), bands(t)
    check(len(cells) == len(d) * len(t), year, w, "map size")
    found = set()
    for r in cells:
        x, y = Q(r["d_lower_q"]), Q(r["t_lower_q"])
        check(
            (x, y) not in found
            and (Q(r["d_upper_q"]) if r["d_upper_q"] else None) == ds[x]
            and (Q(r["t_upper_q"]) if r["t_upper_q"] else None) == ts[y],
            year,
            w,
            "budgets",
        )
        found.add((x, y))
        elig = {m: z["g"] for m, z in models.items() if z["d"] <= x and z["t"] <= y}
        check(
            elig.keys() == split(r["eligible"])
            and (leaders(elig) if elig else set()) == split(r["leaders"]),
            year,
            w,
            "choices",
        )
    return len(found)


def boundaries(models, year, w, checks, regimes):
    # Изменение стоимости конечных требований рассматриваем отдельно от дополнительного расхода
    winners = []
    check(len(checks) == 7, year, w, "coalitions")
    for row in checks:
        if row["status"] != "OK":
            check(row["status"] == "UNATTAINABLE", year, w, row["leader_set"])
            continue
        s, r = map(Q, (row["sales_witness_q"], row["rights_witness_q"]))
        scores = {m: value(z, s, r) for m, z in models.items()}
        check(
            0 <= s <= 1 and 0 <= r <= 1 and leaders(scores) == split(row["leader_set"], "="),
            year,
            w,
            "valuation",
        )
        winners.append(row["leader_set"])
    return "; ".join(sorted(winners)), cost_grid(models, year, w, regimes)


def cost_grid(models, year, w, regimes):
    upper = min((z["g"] / z["t"] for z in models.values() if z["t"]), default=None)
    cuts = {0}
    for pair in PAIRS:
        a, b = (models[m] for m in pair.split("-"))
        if a["t"] != b["t"]:
            root = (a["g"] - b["g"]) / (a["t"] - b["t"])
            if root > 0 and (upper is None or root < upper):
                cuts.add(root)
    cuts = sorted(cuts)
    check(len(regimes) == 2 * len(cuts), year, w, "regimes")
    events = []
    for i, c in enumerate(cuts):
        point, span = regimes[2 * i : 2 * i + 2]
        stop = cuts[i + 1] if i + 1 < len(cuts) else upper
        for r, kind, rate, high in (
            (point, "POINT", c, c),
            (span, "OPEN_INTERVAL", (c + stop) / 2 if stop is not None else c + 1, stop),
        ):
            scores = {m: z["g"] - rate * z["t"] for m, z in models.items()}
            check(
                min(scores.values()) > 0
                and r["kind"] == kind
                and Q(r["lower_q"]) == c
                and (Q(r["upper_q"]) if r["upper_q"] else None) == high
                and leaders(scores) == split(r["leaders"], "="),
                year,
                w,
                kind,
                c,
            )
        if c:
            events.append(f"{dec(c) * 10000:.6f} {point['ranking']}")
    return "; ".join(events)


def means(yearly):
    result = []
    checks = {r["case"]: r for r in role(0, "weights")}
    axes = {(r["focus"], r["pair"]): r for r in role(0, "axes")}
    for pair in PAIRS:
        values = {y: yearly[y, pair] for y in YEARS}
        for omit in ("EQUAL", *YEARS):
            chosen = [v for y, v in values.items() if y != omit]
            mean = sum(chosen) / len(chosen)
            key = omit if omit == "EQUAL" else "OMIT_" + omit
            check(abs(mean - D(checks[key][pair + "_bp"])) < D("1e-16"), pair, key)
            root = ""
            if omit != "EQUAL":
                end = values[omit]
                if end * mean < 0:
                    root = mean / (mean - end)
                    check(abs(root - D(axes[omit, pair]["weight"])) < D("1e-20"), pair, omit)
            result.append(
                dict(
                    pair=pair,
                    case=key,
                    mean_bp=f"{mean:.12f}",
                    reintroduced_year_weight_at_tie=f"{root:.15f}" if root != "" else "",
                )
            )
    return result


def group(records):
    out = defaultdict(list)
    for r in records:
        out[r["year"], r["window"]].append(r)
    return out


def assemble(out):
    probes()
    root = ROUND / "shared"
    windows = indexed(
        read(root / "windows.csv"), ("year", "window", "model"), product(YEARS, WINDOWS, "HBM")
    )
    ledger = defaultdict(dict)
    for r in read(root / "days.csv"):
        grid = ledger[r["year"], r["model"]]
        check(r["date"] not in grid, r)
        grid[r["date"]] = Q(r["nav_usd"])
    orders = defaultdict(list)
    for r in read(ROUND.parent / "r91/results/sol_4/output/submissions.csv"):
        check(r["recorded"] in ("1", "0") and r["side"] in ("BUY", "SELL"), r["execution"])
        orders[r["year"], r["model"]].append(r)
    panels = [
        indexed(role(i, "panel"), ("year", "window", "pair"), product(YEARS, WINDOWS, PAIRS))
        for i in range(5)
    ]
    maps = group(role(1, "budget_map"))
    cash = group(role(3, "leaders"))
    fees = group(role(4, "leader_regimes"))
    pairs, annual, profiles, yearly = [], [], [], {}
    for year, w in product(YEARS, WINDOWS):
        books = {m: assess(windows[year, w, m], ledger, orders) for m in "HBM"}
        records = [compare((year, w, p), books, panels) for p in PAIRS]
        pairs.extend(records)
        count = limits(books, year, w, maps[year, w])
        win = leaders({m: b["g"] for m, b in books.items()})
        dominated = set()
        for row in records:
            a, b = row["pair"].split("-")
            if row["dominance"] == "LEFT":
                dominated.add(b)
            if row["dominance"] == "RIGHT":
                dominated.add(a)
            if w == "YEAR":
                yearly[year, row["pair"]] = logbp(books[a]["g"] / books[b]["g"])
        co, events = "", ""
        if w in ("YEAR", "CORE"):
            co, events = boundaries(books, year, w, cash[year, w], fees[year, w])
        profiles.append(
            dict(
                year=year,
                window=w,
                leaders="|".join(sorted(win)),
                frontier="|".join(sorted(books.keys() - dominated)),
                budget_cells=count,
                valuation_leaders=co,
                cost_events_bp=events,
            )
        )
        if w == "YEAR":
            for m, z in books.items():
                annual.append(
                    dict(
                        year=year,
                        model=m,
                        last_usd=dec(z["last"]),
                        return_pct=dec(z["g"] - 1) * 100,
                        log_bp=f"{logbp(z['g']):.12f}",
                        dd_pct=f"{100 * dec(z['d']):.12f}",
                        volume_usd=dec(z["gross"]),
                        turnover_pct=dec(z["t"]) * 100,
                        orders=z["orders"],
                        missing=z["missing"],
                        leader=int(m in win),
                        dominated=int(m in dominated),
                    )
                )
    weight = means(yearly)
    out.mkdir()
    for name, rows in [
        ("comparison", pairs),
        ("annual", annual),
        ("profiles", profiles),
        ("weights", weight),
    ]:
        write(out, name + ".csv", rows)
    print(
        "R94",
        len(pairs),
        "парных строк,",
        len(annual),
        "годовых счетов,",
        sum(r["budget_cells"] for r in profiles),
        "ячеек ограничений",
    )
    sys.path.insert(0, str(HERE))
    from chart import draw

    draw(annual, out / "annual.svg")
    return annual, pairs


if __name__ == "__main__":
    assemble(Path(sys.argv[1]))
