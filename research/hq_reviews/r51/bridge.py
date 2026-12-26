"""Вклады в разность логарифмического роста сохраненных счетов R50."""
import csv
import hashlib
import sys
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from pathlib import Path

INPUT = Path(__file__).resolve().parents[1] / "r50" / "inputs"
PANEL = "9eda24187ea47abe335d875684f76ca6b252456a9208d45db5b471d206d715d0"
TRADES = "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a"
SCOPE = "PREFIX_R25_R33"
BLOCKS = {"WHOLE": (0, 40), "JAN": (0, 21), "FEB": (21, 40),
          "JAN_TRADE": (0, 1), "JAN_HOLD": (1, 21),
          "FEB_TRADE": (21, 22), "FEB_HOLD": (22, 40)}
ITEMS = ("price", "entitlement", "commission")
TRADE_DAYS = {"2020-01-02", "2020-02-03"}


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def read(name, digest):
    data = (INPUT / name).read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, name)
    rows = list(csv.DictReader(data.decode().splitlines()))
    require(all(r["scope"] == SCOPE for r in rows), name)
    return rows


def show(x):
    v = x.quantize(D("0.000001"), rounding=ROUND_HALF_EVEN)
    return format(v.copy_abs() if v == 0 else v, "f")


def save(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def contributions(old, new, flows):
    """Три денежные статьи дня и их распределение по логарифмическому приросту"""
    nominal = sum(int(t["signed_qty"]) * int(t["price_cents"]) * 10000 for t in flows)
    fee = sum(int(t["commission_micro"]) for t in flows)
    def change(field):
        return int(new[field + "_micro"]) - int(old[field + "_micro"])
    move = change("equity") - nominal
    rights = change("cash") + change("pending") + change("rights") + nominal + fee
    v, w = int(old["nav_micro"]), int(new["nav_micro"])
    require(min(v, w) > 0 and move + rights - fee == w - v, new["model"], new["date"])
    rate = (D(w) / v).ln() / (w - v) if w != v else D(1) / v
    return {name: (x, 10000 * rate * x) for name, x in zip(ITEMS, (move, rights, -fee))}


def run(folder):
    panel = read("panel.csv", PANEL)
    trades = read("trades.csv", TRADES)
    daily, totals = [], []
    dates, ratios, effects = {}, {}, {}
    for model in "HBM":
        book = [r for r in panel if r["model"] == model]
        executions = [r for r in trades if r["model"] == model]
        require([int(r["step"]) for r in book] == list(range(41)), model, "steps")
        require({r["execution"] for r in executions} == TRADE_DAYS, model, "orders")
        for t, r in enumerate(book):
            require(dates.setdefault(t, r["date"]) == r["date"], model, t)
            if t == 0:
                continue
            flows = [e for e in executions if e["execution"] == dates[t]]
            require(bool(flows) == (t in (1, 22)), model, t)
            parts = contributions(book[t - 1], r, flows)
            effects[model, t] = parts
            daily.append(dict(model=model, step=t, date=dates[t],
                              **{k + "_micro": parts[k][0] for k in ITEMS},
                              **{k + "_bp": show(parts[k][1]) for k in ITEMS}, scope=SCOPE))
        for name, (a, b) in BLOCKS.items():
            ratios[model, name] = Fraction(int(book[b]["nav_micro"]), int(book[a]["nav_micro"]))

    for name, (a, b) in BLOCKS.items():
        by_pair = {}
        for pair in ("B-H", "H-M", "B-M"):
            left, right = pair.split("-")
            ratio = ratios[left, name] / ratios[right, name]
            parts = {k: sum(effects[left, i][k][1] - effects[right, i][k][1]
                            for i in range(a + 1, b + 1)) for k in ITEMS}
            total = 10000 * (D(ratio.numerator) / ratio.denominator).ln()
            require(abs(total - sum(parts.values())) < D("1e-40"), pair, name)
            by_pair[pair] = parts
            totals.append(dict(period=name, pair=pair, start=dates[a], end=dates[b],
                               factor=f"{ratio.numerator}/{ratio.denominator}",
                               sign=(ratio > 1) - (ratio < 1),
                               **{k + "_bp": show(parts[k]) for k in ITEMS},
                               total_bp=show(total), scope=SCOPE))
        for k in ITEMS:
            require(abs(by_pair["B-H"][k] + by_pair["H-M"][k] - by_pair["B-M"][k])
                    < D("1e-40"), name, k)
    folder.mkdir()
    save(folder / "contributions.csv", daily)
    save(folder / "pairs.csv", totals)
    print("MATCH 120 daily changes and 21 paired log differences")


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 50
        ctx.rounding = ROUND_HALF_EVEN
        run(Path(sys.argv[1]))
