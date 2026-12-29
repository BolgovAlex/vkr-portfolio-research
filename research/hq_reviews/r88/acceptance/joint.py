"""Как меняется оценка в день начисления права. Только опубликованные таблицы"""

import csv
import sys
from collections import defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path

P = Path(__file__).resolve().parents[1]
H = P.parent
R = H / "r86"
OUT = Path(sys.argv[1])
KEY = ["year", "signal", "date", "security_id"]
BASES = "PREV MEAN5 MED5 PEERS".split()


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def index(rows, cols=KEY):
    d = {tuple(r[c] for c in cols): r for r in rows}
    assert len(d) == len(rows)
    return d


def save(name, fields, rows):
    with (OUT / name).open("x", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields)
        w.writerows(rows)


def role(name, label):
    return read(P / "results" / name / "output" / (label + ".csv"))


def fmt(x):
    return "" if x is None else f"{F(x):.9f}"


def same(value, x):
    if x is None:
        return not value
    return bool(value) and abs(F(value) - x) <= F(1, 10**6)


def mean(vals):
    return sum(vals, F(0)) / len(vals)


def compare_events():
    events = index(
        [
            r
            for r in read(H / "r82/shared/events.csv")
            if r["kind"] == "dividends" and r["status"] == "CONDITIONAL"
        ]
    )
    assert len(events) == 246
    original = index(read(R / "baseline/masked.csv"))
    med, peers = (
        index(read(R / "results" / role_name / "output/estimates.csv")) for role_name in ("sol_1", "astra")
    )
    published = index(role("astra", "masked"), KEY + ["method"])
    assert set(published) == {k + (m,) for k in events for m in BASES}
    samples = defaultdict(list)
    for k, r in events.items():
        b = original[k]
        assert int(r["rows"]) == int(b["event_rows"]) == 1
        rate = F(r["cash_usd"])
        real = F(b["close_cents"])
        assert real > 0 and rate > 0
        pred = dict(
            zip(
                BASES,
                [b["prev_cents"], b["sum5_cents"], med[k]["estimate_cents"], peers[k]["estimate_cents"]],
            )
        )
        for m, val in pred.items():
            a = published[k + (m,)]
            assert F(a["truth_cents"]) == real and F(a["rate_usd"]) == rate
            if not val:
                assert not any(
                    a[f]
                    for f in ("estimate_cents", "adjusted_cents", "absolute_bp", "adjusted_absolute_bp")
                )
                continue
            x = F(val) / (5 if m == "MEAN5" else 1)
            y = x - 100 * rate
            assert y > 0
            before, after = (10000 * abs(z / real - 1) for z in (x, y))
            assert all(
                same(a[f], v)
                for f, v in zip(
                    ("estimate_cents", "adjusted_cents", "absolute_bp", "adjusted_absolute_bp"),
                    (x, y, before, after),
                )
            )
            assert (after < before) == (x - real > 50 * rate)
            for year in (k[0], "BOTH"):
                for scope in ["PAIR", "JOINT"] if all(pred.values()) else ["PAIR"]:
                    samples[year, scope, m].append((k, before, after))
    result = []
    for group, rows in sorted(samples.items()):
        dates = defaultdict(list)
        for k, b, a in rows:
            dates[k[2]].append(b - a)
        n = len(rows)
        old, new = (mean([r[i] for r in rows]) for i in [1, 2])
        result.append(
            [
                *group,
                n,
                len(dates),
                sum(a < b for _, b, a in rows),
                sum(a == b for _, b, a in rows),
                sum(a > b for _, b, a in rows),
                fmt(old),
                fmt(new),
                fmt(old - new),
                fmt(mean([mean(v) for v in dates.values()])),
            ]
        )
    save(
        "correction.csv",
        "year scope method n dates improved equal worse before_bp after_bp gain_bp date_gain_bp".split(),
        result,
    )


