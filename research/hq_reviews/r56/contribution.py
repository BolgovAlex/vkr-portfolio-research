"""Вклад каждой группы сделок в изменение среднего логарифмического прироста."""
import csv
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys

INPUT = Path(__file__).resolve().parents[1] / "r55" / "inputs"
SCOPE = "PREFIX_R25_R33"
DATES = ("2019-12-31", "2020-01-31", "2020-02-28")
EXEC = ("2020-01-02", "2020-02-03")
CATEGORIES = ("JAN_BUY", "JAN_SELL", "FEB_BUY", "FEB_SELL")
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


def figures(model, days, trades):
    groups = dict.fromkeys(CATEGORIES, 0)
    reserve = [0, 0]
    for (m, date, _), row in trades.items():
        if m != model:
            continue
        i = EXEC.index(date)
        q, price, limit = (int(row[c]) for c in ("signed_qty", "price_cents", "limit_cents"))
        amount = abs(q) * price
        require(q and price > 0 and limit > 0 and q * (price - limit) <= 0, m, date)
        require(int(row["commission_micro"]) == 3 * amount and row["signal"] == DATES[i], row)
        groups[CATEGORIES[2 * i + (q < 0)]] += amount
        if q > 0:
            reserve[i] += q * limit
    total = sum(groups.values())
    require(not groups["JAN_SELL"] and min(reserve) > 0, model)
    terminal = int(days[model, DATES[2]]["nav_micro"])
    cash = [int(days[model, date]["cash_micro"]) for date in DATES[:2]]
    require(cash[0] == int(days[model, DATES[0]]["nav_micro"]) == 100_000_000_000, model)
    values = {}
    for rate in (3, 10):
        value = terminal - (rate - 3) * total
        require(value > 0, model, rate)
        slack = [balance - (10000 + rate) * limit for balance, limit in zip(cash, reserve)]
        slack[1] -= (rate - 3) * groups["JAN_BUY"]
        values[rate] = (value, min(slack) >= 0)
    drag = 5000 * (D(values[10][0]) / values[3][0]).ln()
    return values, {k: (v, drag * v / total if total else D(0)) for k, v in groups.items()}


def fixed(x):
    return format(x, ".15f")


def compute(folder):
    days = source("days.csv", "model date", 123)
    trades = source("trades.csv", "model execution security_id", 64)
    books = {m: figures(m, days, trades) for m in "HBM"}
    parts, totals = [], []
    for pair in PAIRS:
        a, b = pair.split("-")
        (left, g), (right, h) = books[a], books[b]
        mean, status = {}, {}
        for rate in (3, 10):
            mean[rate] = 5000 * (D(left[rate][0]) / right[rate][0]).ln()
            status[rate] = "FIXED" if left[rate][1] and right[rate][1] else "PRO_FORMA"
        effect = D(0)
        relative_fee = 0
        for group in CATEGORIES:
            change = g[group][1] - h[group][1]
            charge = 7 * (g[group][0] - h[group][0])
            effect += change
            relative_fee += charge
            parts.append(dict(pair=pair, group=group, left_nominal_micro=g[group][0] * 10000,
                              right_nominal_micro=h[group][0] * 10000,
                              extra_cost_diff_micro=charge, mean_change_bp=fixed(change),
                              status_10=status[10], scope=SCOPE))
        require(abs(effect - (mean[10] - mean[3])) < D("1e-44"), pair)
        require(relative_fee == (left[3][0] - right[3][0]) - (left[10][0] - right[10][0]), pair)
        totals.append(dict(pair=pair, mean_3_bp=fixed(mean[3]), mean_10_bp=fixed(mean[10]),
                           mean_change_bp=fixed(effect), extra_cost_diff_micro=relative_fee,
                           status_3=status[3], status_10=status[10], scope=SCOPE))
    folder.mkdir()
    write(folder, "components.csv", parts)
    write(folder, "changes.csv", totals)


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 55
        compute(Path(sys.argv[1]))
