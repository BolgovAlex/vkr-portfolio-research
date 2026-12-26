"""Передача префикса R25 и R33 и отдельной потребности на третьем сигнале."""
import csv
import hashlib
from fractions import Fraction
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
SOURCES = {
    "r50/inputs/panel.csv": "9eda24187ea47abe335d875684f76ca6b252456a9208d45db5b471d206d715d0",
    "r50/inputs/trades.csv": "974d166ead538dd2cf19ba99d02447aa8c99fed52fe7cee97a74823a07cd028a",
    "r50/results/sol_3/output/rights_daily.csv": "ba3d3c410d7f22607e25691693da2151463ab5a5a6c64b9d349d7ac2239533ca",
    "r51/inputs/positions.csv": "1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18",
    "r45/results/sol_1/output/packets.csv": "13f6be0fbba9534f17003aca4092e44017c08764b57ebe91e516847ec23f9f0f",
    "r44/inputs/cash.csv": "8baaa59fa742ea268b311b6fbf67b744a4e0aa3cd92bf06963116b852af5d6bf"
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
        inputs[path.stem] = list(csv.DictReader(data.decode().splitlines()))
        kit.append(dict(path=path.relative_to(HQ.parents[1]).as_posix(), sha256=digest))

    def money(value):
        amount = Fraction(value) * 10**6
        require(amount.denominator == 1, "money")
        return int(amount)

    times = {(r["model"], r["date"]): r for r in inputs["rights_daily"]}
    require(len(times) == len(inputs["rights_daily"]) == 123, "events")
    days = []
    for r in inputs["panel"]:
        t = times[r["model"], r["date"]]
        require(r["step"] == t["step"] and r["rights_micro"] == t["open_rights_micro"] and
                r["scope"] == t["scope"] == SCOPE, "balance", r["date"])
        days.append(dict(r, grants_micro=t["grants_micro"], payments_micro=t["payments_micro"],
                         released_sales_micro=t["released_sales_micro"]))
    trades = inputs["trades"]
    holdings = {(r["model"], r["security_id"]): r for r in inputs["positions"]}
    require(len(holdings) == len(inputs["positions"]) == 66 and len(trades) == 64, "orders")
    first = {}
    for t in trades:
        key = (t["model"], t["security_id"])
        require(t["scope"] == SCOPE and int(t["commission_micro"]) ==
                3 * abs(int(t["signed_qty"])) * int(t["price_cents"]), "fee", key)
        if t["execution"] == "2020-01-02":
            require(key not in first and t["signed_qty"] == holdings[key]["before"], key)
            first[key] = t["price_cents"]
    marks = []
    for key, r in sorted(holdings.items()):
        require(r["scope"] == SCOPE and (int(r["before"]) > 0) == (key in first), key)
        for date, count, cents in (("2020-01-02", "before", first.get(key)),
                                   ("2020-01-31", "before", r["mark_cents"]),
                                   ("2020-02-03", "after", r["close_0203_cents"]),
                                   ("2020-02-28", "after", r["close_0228_cents"])):
            if int(r[count]):
                marks.append(dict(model=key[0], date=date, security_id=key[1], symbol=r["symbol"],
                                  shares=r[count], cents=cents, scope=SCOPE))
    controls = {(r["model"], r["date"]): int(r["equity_micro"]) for r in days}
    for model in "HBM":
        for date in ("2020-01-02", "2020-01-31", "2020-02-03", "2020-02-28"):
            value = sum(10000 * int(x["shares"]) * int(x["cents"]) for x in marks
                        if x["model"] == model and x["date"] == date)
            require(controls[model, date] == value, model, date)
    next_buys = []
    for x in inputs["packets"]:
        require(x["submission"] == "STOP" and x["signal"] == "2020-02-28", "closed")
        if int(x["change"]) > 0:
            next_buys.append(dict(model=x["model"], security_id=x["security_id"],
                                  quantity=x["change"], limit_cents=x["limit_cents"],
                                  submission="STOP", scope="PREPARATION_ONLY"))
    require(len(next_buys) == 27 and len(inputs["cash"]) == 3, "third")
    for x in inputs["cash"]:
        booked = sum(10003 * int(t["quantity"]) * int(t["limit_cents"]) for t in next_buys
                     if t["model"] == x["model"])
        require(booked == money(x["reserve_usd"]), "reserve", x["model"])
    folder.mkdir()
    for name, rows in (("kit", kit), ("days", days), ("trades", trades),
                       ("positions", marks), ("next_buys", next_buys)):
        write(folder, name + ".csv", rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