def amounts():
    ref = index(read(P / "shared/reference.csv"))
    pri = index(read(R / "acceptance/output/priority.csv"))
    ledger = index(role("sol_3", "ledger"))
    cash = index(role("sol_2", "positions"))
    sale = index(role("sol_4", "thresholds"))
    grid = index(role("sol_4", "grid"), KEY + ["scenario"])
    shadow = index(role("astra", "priority"), KEY + ["method"])
    assert len(ref) == 20 and ref.keys() == pri.keys() == ledger.keys() == cash.keys() == sale.keys()
    assert len(grid) == 100 and len(shadow) == 80
    sessions = defaultdict(list)
    settlements = defaultdict(list)
    signals = defaultdict(list)
    for r in read(H / "r82/shared/calendar.csv"):
        if r["trading"] == "1":
            sessions[r["year"]].append(r["date"])
        if r["settlement"] == "1":
            settlements[r["year"]].append(r["date"])
    for r in read(H / "r82/shared/schedule.csv"):
        signals[r["year"]].append(r["signal"])
    prices = defaultdict(list)
    records = []
    for k, r in sorted(ref.items()):
        year, _, day, _ = k
        p = pri[k]
        d = ledger[k]
        c = cash[k]
        s = sale[k]
        rate = F(r["model_rate_usd"]) if r["model_rate_usd"] else None
        ex = F(p["candidate_cents"])
        pre = F(p["prev_cents"])
        assert all(same(v["model_rate_usd"], rate) for v in (c, s, d))
        if d["record"]:
            # Последний допустимый расчет не позже реестра, после сделки считаем две расчетные сессии
            prior = [t for t in settlements[year] if t <= d["record"]]
            assert len(prior) >= 2
            first = next(t for t in sessions[year] if t >= prior[-2])
            assert d["first_late_trade"] == first == day
        else:
            assert d["calendar_match"] == "UNKNOWN"
        schedule = next((x for x in signals[year] if x >= day), "NO_DECISION")
        assert schedule == c["next_signal"]
        rates100 = None if rate is None else 100 * rate
        vals = {"CANDIDATE": ex}
        for m in BASES:
            a = shadow[k + (m,)]
            base = p[m.lower() + "_cents"]
            x = F(base) if base else None
            adj = None if x is None or rate is None else x - rates100
            assert same(a["estimate_cents"], x) and same(a["adjusted_cents"], adj)
            vals[m] = x
            if m in {"PREV", "PEERS"}:
                vals[m + "_EX"] = adj
            if r["cta_cents"] and x is not None:
                assert F(r["cta_cents"]) == ex
                assert same(a["cta_absolute_bp"], 10000 * abs(x / ex - 1))
                assert same(a["cta_adjusted_absolute_bp"], 10000 * abs(adj / ex - 1))
            else:
                assert not a["cta_absolute_bp"] and not a["cta_adjusted_absolute_bp"]
        prices[k[:3]].append((pre, rates100, vals))
        if rate is None:
            assert d["status"] == c["status"] == s["status"] == "UNKNOWN"
            assert not any(
                [
                    c["change_usd"],
                    c["at_next_signal_usd"],
                    c["right_usd"],
                    s["change_after_fee_usd"],
                    s["threshold_bp"],
                ]
            )
            assert all(
                not grid[k + (v,)]["change_after_fee_usd"]
                for v in ("CENT_1", "BP_000", "BP_001", "BP_010", "BP_100")
            )
            records.append(
                [*k, r["symbol"], r["basis"], "", r["cta_cents"], "", "", "", schedule, "", "", "", "", ""]
            )
            continue
        assert (r["record"], r["pay"]) == (d["record"], d["pay"])
        close = next((t for t in sessions[year] if t >= r["pay"]), "OUTSIDE")
        use = next((t for t in sessions[year] if t > close), "OUTSIDE")
        assert (c["paid_close"], c["available_open"]) == (close, use)
        cash_at = None if schedule == "NO_DECISION" else rates100 if use <= schedule else F(0)
        assert same(c["at_next_signal_usd"], cash_at)
        net = ex - pre + rates100
        assert same(c["change_usd"], net) and same(c["right_usd"], rates100)
        assert same(c["cta_change_usd"], net if r["cta_cents"] else None)
        fee = F(9997, 10000)
        post = net - ex * (1 - fee)
        assert same(s["change_after_fee_usd"], post)
        loss = post < 0
        cap = None if loss else 10000 * post / (fee * ex)
        assert same(s["threshold_bp"], cap)
        if loss:
            assert not s["last_cent"] and s["status"] == "LOSS_AT_ZERO"
        else:
            assert int(s["last_cent"]) == post // fee == int(s["first_bad_cent"]) - 1
        for label, move in [("CENT_1", F(1))] + [(f"BP_{i:03d}", ex * i / 10000) for i in (0, 1, 10, 100)]:
            assert same(grid[k + (label,)]["change_after_fee_usd"], post - move * fee)
        records.append(
            [
                *k,
                r["symbol"],
                r["basis"],
                fmt(rate),
                r["cta_cents"],
                fmt(net),
                close,
                use,
                schedule,
                fmt(cash_at),
                fmt(post),
                fmt(cap),
                s["last_cent"],
                fmt(post - fee * ex / 1000),
            ]
        )
    save(
        "cases.csv",
        KEY
        + "symbol basis model_rate_usd cta_cents marked_change_usd paid_close available_open next_signal available_usd sale_net_usd max_bp last_cent net_10bp_usd".split(),
        records,
    )
    return prices


