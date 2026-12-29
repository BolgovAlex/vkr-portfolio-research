"""Проекция опубликованных учебных строк R93 для разбора после расчета"""

import csv
import json
import sys
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r93"
MODELS = "HBM"
YEARS = ("2019", "2021")
INITIAL = 100_000_000_000


def require(ok, *reason):
    if not ok:
        raise ValueError(reason)


def read(name, year, model):
    with (BASE / "acceptance/output" / (name + ".csv")).open(newline="") as src:
        return [r for r in csv.DictReader(src) if (r["year"], r["model"]) == (year, model)]


def number(row, keys):
    return {k: int(row[k]) for k in keys.split()}


def build(year, model):
    case = json.loads((BASE / "shared" / ("control_" + year + ".json")).read_text())
    require(case["label"] == "SYNTHETIC" and case["year"] == year and model in MODELS, year, model)
    signals = case["signals"]
    initial = str(int(year) - 1) + "-12-31"
    trade = {v["next_session"]: k for k, v in signals.items()}
    daily = []
    nav = {initial: INITIAL}
    for r in read("daily", year, model):
        when = r["date"]
        item = number(
            r,
            "nav_micro cash_micro stocks_micro sales_micro rights_micro price_move_micro reserve_micro earned_micro paid_micro released_micro gross_micro fees_micro",
        )
        daily.append(dict(date=when, signal=trade.get(when), slip_micro=0, **item))
        nav[when] = item["nav_micro"]
    require(
        [d["date"] for d in daily] == sorted(case["sessions"]) and len(nav) == 253 and len(trade) == 12,
        year,
        model,
        "calendar",
    )
    cert = {
        r["signal"]: r["capital"] for r in read("certificates", year, model) if r["mode"] == "once/exact"
    }
    require(cert.keys() == signals.keys(), year, model, "proof")
    lots = []
    for r in read("lots", year, model):
        s = r["signal"]
        key = r["security_id"]
        snapshot = signals[s]
        lots.append(
            dict(
                signal=s,
                date=snapshot["next_session"],
                security_id=key,
                mark_cents=snapshot["marks_cents"][key],
                nav_micro=nav[s],
                capital=cert[s],
                **number(r, "held target desired forced submitted filled"),
            )
        )
    orders = []
    for r in read("orders", year, model):
        orders.append(
            dict(
                signal=r["signal"],
                date=r["date"],
                security_id=r["security_id"],
                price_cents=int(r["close_cents"]),
                **number(r, "order_change filled limit_cents close_cents fee_micro"),
            )
        )
    claims = []
    for r in read("claims", year, model):
        claims.append(
            dict(
                security_id=r["security_id"],
                origin=r["origin"],
                amount_micro=int(r["amount_micro"]),
                pay_close=None if r["pay_close"] == "OUTSIDE" else r["pay_close"],
            )
        )
    return dict(
        year=year,
        model=model,
        synthetic=True,
        through=daily[-1]["date"],
        daily=daily,
        lots=lots,
        orders=orders,
        claims=claims,
    )


def check(book):
    require(book["synthetic"] is True and book["model"] in MODELS and book["year"] in YEARS, "scope")
    require(book["through"] == book["year"] + "-12-31" and len(book["daily"]) == 252, "length")
    daily = {r["date"]: r for r in book["daily"]}
    require(len(daily) == 252 and sorted(daily) == list(daily) and max(daily) == book["through"], "dates")
    for group, field in [("lots", "signal"), ("orders", "date"), ("claims", "origin")]:
        rows = book[group]
        keys = {(r[field], r["security_id"]) for r in rows}
        require(len(keys) == len(rows) and all(s.startswith("CUSIP.ZZ") for _, s in keys), group)
    expected = {
        (r["date"], r["security_id"]): (r["submitted"], r["filled"]) for r in book["lots"] if r["submitted"]
    }
    require(
        expected
        == {(r["date"], r["security_id"]): (r["order_change"], r["filled"]) for r in book["orders"]},
        "orders",
    )
    prior = INITIAL
    for date, r in daily.items():
        fills = [z for z in book["orders"] if z["date"] == date]
        require(
            all(
                z["price_cents"] == z["close_cents"]
                and z["fee_micro"] == 3 * abs(z["filled"]) * z["price_cents"]
                for z in fills
            ),
            date,
            "quote",
        )
        require(
            r["gross_micro"] == sum(abs(z["filled"]) * z["price_cents"] * 10_000 for z in fills)
            and r["fees_micro"] == sum(z["fee_micro"] for z in fills),
            date,
            "costs",
        )
        for field, event in (("earned_micro", "origin"), ("paid_micro", "pay_close")):
            require(
                r[field] == sum(z["amount_micro"] for z in book["claims"] if z[event] == date), date, event
            )
        require(
            r["slip_micro"] == 0
            and r["nav_micro"]
            == prior + r["price_move_micro"] + r["earned_micro"] - r["fees_micro"]
            == sum(r[k + "_micro"] for k in ("cash", "rights", "sales", "stocks")),
            date,
            "balance",
        )
        prior = r["nav_micro"]


def main(out):
    out.mkdir()
    counts = {k: 0 for k in ("daily", "lots", "orders", "claims")}
    for y, m in product(YEARS, MODELS):
        book = build(y, m)
        check(book)
        for k in counts:
            counts[k] += len(book[k])
        (out / f"{y}_{m}.json").write_text(
            json.dumps(book, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
    print("R97", counts)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
