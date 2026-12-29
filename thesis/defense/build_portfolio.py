"""Показать уже принятый модельный счет R68 без нового торгового расчета"""

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[1] / "research/hq_reviews/r68/shared"


def rows(name):
    with (DATA / f"{name}.csv").open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def numbers(row, keys):
    return [int(row[k]) for k in keys.split()]


def account(model, accounts, lots, batches, orders):
    days = {}
    for row in accounts:
        if row["model"] != model:
            continue
        d = row["date"]
        nav, *parts = numbers(row, "nav_micro stock_micro cash_micro pending_micro rights_micro")
        require(d not in days and nav == sum(parts), (model, d))
        days[d] = [nav, *parts]
    require(
        len(days) == 253
        and list(days) == sorted(days)
        and days["2019-12-31"][0] == 100_000_000_000
        and list(days)[-1] == "2020-12-30",
        model,
    )
    moves = []
    for b in sorted((b for b in batches if b["model"] == model), key=lambda b: b["signal"]):
        day = b["execution"]
        signal = b["signal"]
        pos = {r["security_id"]: r for r in lots if r["date"] == day and r["model"] == model}
        tickets = {r["security_id"]: r for r in orders if r["execution"] == day and r["model"] == model}
        require(len(tickets) == int(b["lines"]) and signal < day, (model, day))
        lines = []
        for code in sorted(set(pos) | set(tickets)):
            prev, current = numbers(pos[code], "prior current") if code in pos else [0, 0]
            r = tickets.get(code)
            sent = fill = fee = 0
            limit = price = release = None
            if r:
                sent, fill, fee, limit, price = numbers(r, "sent filled fee_micro limit_cents close_cents")
                require(r["signal"] == signal and prev == int(r["held"]), (model, day, code))
                release = r["release"] or None
            require(prev + fill == current and code.startswith("CUSIP."), (day, code))
            if code in pos:
                mark = int(pos[code]["close_cents"])
                require(price is None or mark == price, (day, code))
                price = mark
            if current or sent or prev:
                lines.append([code[6:], prev, sent, fill, current, limit, price, fee, release])
        require(sum(x[4] * x[6] * 10000 for x in lines) == days[day][1], (model, day, "позиции"))
        moves.append(dict(signal=signal, day=day, before=days[signal], after=days[day], lines=lines))
    require(
        len(moves) == 12
        and sum(bool(x[2]) for b in moves for x in b["lines"]) == sum(r["model"] == model for r in orders),
        model,
    )
    return dict(moves=moves, history=[[d, r[0]] for d, r in days.items()], end=days["2020-12-30"])


def main(dest):
    inputs = [rows(n) for n in ("accounts", "lots", "batches", "orders")]
    require([len(x) for x in inputs] == [759, 7862, 36, 431], "срез R68")
    books = {k: account(k, *inputs) for k in "BHM"}
    body = json.dumps(books, separators=(",", ":")).replace("<", r"\u003c")
    html = (HERE / "portfolio.template.html").read_text(encoding="utf-8")
    require(html.count("{{BOOKS}}") == 1, "шаблон")
    with dest.open("x", encoding="utf-8", newline="\n") as out:
        out.write(html.replace("{{BOOKS}}", body))
    print("R68 OK 36 пакетов, 431 подача, 759 оценок")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
