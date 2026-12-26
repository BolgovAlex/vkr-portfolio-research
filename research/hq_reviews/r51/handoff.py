"""Входы R51 из сохраненных строк разработки. Без пересчета решений и торговли."""
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
ROOT = HQ.parents[1]
MARKET = HQ / "r21/market/2020-01-31"
ASTRA = HQ / "r21/results/astra/cases"
LEVELS = HQ / "r50/inputs/panel.csv"
TRADES = HQ / "r50/inputs/trades.csv"
PRICES = HQ / "r33/results/astra/output/attribution.csv"
EVENTS = HQ / "r33/results/terra_b/output/rights.csv"
SOURCES = [LEVELS, TRADES, PRICES, EVENTS, MARKET / "marks.csv", MARKET / "closes.csv",
           MARKET / "forecast.json", *(ASTRA / (m + "_2020-01-31/matrices.json") for m in "HB")]
MODELS = "HBM"
SIGNAL, START, END = "2020-01-31", "2020-02-03", "2020-02-28"
SCOPE = "PREFIX_R25_R33"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def exact(x, unit=100):
    n = Decimal(x) * unit
    require(n == int(n), x)
    return int(n)


def rows(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def by(data, *cols):
    result = {}
    for r in data:
        k = tuple(r[c] for c in cols)
        require(k not in result, "duplicate", k)
        result[k] = r
    return result


def write(folder, name, data):
    with (folder / name).open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, fieldnames=data[0], lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def inputs():
    marks = by(rows(MARKET / "marks.csv"), "security_id")
    closes = by(rows(MARKET / "closes.csv"), "security_id")
    forecast = json.loads((MARKET / "forecast.json").read_bytes())
    ids = forecast["ids"]
    require(forecast["signal"] == SIGNAL and len(ids) == 16 and
            set(ids) == {s for (s,), v in marks.items() if v["active"] == "1"}, "universe")
    for m in "HB":
        mat = json.loads((ASTRA / (m + "_2020-01-31/matrices.json")).read_bytes())
        for scheme in ("once", "separate"):
            data = mat[scheme]["rows"]
            require(len(data) == 60 and all(len(r) == len(ids) for r in data), m, scheme)
    prices = by(rows(PRICES), "model", "security_id")
    require(marks.keys() == closes.keys() and len(marks) == 22 and
            set(prices) == {(m, s) for m in MODELS for (s,) in marks}, "prices")
    fills = rows(TRADES)
    require(len(fills) == 64 and all(t["scope"] == SCOPE and t["model"] in MODELS and
            t["execution"] in ("2020-01-02", START) and (t["security_id"],) in marks
            for t in fills), "trade coverage")
    trades = by(fills, "model", "execution", "security_id")
    levels = by(rows(LEVELS), "model", "date")
    result = []
    for (s,), mark in sorted(marks.items()):
        p = exact(closes[s,]["close_usd"])
        end = exact(prices["H", s]["end_price_usd"])
        require(mark["signal"] == SIGNAL and closes[s,]["date"] == START and
                0 < min(p, end) and mark["active"] in ("0", "1"), s)
        for m in MODELS:
            first = trades.get((m, "2020-01-02", s))
            t = trades.get((m, START, s))
            q = int(first["signed_qty"]) if first else 0
            d = int(t["signed_qty"]) if t else 0
            fee = int(t["commission_micro"]) if t else 0
            if t:
                require(t["signal"] == SIGNAL and int(t["price_cents"]) == p and
                        int(t["held"]) == q and int(t["mark_cents"]) == exact(mark["mark_usd"])
                        and fee == 3 * abs(d) * p, m, s, "execution")
            r = prices[m, s]
            require(p == exact(r["start_price_usd"]) and end == exact(r["end_price_usd"])
                    and r["symbol"] == prices["H", s]["symbol"] and
                    q + d == int(r["shares"]) >= 0 and
                    (s in ids or q + d == 0), m, s, "position")
            result.append(dict(model=m, security_id=s, symbol=r["symbol"], active=mark["active"],
                               column_index0=ids.index(s) if s in ids else "",
                               before=q, change=d, after=q+d,
                               mark_cents=exact(mark["mark_usd"]), close_0203_cents=p,
                               limit_cents=t["limit_cents"] if t else "",
                               fee_micro=fee, close_0228_cents=end, scope=SCOPE))
    for m in MODELS:
        for day, key in [(SIGNAL, "before"), (START, "after"), (END, "after")]:
            field = {SIGNAL:"mark_cents", START:"close_0203_cents", END:"close_0228_cents"}[day]
            equity = sum(r[key] * r[field] * 10000 for r in result if r["model"] == m)
            require(equity == int(levels[m, day]["equity_micro"]), m, day, "equity")
    return result


def run(folder):
    table = inputs()
    kit = [dict(path=p.relative_to(ROOT).as_posix(), sha256=hashlib.sha256(p.read_bytes()).hexdigest())
           for p in sorted(SOURCES)]
    folder.mkdir()
    write(folder, "kit.csv", kit)
    write(folder, "positions.csv", table)
    print("MATCH 9 sources, 22 issues, 66 positions, 9 marked equity values and 4 matrix dimensions")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
