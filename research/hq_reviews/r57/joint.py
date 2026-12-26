"""Совместный расчет на сохраняемых остатках и общих для книг ценах."""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r56"
RATES = ("0", "3", "5", "10", "25", "50")
END = "2020-02-28"


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def table(role, name, columns, count=None):
    if role in ("hq", "base"):
        directory = (HERE if role == "hq" else BASE) / "inputs"
    else:
        directory = BASE / "results" / role / "output"
    data = {}
    with (directory / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in columns.split())
            require(key not in data and r["scope"] == "PREFIX_R25_R33", role, name, key)
            data[key] = r
    require(data and (count is None or len(data) == count), role, name, len(data))
    return data


def close(x, y, *info):
    require(abs(D(x) - y) <= D("1e-10"), *info, x, y)


def drawdown(values):
    high = 0
    depth = F(0)
    for n in values:
        high = max(n, high)
        depth = max(depth, F(high - n, high))
    return depth


def check():
    mr = "model fee_bp"
    turnover = table("sol_1", "turnover", mr, 18)
    terminal = table("sol_2", "exit", mr, 18)
    growth = table("sol_2", "growth", "pair fee_bp", 18)
    risk = table("sol_2", "risk", mr, 18)
    funds = table("sol_3", "funds", mr, 18)
    depth = table("sol_4", "depth", mr + " d k")
    limits = table("astra", "limits", "pair fee_bp r", 126)
    levels = table("hq", "levels", "mode " + mr, 36)
    daily = table("base", "daily", mr + " date", 738)
    stock = table("base", "terminal", "model security_id", 30)
    claims = table("base", "claims", "model event_key", 18)
    maximum = max(int(r["shares"]) for r in stock.values())
    amounts = {}
    for rate in RATES:
        net = 10000 - int(rate)
        for m in "HBM":
            k = m, rate
            t, e, f = turnover[k], terminal[k], funds[k]
            status = daily[m, rate, END]["status"]
            require(all(r["status"] == status for r in (t, e, f, risk[k])), k, "status")
            mark, end = [int(levels[mode, m, rate]["value_micro"]) for mode in ("MARK", "EXIT")]
            nominal = int(t["exit_micro"])
            require(nominal == int(daily[m, rate, END]["equity_micro"]), k, "stock")
            require(F(t["extra"]) == F(nominal, mark) and
                    F(t["before"]) + F(t["extra"]) == F(t["after"]), k, "turnover")
            pending = net * nominal // 10000
            cash = int(daily[m, rate, END]["cash_micro"])
            rights = [int(r["open_at_end_micro"]) for (book, key), r in claims.items() if book == m]
            require(rights.count(0) == int(f["zero_count"]) and
                    sum(rights) == int(f["claims_micro"]) == int(e["rights_micro"]), k, "rights")
            require(cash == int(f["cash_micro"]) == int(e["cash_micro"]) and
                    pending == int(e["proceeds_micro"]) == int(f["proceeds_micro"]), k, "cash")
            require(end == cash + pending + sum(rights) == int(f["value_micro"]) == int(e["exit_micro"])
                    and mark == int(e["mark_micro"]) == end + int(e["cost_micro"]), k, "end")
            nav = [int(r["nav_micro"]) for (book, b, d), r in sorted(daily.items()) if (book, b) == k]
            require(len(nav) == 41 and F(risk[k]["drawdown_mark"]) == drawdown(nav)
                    and F(risk[k]["drawdown_exit"]) == drawdown(nav[:-1] + [end]), k, "risk")
            amounts[k] = {sid: net * int(r["shares"]) * int(r["cents"])
                          for (book, sid), r in stock.items() if book == m}
            require(sum(amounts[k].values()) == pending, k, "proceeds")
            for d in {0, 1, 10, 25, 50, 100, maximum}:
                excess = sum(max(int(r["shares"]) - d, 0) for (book, sid), r in stock.items() if book == m)
                for step in (0, 1, 5, 10, 25, 50, 100):
                    row = depth[m, rate, str(d), str(step)]
                    loss = excess * step * net
                    require(int(row["beyond"]) == excess and int(row["extra_loss_micro"]) == loss
                            and int(row["loss_micro"]) == nominal - pending + loss
                            and int(row["proceeds_micro"]) == pending - loss, k, "depth", d, step)
        for pair in ("B-H", "H-M", "B-M"):
            i, j = pair.split("-")
            g = growth[pair, rate]
            for mode in ("MARK", "EXIT"):
                p, q = [D(levels[mode, m, rate]["value_micro"]) for m in (i, j)]
                close(g["mean_" + mode.lower() + "_bp"], 5000 * (p/q).ln(), mode, pair, rate)
            left, right = amounts[i, rate], amounts[j, rate]
            for radius in (0, 1, 10, 25, 50, 100, 500):
                # В точке экстремума линейная разность числителя и знаменателя,
                # умноженного на искомое отношение, достигает нуля
                row = limits[pair, rate, str(radius)]
                for col, extreme in (("min_bp", min), ("max_bp", max)):
                    ratio = (D(row[col])/5000).exp()
                    delta = sum(extreme(D(0), ratio*right.get(s, 0) - left.get(s, 0))
                                for s in left.keys() | right.keys())
                    error = p - ratio*q + radius * delta / 10000
                    require(abs(error) < D("0.001"), pair, rate, radius, col, error)
    print(f"MATCH 18 balances, turnovers and drawdowns, 36 values, {len(depth)} depth rows, 126 pairs of bounds")


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        check()
