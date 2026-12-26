"""Совместное сравнение роста, оборота, денежных остатков и расходов R55."""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r55"
RATES = ("0", "3", "5", "10", "25", "50")
OPEN, JAN, END = "2019-12-31", "2020-01-31", "2020-02-28"


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def table(role, name, columns, count, final=False):
    if role in ("hq", "base"):
        directory = (HERE if role == "hq" else BASE) / "inputs"
    else:
        directory = BASE / "results" / role / "output"
    data = {}
    with (directory / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in columns.split())
            require(key not in data, role, name, key)
            if final:
                require(r["submission"] == "STOP" and r["scope"] == "PREPARATION_ONLY", role, key)
            else:
                require(r["scope"] == "PREFIX_R25_R33", role, name, key)
            data[key] = r
    require(len(data) == count, role, name, len(data))
    return data


def close(x, y, *info):
    require(abs(D(x) - y) <= D("1e-10"), *info, x, y)


def check():
    mr = "model fee_bp"
    turnover = table("sol_1", "turnover", mr, 18)
    days = table("sol_2", "daily", mr + " date", 738)
    risk = table("sol_2", "drawdown", mr, 18)
    reserves = table("sol_2", "reserves", mr + " signal", 36)
    funds = table("sol_3", "funds", mr + " signal", 36)
    following = [table(role, "next", mr, 18, True) for role in ("sol_2", "sol_3")]
    costs = table("sol_4", "costs", mr, 18)
    growth = table("astra", "growth", "pair fee_bp", 18)
    changes = table("hq", "changes", "pair", 3)
    original = table("base", "trades", "model execution security_id", 64)
    nav = {key: int(day["nav_micro"]) for key, day in days.items()}
    for b in RATES:
        for m in "HBM":
            k = m, b
            t, c = turnover[k], costs[k]
            cash_ok = True
            for date in (OPEN, JAN):
                i = m, b, date
                available = int(reserves[i]["free_micro"])
                require(available == int(funds[i]["free_micro"]), "cash", i)
                cash_ok &= available >= 0
            status = "FIXED" if cash_ok else "PRO_FORMA"
            require(t["status"] == days[m, b, END]["status"] == risk[k]["status"] == status, k)
            require(int(following[0][k]["free_micro"]) == int(following[1][k]["free_micro"]), "next", k)
            gross = 0
            for col, date in (("first", "2020-01-02"), ("second", "2020-02-03")):
                u = sum(abs(int(r["signed_qty"])) * int(r["price_cents"])
                        for (book, day, _), r in original.items() if book == m and day == date)
                gross += u
                before = nav[m, b, date] + int(b) * u
                require(F(t[col]) == F(u * 10000, before), k, col)
            require(F(t["total"]) == F(t["first"]) + F(t["second"]), "total", k)
            require(int(c["turnover_micro"]) == gross * 10000 and int(c["fee_micro"]) == int(b)*gross, k)
            require(int(c["fee_micro"]) + int(c["movement_micro"]) == int(c["total_micro"]), k)
            require(nav[m, b, END] == nav[m, "3", END] + (3 - int(b))*gross, k, "terminal")
            levels = sorted((date, n) for (book, rate, date), n in nav.items() if (book, rate) == k)
            require(len(levels) == 41 and levels[0] == (OPEN, 100000000000) and levels[-1][0] == END, k)
            high = 0
            max_dd = F(-1)
            for date, n in levels:
                if n > high:
                    high, peak = n, date
                dd = F(high - n, high)
                if dd > max_dd:
                    max_dd, dates = dd, (peak, date)
            r = risk[k]
            require(F(r["depth"]) == max_dd and dates == (r["peak"], r["trough"]), k, "drawdown")
        for (pair,), change in changes.items():
            l, r = pair.split("-")
            item = growth[pair, b]
            status = "FIXED" if all(turnover[m, b]["status"] == "FIXED" for m in (l, r)) else "PRO_FORMA"
            require(item["status"] == status, pair, b)
            jan = 10000 * (D(nav[l,b,JAN]) / nav[r,b,JAN]).ln()
            both = 10000 * (D(nav[l,b,END]) / nav[r,b,END]).ln()
            for field, value in (("jan_bp", jan), ("feb_bp", both - jan), ("mean_bp", both/2)):
                close(item[field], value, pair, b, field)
            if b in ("3", "10"):
                close(change["mean_" + b + "_bp"], both/2, pair, b)
                require(status == change["status_" + b], pair, b)
    print("MATCH 738 levels, 36 reserves, 18 blocked submissions, 18 turnovers, costs and drawdowns, 54 growth effects")


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        check()
