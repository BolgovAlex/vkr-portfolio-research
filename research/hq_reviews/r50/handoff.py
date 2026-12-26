"""Общий участок закрытых собственных счетов из R25 и R33, без нового торгового расчета"""
import csv
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from timing import HQ, MODELS, ROOT, require, save

OPEN = "2019-12-31"
JAN = "2020-01-31"
SEAM = "2020-02-03"
LAST = "2020-02-28"
SCOPE = "PREFIX_R25_R33"
OWNER = "r25/pilot/nominal"
FEB = "r33/results/sol_2/output/daily.csv"
FILES = [f"{OWNER}/{m}/{k}.csv" for m in MODELS for k in ("daily", "submitted", "fills")] + [
    "r21/market/2019-12-31/marks.csv", "r21/market/2019-12-31/closes.csv",
    "r21/market/2019-12-31/events.csv", "r21/market/2020-01-31/events.csv",
    FEB, "r33/results/terra_b/output/rights.csv", "r44/inputs/preflight.csv"]
ARCHIVE = ("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
           "archive_equity_usd", "archive_nav_usd")
HOLD = ("cash_model_usd", "pending_sales_usd", "open_rights_usd", "equity_usd", "nav_usd")
OUT = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")
ORDER = ("signal","execution","security_id")


def exact(x, unit=1_000_000):
    v = F(x)*unit
    require(v.denominator == 1, "scale", x)
    return int(v)


def keyed(rows, keys):
    result = {tuple(r[k] for k in keys):r for r in rows}
    require(rows and len(result) == len(rows), keys, "duplicate")
    return result


def read(name):
    with (HQ/name).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def amounts(row, columns):
    values = tuple(exact(row[k]) for k in columns)
    require(min(values) >= 0 and sum(values[:4]) == values[-1] > 0, row["date"], "balance")
    return values


def panel():
    feb = read(FEB)
    require(len(feb) == 57, "R33")
    common = None
    result = []
    for m in MODELS:
        daily = read(f"{OWNER}/{m}/daily.csv")
        holding = [r for r in feb if r["model"] == m]
        require(len(daily) == 23 and len(holding) == 19 and all(r["book"] == m for r in daily), m)
        start = {r["date"]:amounts(r,ARCHIVE) for r in daily}
        end = {r["date"]:amounts(r,HOLD) for r in holding}
        require(len(start) == 23 and min(start) == OPEN and max(start) == SEAM and JAN in start, m)
        require(len(end) == 19 and min(end) == SEAM and max(end) == LAST and
                start[SEAM] == end[SEAM] and start[OPEN] == (10**11,0,0,0,10**11), m, "seam")
        levels = start | end
        dates = sorted(levels)
        require(common in (None, dates) and dates.index(JAN) == 21 and len(dates) == 41, m)
        common = dates
        for r in holding:
            require(r["path"] == "nominal" and r["scope"] == "FIXED_HOLDINGS" and
                    r["status"] == ("OPENING" if r["date"] == SEAM else "PASS"), m,r["date"])
            if r["date"] > SEAM:
                day = r["date"]
                prev = dates[dates.index(day)-1]
                require(r["previous_date"] == prev and
                        levels[day][-1]-levels[prev][-1] == exact(r["nav_change_usd"]), m,day)
        for i, d in enumerate(dates):
            result.append(dict(model=m, date=d, step=i, source="R25" if d <= SEAM else "R33",
                               **dict(zip(OUT, levels[d])), scope=SCOPE))
    return result


def trades():
    result = []
    for m in MODELS:
        orders = keyed(read(f"{OWNER}/{m}/submitted.csv"),ORDER)
        fills = keyed(read(f"{OWNER}/{m}/fills.csv"),ORDER)
        require(orders.keys() == fills.keys(), m)
        for k,r in sorted(orders.items()):
            v = fills[k]
            signal, execution, sid = k
            require(r["model"] == v["model"] == m and (signal,execution)
                    in ((OPEN,"2020-01-02"),(JAN,SEAM)), m,k)
            q, n = int(r["signed_order"]), int(v["archived_fill"])
            mark, limit, price = (exact(x,100) for x in
                                  (r["signal_mark_usd"],r["order_limit_usd"],v["fill_price_usd"]))
            fee = exact(v["commission_usd"])
            require(q == n != 0 and (limit-price)*q >= 0 and min(mark,limit,price) > 0 and
                    fee == 3*abs(n)*price, m,k,"fill")
            result.append(dict(model=m, signal=signal, execution=execution, security_id=sid,
                               held=int(r["held_at_signal"]), signed_qty=n, mark_cents=mark,
                               limit_cents=limit, price_cents=price, commission_micro=fee, scope=SCOPE))
    require(len(result)==64, "orders")
    return result


def run(dest):
    kit = [dict(path=(HQ/f).relative_to(ROOT).as_posix(),sha256=sha256((HQ/f).read_bytes()).hexdigest())
           for f in sorted(FILES)]
    levels, executions = panel(), trades()
    dest.mkdir()
    for name, rows in (("kit",kit),("panel",levels),("trades",executions)):
        save(dest/(name+".csv"), rows)
    print("MATCH 16 inputs, 3 complete seams, 123 daily levels and 64 executions")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
