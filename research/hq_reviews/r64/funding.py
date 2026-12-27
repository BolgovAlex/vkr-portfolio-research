"""Совместная граница резерва и допустимого смещения на сохраненных заявках R63"""
import csv
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
X = HERE.parent
START = 100_000 * 10**6
BUY, SELL = 10003, 9997


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def constraints():
    data = X / "r63/fixed"
    day = read(data / "daily.csv")
    submissions = read(data / "orders.csv")
    payment = read(data / "events.csv")
    settlement = read(X / "r25/results/terra_b/final/settlements.csv")
    dates = ["2019-12-31"] + [r["date"] for r in read(X / "r25/inputs/sessions.csv")
                              if r["date"] <= "2020-04-30"]
    assert dates == sorted(set(dates)) and len(dates) == 84
    index = {d: i for i, d in enumerate(dates)}
    unlock = {r["sale_date"]: r["first_open_strictly_after"] for r in settlement}
    cash = {(r["model"], r["date"]): int(r["cash"]) for r in day}
    assert len(cash) == len(day) == 3 * len(dates) and len(submissions) == 142
    lines, limits = [], []
    for model in "HBM":
        orders = [r for r in submissions if r["model"] == model]
        receipts = [(index[r["date"]], int(r["amount_micro"])) for r in payment
                    if r["model"] == model and r["action"] == "PAY_AFTER_TRADE"]
        assert all(amount >= 0 for t, amount in receipts)
        purchases, sales = [], []
        reserve = Counter()
        for row in orders:
            n, f, p, l = (int(row[key]) for key in ("order", "fill", "close_cents", "limit_cents"))
            signal, date = row["signal"], row["date"]
            t = index[date]
            assert n and t == index[signal] + 1 and p > 0 and l > 0
            slack = l - p if n > 0 else p - l
            assert f == (n if slack >= 0 else 0)
            assert int(row["fee_micro"]) == abs(f) * p * 3
            if n > 0:
                reserve[signal] += n * l * BUY
            if f:
                limits.append((slack, model, date, row["security_id"]))
                if f > 0:
                    purchases.append((t, f * p * BUY, f * BUY))
                else:
                    sales.append((index[unlock[date]], -f * p * SELL, -f * SELL))
        for t, date in enumerate(dates):
            observed = START + sum(v for a, v, b in sales if a <= t)
            observed += sum(v for a, v in receipts if a <= t)
            observed -= sum(v for a, v, b in purchases if a <= t)
            assert observed == cash[model, date], (model, date, observed)
        for signal in sorted({r["signal"] for r in orders}):
            s = index[signal]
            for t, phase, blocked in ((s, "submit", reserve[signal]), (s + 1, "debit", 0)):
                cost = blocked + sum(v for a, v, b in purchases if a <= t)
                slope = sum(b for a, v, b in purchases if a <= t)
                # Выплаты после торгов. На подаче и при следующем списании край один
                dividends = [sum(v for a, v in receipts if a + j <= s) for j in range(len(dates))]
                released = [(sum(v for a, v, b in sales if a + k <= t),
                             sum(b for a, v, b in sales if a + k <= t)) for k in range(len(dates))]
                lines.append((model, dates[t], phase, START - cost, slope, dividends, released))
    assert len(lines) == 24 and len(limits) == 122
    return lines, min(limits), len(dates)


def boundary(lines, ceiling, k, j):
    cuts = []
    for model, date, phase, balance, slope, dividends, released in lines:
        paid, lost = released[k]
        headroom, drag = balance + dividends[j] + paid, slope + lost
        if headroom < 0:
            limit = -1
        elif drag:
            limit = headroom // drag
        else:
            continue
        cuts.append((limit, date, model, phase, headroom, drag))
    cap, date, model, phase, amount, unit = min(cuts)
    d = min(ceiling, cap)
    # Отдельная проверка обеих соседних целочисленных цен
    for test in (d, d + 1):
        if test >= 0:
            feasible = all(b + div[j] + rel[k][0] >= test * (r + rel[k][1])
                           for m, t, p, b, r, div, rel in lines)
            assert (test <= ceiling and feasible) == (test == d)
    return (d, cap, date, model, phase, amount, unit)


