"""Согласовать две опубликованные таблицы до выдачи заданий"""

import argparse, csv, json, sys
from pathlib import Path
from decimal import Decimal as D, localcontext

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r213 import feed as f
from r213.feed import require


def table(i, keys):
    data = {}
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        for row in csv.DictReader(src):
            key = tuple(row[k] for k in keys)
            require(key not in data and None not in row, "повтор или лишнее поле")
            data[key] = row
    return data


def account(r, book, period):
    n, end, ready = f.PERIODS[period]
    require(
        r["book"] == book
        and r["scope"] == period
        and r["start"] == "1996-12-31"
        and r["end"] == end
        and int(r["months"]) == n
        and int(r["ready_months"]) == ready
        and int(r["cash_rule_months"]) == n - ready,
        "несовместимые счета",
    )
    require(
        D(r["nav_open_usd"]) == 100000
        and D(r["nav_usd"]) > 0
        and 0 <= D(r["closing_cash_usd"]) <= D(r["nav_usd"]),
        "касса",
    )
    require(
        int(r["strict_months"]) == 270
        and int(r["flat_months"]) == n - 270
        and int(r["substitutions"]) >= 0
        and (period == "FLAT" or int(r["substitutions"]) == 0),
        "заполнения",
    )
    return dict(
        book=book,
        nav3_usd=r["nav_usd"],
        cash3_usd=r["closing_cash_usd"],
        substitutions=int(r["substitutions"]),
    )


def interval(row, key):
    b = {s: row[key + "_" + s] for s in ("low", "high")}
    f.bounds(b)
    return b


def prepare():
    base = table(0, ("scope", "book"))
    fees = table(1, ("period", "pair", "fee_bp"))
    require(len(base) == 8 and len(fees) == 36, "число счетов и сравнений")
    cases = []
    by_book = {}
    for period, (n, end, ready) in f.PERIODS.items():
        for pair in f.PAIRS:
            left, right = pair.split("-")
            c = dict(
                id=period + "/" + pair,
                period=period,
                pair=pair,
                months=n,
                end=end,
                ready=ready,
                left=account(base[period, left], left, period),
                right=account(base[period, right], right, period),
                levels={},
            )
            for rate in f.RATES:
                row = fees[period, pair, str(rate)]
                require(
                    int(row["months"]) == n
                    and row["end"] == end
                    and int(row["ready"]) == ready,
                    "длина окна",
                )
                z = {
                    k: interval(row, k)
                    for k in (
                        "left_usd",
                        "right_usd",
                        "difference_usd",
                        "turnover_pp",
                        "drawdown_pp",
                        "mean_bp",
                    )
                }
                c["levels"][str(rate)] = z
                for side in ("left", "right"):
                    a = c[side]
                    k = period, a["book"], rate
                    b = z[side + "_usd"]
                    lo, hi = f.bounds(b)
                    require(
                        0 < lo and by_book.setdefault(k, b) == b, "две оценки счета"
                    )
                    if rate == 3:
                        require(lo <= D(a["nav3_usd"]) <= hi, "контрольная ставка")
                gap = f.delta(f.bounds(z["left_usd"]), f.bounds(z["right_usd"]))
                require(
                    all(
                        abs(x - y) <= D("2e-8")
                        for x, y in zip(gap, f.bounds(z["difference_usd"]))
                    ),
                    "разность капиталов",
                )
                for slip in f.SLIPS:
                    for side in ("left", "right"):
                        b = f.close(c, side, rate, slip)
                        for i in (0, 1):
                            v = b["nav_usd"][i]
                            require(
                                abs(
                                    v
                                    - b["after_usd"][i]
                                    - b["fee_usd"][i]
                                    - b["slip_usd"][i]
                                )
                                < D("1e-36")
                                and abs(
                                    b["after_usd"][i]
                                    - b["cash_usd"][i]
                                    - b["due_usd"][i]
                                )
                                < D("1e-36"),
                                "сумма при выходе",
                            )
            cases.append(c)
    require(len(by_book) == 48, "счета по тарифам")
    return cases


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    with localcontext() as ctx:
        ctx.prec = 55
        data = (json.dumps(prepare(), ensure_ascii=False, indent=2) + "\n").encode()
    file = f.HERE / "shared/close.json"
    if p.parse_args().write:
        with file.open("xb") as dst:
            dst.write(data)
    else:
        require(file.read_bytes() == data, "контроль готового входа")
    print("MATCH R213 8 accounts, 36 comparisons, 252 exit scenarios")
