"""Согласование ценовой части, прав, издержек и логарифмических приростов."""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r57"
SCOPE = "PREFIX_R25_R33"
PAIRS = ("B-H", "H-M", "B-M")


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def table(role, name, columns):
    if role in ("hq", "base"):
        directory = HERE / "tables" if role == "hq" else BASE / "inputs"
    else:
        directory = BASE / "results" / role / "output"
    data = {}
    with (directory / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in columns.split())
            require(key not in data and r["scope"] == SCOPE, role, name, key)
            if role not in ("hq", "base"):
                require(r["status"] == "FIXED", role, name, key, r["status"])
            data[key] = r
    return data


def close(x, y, *info):
    require(abs(D(x) - y) <= D("1e-10"), *info, x, y)


def check():
    keys = "model fee_bp mode"
    comparison = "pair fee_bp mode"
    books = table("hq", "accounts", keys)
    pairs = table("hq", "pairs", comparison)
    daily = table("base", "daily", "model fee_bp date")
    prices = table("sol_1", "prices", "model fee_bp period")
    mix = table("sol_1", "mix", "pair fee_bp period")
    totals = table("sol_2", "accounts", keys + " period")
    shares = table("sol_2", "attribution", comparison + " period method")
    dividends = table("sol_3", "income", "model fee_bp period")
    timing = table("sol_4", "timing", keys)
    growth = table("astra", "effects", comparison)
    require(len(books) == len(pairs) == 12 and len(daily) == 246, "coverage")
    require(len(prices) == len(mix) == len(growth) == 12, "prices, mix, growth")
    require((len(totals), len(shares), len(dividends), len(timing)) == (36, 72, 18, 6), "roles")
    for key, book in books.items():
        m, fee, mode = key
        for field in ("price_micro", "income_micro", "charge_micro", "end_micro"):
            require(F(book[field]) == F(totals[key + ("WHOLE",)][field]), key, field)
        held = sum(F(prices[m, fee, period]["price_micro"]) for period in ("FIRST", "SECOND"))
        require(held == F(book["price_micro"]), key, "price")
        for field in ("reference_micro", "movement_micro", "price_micro"):
            require(F(book[field]) == F(timing[m, fee, "MARK"][field]), key, field)
        for field in ("paid_micro", "open_micro", "earned_micro"):
            target = "income_micro" if field == "earned_micro" else field
            require(F(book[target]) == F(dividends[m, fee, "FULL"][field]), key, field)
    for key, pair in pairs.items():
        p, fee, mode = key
        left, right = p.split("-")
        combined = F(0)
        for period in ("FIRST", "SECOND"):
            row = mix[p, fee, period]
            gap = F(prices[left, fee, period]["price_micro"]) - F(prices[right, fee, period]["price_micro"])
            require(F(row["price_micro"]) == gap == F(row["scale_micro"]) + F(row["mix_micro"]), p, period)
            combined += gap
        require(combined == F(pair["price_micro"]), key, "composition")
        components = shares[key + ("WHOLE", "END_SCALE")]
        for name in ("price", "income", "charge"):
            delta = D(pair[name + "_micro"]) * (-1 if name == "charge" else 1)
            close(components[name + "_bp"], delta * D(pair["mean_per_micro"]), key, name)
        end = D(pair["mean_bp"])
        first = 10000 * (D(daily[left, fee, "2020-01-31"]["nav_micro"]) /
                         D(daily[right, fee, "2020-01-31"]["nav_micro"])).ln()
        close(components["mean_bp"], end, key, "mean")
        for col, value in (("jan_bp", first), ("feb_bp", end * 2 - first), ("mean_bp", end)):
            close(growth[key][col], value, key, col)
    print("MATCH 12 account balances, 12 paired decompositions, 36 growth effects, 5 sections")


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        check()
