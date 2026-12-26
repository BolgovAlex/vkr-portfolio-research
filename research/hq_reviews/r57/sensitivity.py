"""Влияние способа завершения счета на чувствительность к единой ставке."""
import csv
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys

INPUT = Path(__file__).resolve().parents[1] / "r56" / "inputs"
SCOPE = "PREFIX_R25_R33"
RATES = (0, 3, 5, 10, 25, 50)
PAIRS = ("B-H", "H-M", "B-M")


def require(ok, *info):
    if not ok:
        raise ValueError(("STOP", *info))


def source(filename, columns, size):
    records = {}
    with (INPUT / filename).open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            key = tuple(row[c] for c in columns.split())
            require(key not in records and row["scope"] == SCOPE, filename, key)
            records[key] = row
    require(len(records) == size, filename, len(records))
    return records


def write(folder, name, rows):
    with (folder / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sign(x):
    return int(x > 0) - int(x < 0)


def compute(folder):
    daily = source("daily.csv", "model fee_bp date", 738)
    trades = source("trades.csv", "model execution security_id", 64)
    positions = source("terminal.csv", "model security_id", 30)
    amounts, pairs = [], []
    for mode in ("MARK", "EXIT"):
        values, costs, flags = {}, {}, {}
        for m in "HBM":
            gross = sum(abs(int(r["signed_qty"])) * int(r["price_cents"])
                        for (book, day, sid), r in trades.items() if m == book)
            holdings = sum(int(r["shares"]) * int(r["cents"])
                           for (book, sid), r in positions.items() if m == book)
            base = int(daily[m, "0", "2020-02-28"]["nav_micro"])
            costs[m] = gross + (holdings if mode == "EXIT" else 0)
            for rate in RATES:
                row = daily[m, str(rate), "2020-02-28"]
                require(int(row["equity_micro"]) == holdings * 10000 and
                        int(row["nav_micro"]) == base - rate * gross, m, rate)
                value = base - rate * costs[m]
                require(value > 0 and row["status"] in ("FIXED", "PRO_FORMA"), m, rate)
                values[m, rate], flags[m, rate] = value, row["status"]
                amounts.append(dict(mode=mode, model=m, fee_bp=rate, base_micro=base,
                                    trades_cents=gross, stock_cents=holdings, charge_base_cents=costs[m],
                                    value_micro=value, status=row["status"], scope=SCOPE))
        for pair in PAIRS:
            i, j = pair.split("-")
            dollar = costs[j] - costs[i]
            scale = costs[j] * (values[i, 0] - values[j, 0])
            turnover = dollar * values[j, 0]
            slope = scale + turnover
            means = {}
            for rate in RATES:
                p, q = values[i, rate], values[j, rate]
                require(slope == costs[j]*p - costs[i]*q, mode, pair, rate)
                means[rate] = D(5000) * (D(p)/q).ln()
            for l, r in zip(RATES, RATES[1:]):
                require(sign(means[r] - means[l]) == sign(slope), pair, mode, l, r)
            funded = all(flags[k, b] == "FIXED" for k in (i, j) for b in (3, 10))
            pairs.append(dict(mode=mode, pair=pair, cash_slope_micro=dollar, scale=scale,
                              turnover=turnover, log_numerator=slope, cash_direction=sign(dollar),
                              log_direction=sign(slope), cash_change_micro=7*dollar,
                              mean_3_bp=format(means[3], ".15f"), mean_10_bp=format(means[10], ".15f"),
                              change_bp=format(means[10]-means[3], ".15f"),
                              status_3_to_10="FIXED" if funded else "PRO_FORMA", scope=SCOPE))
    folder.mkdir()
    write(folder, "levels.csv", amounts)
    write(folder, "slopes.csv", pairs)


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        compute(Path(sys.argv[1]))
