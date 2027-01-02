"""Один вход для главной таблицы длинной истории и сравнения B-M"""

import argparse, csv, json, sys
from decimal import Decimal as D, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r215 import feed as f
from r215.feed import require


def table(i, keys, n):
    out = {}
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(None not in r and key not in out, "ключ")
            out[key] = r
    require(len(out) == n, "покрытие")
    return out


def same(a, b, abs_tol="1e-7"):
    require(abs(D(a) - D(b)) <= D(abs_tol), "несовместимые итоги")


def pick(r, columns):
    return {k: r[k] for k in columns.split()}


def marks(p, book, h, years):
    out = [
        dict(
            date=f.START,
            nav_usd=h["nav_open_usd"],
            fee_total_usd="0",
            months=0,
            ready=0,
            substitutions=0,
        )
    ]
    for y in range(1997, 2019 if p == "STRICT" else 2022):
        r = years[str(y), book]
        require(
            r["start"] == out[-1]["date"]
            and int(r["months"]) == 12
            and r["end"][:4] == str(y),
            "год",
        )
        require(
            r["status"] == ("STRICT" if y <= 2018 else "FLAT"), "граница заполнений"
        )
        same(out[-1]["nav_usd"], r["nav_open_usd"])
        same(D(out[-1]["fee_total_usd"]) + D(r["fees_usd"]), r["cumulative_fees_usd"])
        out.append(
            dict(
                date=r["end"],
                nav_usd=r["nav_usd"],
                fee_total_usd=r["cumulative_fees_usd"],
                months=12,
                ready=int(r["ready_months"]),
                substitutions=int(r["substitutions"]),
            )
        )
    if p == "STRICT":
        out.append(
            dict(
                date=h["end"],
                nav_usd=h["nav_usd"],
                fee_total_usd=h["fees_usd"],
                months=6,
                ready=int(h["ready_months"]) - sum(z["ready"] for z in out),
                substitutions=0,
            )
        )
    require(
        out[-1]["date"] == h["end"]
        and all(0 <= m["ready"] <= m["months"] for m in out),
        "горизонт",
    )
    for k, key in (
        ("ready", "ready_months"),
        ("months", "months"),
        ("substitutions", "substitutions"),
    ):
        require(sum(z[k] for z in out) == int(h[key]), "счетчики")
    same(out[-1]["nav_usd"], h["nav_usd"])
    same(out[-1]["fee_total_usd"], h["fees_usd"])
    return out


def book_data(p, book, h, years, costs, fees):
    n, ready, end = f.PERIODS[p]
    require(
        h["start"] == f.START
        and h["end"] == end
        and D(h["nav_open_usd"]) == 100000
        and int(h["months"]) == n
        and int(h["ready_months"]) == ready
        and int(h["cash_rule_months"]) == n - ready,
        "старт счета",
    )
    require(
        int(h["strict_months"]) == 270 and int(h["flat_months"]) == n - 270, "допущения"
    )
    same((D(h["buy_usd"]) + D(h["sell_usd"])) * D("0.0003"), h["fees_usd"])
    same(D(h["cagr"]) * 100, f.relative(h["nav_usd"], 100000, n)["year_pct"])
    out = pick(
        h,
        "nav_usd closing_cash_usd cagr max_drawdown drawdown_peak drawdown_trough fees_usd turnover buy_usd sell_usd exit_usd",
    )
    out.update(
        substitutions=int(h["substitutions"]), marks=marks(p, book, h, years), costs={}
    )
    for key in ["FREE", *map(str, f.SLIPS)]:
        free = key == "FREE"
        r = costs[p.lower(), book, "FREE" if free else "FEE_3_S" + key]
        require(
            r["status"] == "OK"
            and int(r["months"]) == n
            and r["end"] == end
            and int(r["substitutions"]) == int(h["substitutions"])
            and int(r["cash_months"]) == n - ready,
            "условия затрат",
        )
        require(
            int(r["fee_bp"]) == (0 if free else 3)
            and int(r["slip_bp"]) == (0 if free else int(key)),
            "сетка",
        )
        same(D(r["commission_usd"]) + D(r["slippage_usd"]), r["cost_usd"], "1e-5")
        out["costs"][key] = pick(
            r,
            "nav fee_bp slip_bp drawdown turnover_nav commission_usd slippage_usd cost_usd carried_cost_usd carrying_effect_usd",
        )
    for key, ref in (
        ("nav", "nav_usd"),
        ("turnover_nav", "turnover"),
        ("commission_usd", "fees_usd"),
        ("drawdown", "max_drawdown"),
    ):
        same(out["costs"]["0"][key], h[ref])
    limits = []
    for pair in f.DIRECT:
        if book not in pair:
            continue
        side = "left" if book == pair[0] else "right"
        for rate in ("3", "10"):
            r = fees[p, pair, rate]
            require(
                int(r["months"]) == n and int(r["ready"]) == ready and r["end"] == end,
                "тариф",
            )
            lo, hi = (r[side + "_usd_" + z] for z in ("low", "high"))
            require(0 < D(lo) <= D(hi), "границы капитала")
            if rate == "3":
                require(D(lo) <= D(out["nav_usd"]) <= D(hi), "сверка опорного тарифа")
            else:
                limits.append((lo, hi))
    require(len(set(limits)) == 1, "двойная оценка")
    out["fee10_usd"] = dict(low=limits[0][0], high=limits[0][1])
    return out


