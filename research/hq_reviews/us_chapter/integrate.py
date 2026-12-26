"""Две оценки ценового результата и разложение разрыва трех счетов США."""
import csv
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r57"
SCOPE = "PREFIX_R25_R33"
END = "2020-02-28"
PAIRS = ("B-H", "H-M", "B-M")
RATES = (3, 10)


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def source(name, keys, count):
    data = {}
    with (BASE / "inputs" / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(key not in data and r["scope"] == SCOPE, name, key)
            data[key] = r
    require(len(data) == count, name, len(data))
    return data


def write(folder, name, rows):
    with (folder / name).open("w", encoding="utf-8", newline="") as file:
        out = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def parts(m, trades, positions, rights):
    tickets = [r for (book, day, sid), r in trades.items() if book == m]
    held = sum(int(r["shares"]) * int(r["cents"]) for (book, d, sid), r in positions.items()
               if m == book and d == END)
    nominal = sum(abs(int(r["signed_qty"])) * int(r["price_cents"]) for r in tickets)
    paid = sum(int(r["signed_qty"]) * int(r["price_cents"]) for r in tickets)
    reference = sum(int(r["signed_qty"]) * int(r["mark_cents"]) for r in tickets)
    income = sum(int(r["grant_micro"]) for (book, key), r in rights.items() if m == book)
    open_sum = sum(int(r["open_at_end_micro"]) for (book, key), r in rights.items() if m == book)
    payments = sum(int(r["paid_by_end_micro"]) for (book, key), r in rights.items() if m == book)
    require(income == payments + open_sum, m, "claims")
    return dict(held_cents=held, nominal_cents=nominal, price_micro=(held-paid)*10000,
                reference_micro=(held-reference)*10000, movement_micro=(paid-reference)*10000,
                income_micro=income, paid_micro=payments, open_micro=open_sum)


def run(folder):
    daily = source("daily", "model fee_bp date", 246)
    trades = source("trades", "model execution security_id", 64)
    positions = source("positions", "model date security_id", 120)
    rights = source("rights", "model event_key", 36)
    info = {m: parts(m, trades, positions, rights) for m in "HBM"}
    accounts, gaps = [], []
    for fee in RATES:
        for mode in ("MARK", "EXIT"):
            values = {}
            for m, raw in info.items():
                day = daily[m, str(fee), END]
                require(day["status"] == "FIXED" and int(day["rights_micro"]) == raw["open_micro"], m)
                extra = fee * raw["held_cents"] if mode == "EXIT" else 0
                total = fee * raw["nominal_cents"] + extra
                end = 100_000_000_000 + raw["price_micro"] + raw["income_micro"] - total
                require(int(day["nav_micro"]) - extra == end, m, fee, mode)
                values[m] = dict(model=m, fee_bp=fee, mode=mode, **raw,
                                 charge_micro=total, end_micro=end, scope=SCOPE)
                accounts.append(values[m])
            for pair in PAIRS:
                a, b = (values[m] for m in pair.split("-"))
                change = {k:a[k]-b[k] for k in a if k.endswith("_micro")}
                diff = change["end_micro"]
                require(change["price_micro"] == change["reference_micro"] - change["movement_micro"], pair)
                require(diff == change["price_micro"] + change["income_micro"] - change["charge_micro"], pair)
                mean = D(5000) * (D(a["end_micro"])/b["end_micro"]).ln()
                factor = mean / diff if diff else D(5000) / a["end_micro"]
                require(factor > 0, pair)
                gaps.append(dict(pair=pair, fee_bp=fee, mode=mode, **change, mean_bp=format(mean, ".15f"),
                                 mean_per_micro=format(factor, ".30f"), scope=SCOPE))
    folder.mkdir()
    write(folder, "accounts.csv", accounts)
    write(folder, "pairs.csv", gaps)


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        run(Path(sys.argv[1]))
