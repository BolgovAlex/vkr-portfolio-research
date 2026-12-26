"""Перенос сохраненных входов одного межсигнального интервала без расчета ошибок."""
import csv
import hashlib
import json
from fractions import Fraction
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
SIGNAL = "2019-12-31"
JAN, FEB = "2020-01-31", "2020-02-03"
P = "r21/market/" + SIGNAL + "/"
Q = "r21/market/" + JAN + "/"
SOURCES = {
    "r21/market/2019-12-31/marks.csv": "65b63cac1487c36a55989965bf8345151ee5de3ccec769df127ea7fbd2ebc4b5",
    "r21/market/2019-12-31/closes.csv": "1f5ac788282222eb242bf5db186d0681603c472b4ff810a023096ae3a5c070ed",
    "r21/market/2019-12-31/events.csv": "3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a",
    "r21/market/2019-12-31/forecast.json": "376a8317e39bb1eb373835ef04998465d18eac6eff5488e2d49fe229aac58038",
    "r21/market/2020-01-31/closes.csv": "794dbb43c0172ff21061ab397cb2290b68eafdd01ad4b806c7dfed729c73f9fd",
    "r21/market/2020-01-31/events.csv": "7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24",
    "r21/results/astra/cases/B_2019-12-31/matrices.json": "d820f1440841772f3e9ebb3def9a0575c70b85423de3346652351955b1612454",
    "r21/results/astra/cases/H_2019-12-31/matrices.json": "511df56c8bc0ff3fca356a8873b602665f1f2611576bbc899477f796756979da",
    "r50/inputs/trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
    "r51/inputs/positions.csv": "1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18"
}


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def write(folder, name, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def run(folder):
    kit, inputs = [], {}
    for file, digest in SOURCES.items():
        path = HQ / file
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == digest, file)
        if file.endswith(".csv"):
            inputs[file] = list(csv.DictReader(data.decode().splitlines()))
        kit.append(dict(path=path.relative_to(HQ.parents[1]).as_posix(), sha256=digest))
    forecast = json.loads((HQ / P / "forecast.json").read_bytes())
    ids = forecast["ids"]
    require(forecast["signal"] == SIGNAL and len(set(ids)) == len(ids) == 16, "ids")
    for book in "HB":
        path = HQ / "r21/results/astra/cases" / (book + "_" + SIGNAL) / "matrices.json"
        matrices = json.loads(path.read_bytes())
        for rounding in ("once", "separate"):
            rows = matrices[rounding]["rows"]
            require(len(rows) == 60 and all(len(r) == 16 for r in rows), book, rounding)

    def number(row, field, scale=100):
        v = Fraction(row[field]) * scale
        require(v.denominator == 1, field)
        return int(v)

    def by_id(file, field=None, value=None, model=None):
        data = {}
        for r in inputs[file]:
            k = r["security_id"]
            if k not in ids or (model and r["model"] != model):
                continue
            if field and r[field] != value:
                continue
            require(k not in data and r.get("scope", SCOPE) == SCOPE, file, k)
            data[k] = r
        return data

    marks = by_id(P + "marks.csv")
    start = by_id(P + "closes.csv", "date", "2020-01-02")
    mid = by_id(P + "closes.csv", "date", JAN)
    end = by_id(Q + "closes.csv", "date", FEB)
    events = by_id(P + "events.csv")
    require(len(events) == 5 and not inputs[Q + "events.csv"], "events")
    require(marks.keys() == start.keys() == mid.keys() == end.keys() == set(ids), "prices")
    assets, portfolio, symbols = [], [], {}
    for model in "HBM":
        held = by_id("r51/inputs/positions.csv", model=model)
        trades = by_id("r50/inputs/trades.csv", "signal", SIGNAL, model)
        require(held.keys() == set(ids), model, "positions")
        for i, k in enumerate(ids):
            r, t = held[k], trades.get(k)
            n = int(r["before"])
            require(symbols.setdefault(k, r["symbol"]) == r["symbol"], k)
            require(number(end[k], "close_usd") == int(r["close_0203_cents"]), k, FEB)
            require(n >= 0 and (t is not None) == (n > 0), model, k)
            if t:
                require(t["execution"] == "2020-01-02" and t["held"] == "0"
                        and int(t["signed_qty"]) == n
                        and int(t["price_cents"]) == number(start[k], "close_usd")
                        and int(t["mark_cents"]) == number(marks[k], "mark_usd"), model, k)
            portfolio.append(dict(model=model, security_id=k, index0=i, shares=n,
                                  fee_micro=t["commission_micro"] if t else 0,
                                  limit_cents=t["limit_cents"] if t else "", scope=SCOPE))
    for i, k in enumerate(ids):
        event = events.get(k)
        assets.append(dict(index0=i, security_id=k, symbol=symbols[k],
                           mark_cents=number(marks[k], "mark_usd"),
                           entry_cents=number(start[k], "close_usd"),
                           jan_cents=number(mid[k], "close_usd"),
                           end_cents=number(end[k], "close_usd"),
                           ex=event["date"] if event else "",
                           amount_micro=number(event, "per_share_usd", 10**6) if event else "",
                           scheduled=event["scheduled_date"] if event else "", scope=SCOPE))
    folder.mkdir()
    write(folder, "kit.csv", kit)
    write(folder, "assets.csv", assets)
    write(folder, "portfolio.csv", portfolio)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