def limits(prices):
    published = index(role("sol_1", "limits"), KEY[:3] + ["method"])
    assert len(published) == 133 and len(prices) == 19
    summary = []
    for day, stocks in sorted(prices.items()):
        assert len(stocks) in {1, 2}
        for method in sorted(stocks[0][2]):
            # 1/1000000 цента. Все опубликованные входы точно попадают на эту сетку
            unit = 10**6

            def integer(x):
                if x is None:
                    return None
                assert (x * unit).denominator == 1
                return int(x * unit)

            quotes = [(integer(p), integer(r), integer(d[method])) for p, r, d in stocks]
            ranges = [range(int(1_000_000 * unit // p) + 1) for p, r, x in quotes]
            n = known = violations = old_only = new_only = both = 0
            max_amt = max_ratio = 0
            for counts in product(*ranges):
                n += 1
                nav = 10_000_000 * unit
                holdings = []
                for qty, (start, claim, quote) in zip(counts, quotes):
                    if qty and (claim is None or quote is None):
                        break
                    if qty:
                        nav += qty * (quote + claim - start)
                        holdings.append(qty * quote)
                else:
                    known += 1
                    greatest = max(holdings, default=0)
                    excess = max(0, 10 * greatest - nav)
                    prev = greatest > 1_000_000 * unit
                    violations += excess > 0
                    both += sum(10 * v > nav for v in holdings) == 2
                    old_only += prev and not excess
                    new_only += not prev and excess > 0
                    if excess:
                        max_amt = max(max_amt, F(excess, 1000 * unit))
                        max_ratio = max(max_ratio, F(1000 * excess, nav))
            row = published[day + (method,)]
            assert [
                int(row[c])
                for c in (
                    "initial",
                    "known",
                    "unknown",
                    "breached",
                    "both_breached",
                    "old_nav_only",
                    "new_nav_only",
                )
            ] == [n, known, n - known, violations, both, old_only, new_only]
            assert F(row["max_excess_bp_exact"]) == max_ratio and F(row["max_excess_usd_exact"]) == max_amt
            summary.append([*day, method, n, known, n - known, violations, old_only, new_only])
    save(
        "limits.csv", KEY[:3] + "method initial known unknown violations old_only new_only".split(), summary
    )


def main():
    OUT.mkdir()
    compare_events()
    limits(amounts())
    head = index(read(P / "shared/headers.csv"), ["date"])
    audit = index(role("sol_4", "headers"), ["date"])
    assert head.keys() == audit.keys() and len(head) == 24
    assert all(
        v["r87_accept"] == "1" and v["prefix_sha256"] == head[k]["prefix_sha256"] for k, v in audit.items()
    )
    print("R88 246 events, 20 examples, 133 limits, 24 technical headers")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Отключена проверка условий")
    main()