def figure(path, grid, limit):
    width, height = 986, 500
    left, unit = 323, 8
    groups = []
    first = 0
    for j in range(1, len(grid) + 1):
        if j == len(grid) or grid[0][j] != grid[0][first]:
            groups.append((str(first) + "-" + str(j - 1), grid[0][first]))
            first = j
    stop = next(k for k, row in enumerate(grid) if max(row) < 0)
    assert len(groups) == 4 and limit < 76
    assert all(row == grid[0] for row in grid[:stop])
    assert all(max(row) < 0 for row in grid[stop:])
    navy, blue, teal, orange = "#122e48", "#395a77", "#03756d", "#8d351f"
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
           '<title>Граница изменения цены при сохранении лимитов и резерва</title>',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, txt, size=20, color=navy, weight=400):
        svg.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}">{txt}</text>')

    label(26, 40, "Какой сдвиг цены допускает прежний пакет заявок", 28, navy, 700)
    label(26, 73, "США, январь - апрель 2020 г.   /   Общая граница H, B и M в центах за акцию", 19, blue)
    for x in range(0, 71, 10):
        pos = left + x * unit
        svg.append(f'<path d="M{pos} 122 V386" stroke="#d4dfe8"/>')
        label(pos - 6, 112, x, 16, blue)
    for i, (name, value) in enumerate([("Только лимиты цен", limit)] +
                                      [("Лаг выплат " + interval + " сесс.", n) for interval, n in groups]):
        y, color = 140 + i * 55, blue if i == 0 else teal
        label(27, y + 7, name)
        svg.append(f'<rect x="{left}" y="{y-13}" width="{value*unit}" height="26" fill="{color}"/>')
        label(left + value * unit + 10, y + 7, value, 21, color, 700)
    label(26, 419, f"Нижние четыре строки учитывают резерв и задержку выручки на 0-{stop-1} сессий", 19, teal)
    label(26, 461, f"При задержке выручки от {stop} сессий не хватает денег уже при исходной цене", 20, orange, 700)
    path.write_text("\n".join(svg + ["</g></svg>", ""]), encoding="utf-8")


def study(output):
    rows, (limit, book, date, issue), size = constraints()
    output.mkdir(parents=True, exist_ok=True)
    total = Counter()
    grid = []
    with (output / "joint.csv").open("w", newline="", encoding="utf-8") as dst:
        writer = csv.writer(dst, lineterminator="\n")
        writer.writerow("k,j_first,j_last,max_cents,financing_only_bound,date,model,phase,slack_micro,loss_per_cent_micro".split(","))
        for k in range(size):
            group = [boundary(rows, limit, k, j) for j in range(size)]
            grid.append([r[0] for r in group])
            total.update(grid[-1])
            start = 0
            for j in range(1, size + 1):
                if j == size or group[j] != group[start]:
                    writer.writerow([k, start, j - 1, *group[start]])
                    start = j
    for points in grid + list(zip(*grid)):
        assert all(a >= b for a, b in zip(points, points[1:]))
    assert sum(total.values()) == size**2
    with (output / "prices.csv").open("w", newline="", encoding="utf-8") as dst:
        writer = csv.writer(dst, lineterminator="\n")
        writer.writerow(["model", "cents", "buy_shares", "sold_shares", "impact_micro", "terminal_micro"])
        orders, daily = (read(X / "r63/fixed" / f) for f in ("orders.csv", "daily.csv"))
        for model in "HBM":
            fills = [int(r["fill"]) for r in orders if r["model"] == model]
            buys, sales = sum(max(0, f) for f in fills), sum(max(0, -f) for f in fills)
            nav, = [int(r["nav"]) for r in daily if r["date"] == "2020-04-30" and r["model"] == model]
            for d in sorted({0, *total} - {-1}):
                cost = d * (buys * BUY + sales * SELL)
                writer.writerow([model, d, buys, sales, cost, nav - cost])
    figure(output / "limits.svg", grid, limit)
    print("LIMIT", limit, book, date, issue, "GRID", sorted(total.items()))
    return grid


if __name__ == "__main__":
    study(Path(sys.argv[1]))