def prepare():
    horizons = table(0, "scope book", 8)
    years = table(1, "year book", 100)
    costs = table(2, "horizon book case", 64)
    intervals = table(3, "period pair block_months", 18)
    dec = table(4, "period group pair", 27)
    fees = table(5, "period pair fee_bp", 36)
    cases = []
    for p, (n, ready, end) in f.PERIODS.items():
        c = dict(
            id=p,
            start=f.START,
            end=end,
            months=n,
            ready=ready,
            cash=n - ready,
            open_usd="100000",
            books={},
            direct={},
        )
        for b in f.BOOKS:
            c["books"][b] = book_data(p, b, horizons[p, b], years, costs, fees)
        require(
            len(
                {
                    tuple((m["date"], m["ready"]) for m in z["marks"])
                    for z in c["books"].values()
                }
            )
            == 1,
            "синхронность",
        )
        for pair in f.DIRECT:
            key = pair.replace("-", "/")
            d = dec[p, "ALL", key]
            v = f.compare(c, pair)
            require(
                d["first_signal"] == f.START
                and d["last_end"] == end
                and d["status"] == p
                and int(d["months"]) == n,
                "период разложения",
            )
            same(d["total_bps"], v["total_log_bp"])
            same(
                sum(D(d[k]) for k in ("fee_bps", "equity_share_bps", "selection_bps")),
                d["total_bps"],
            )
            item = dict(
                components=pick(d, "fee_bps equity_share_bps selection_bps total_bps"),
                intervals={},
            )
            for block in f.BLOCKS:
                r = intervals[p, key, str(block)]
                require(
                    int(r["observed_months"]) == int(r["expected_months"]) == n
                    and int(r["repeats"]) == 10000
                    and int(r["seed"]) == 1729
                    and D(r["lower_bps"]) <= D(r["upper_bps"]),
                    "интервал",
                )
                same(r["mean_bps"], v["mean_bp"])
                same(r["threshold_bps"], f.DELTA)
                item["intervals"][str(block)] = pick(
                    r, "mean_bps lower_bps upper_bps repeats seed growth_rule"
                )
            c["direct"][pair] = item
        cases.append(c)
    return cases


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    with localcontext() as ctx:
        ctx.prec = 55
        data = (json.dumps(prepare(), ensure_ascii=False, indent=2) + "\n").encode()
    file = f.HERE / "shared/history.json"
    if p.parse_args().write:
        with file.open("xb") as dst:
            dst.write(data)
    else:
        require(file.read_bytes() == data, "контроль готового входа")
    print(
        "MATCH R215 8 accounts, 100 annual records, 64 cost cases, 18 intervals, 12 comparisons"
    )
