"""R100. Общие границы месяцев и однократная оценка выхода"""

import csv
import hashlib
import sys
from fractions import Fraction
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PRICE_BP = (0, 10, 50, 100, 500)
FEE_BP = (0, 3, 5, 10, 25, 50)
ACCOUNTS = tuple(product(("2019", "2020", "2021"), "HBM"))
COLUMNS = ("cash_micro", "sales_micro", "rights_micro", "stocks_micro")


def need(ok, *details):
    if not ok:
        raise ValueError(details)


def micro(src):
    amount = Fraction(src) * 1_000_000
    need(amount.denominator == 1, src)
    return int(amount)


def mark(row, b, f):
    """Отметка после всех операций, без округления отдельных компонент"""
    cash, sales, rights, stocks = (int(row[k]) for k in COLUMNS)
    nav = int(row["nav_micro"])
    need(nav == cash + sales + rights + stocks and nav > 0 and stocks >= 0, row["date"], "balance")
    need(0 <= b <= 500 and 0 <= f <= 50, b, f)
    gross = Fraction(stocks * (10000 - b), 10000)
    fee = gross * Fraction(f, 10000)
    net = gross - fee
    value = cash + sales + rights + net
    need(nav - value == stocks - gross + fee and value > 0, row["date"])
    return dict(row, b=b, f=f, gross_micro=gross, fee_micro=fee, net_micro=net, value_micro=value)


def table(filename, keys):
    with filename.open(encoding="utf-8", newline="") as stream:
        index = {}
        for row in csv.DictReader(stream):
            key = tuple(row[k] for k in keys.split())
            need(key not in index and None not in row, key)
            index[key] = row
    return index


def save(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def packet(row, turn, day):
    k = (row["year"], row["model"], row["month"])
    need(
        all(
            row[s] == turn[s]
            for s in ("year", "model", "month", "end", "execution", "recorded", "submitted")
        ),
        k,
    )
    recorded = int(row["recorded"])
    missing = int(row["submitted"]) - recorded
    need(missing == int(turn["missing"]) >= 0, k)
    gross = int(row["buy_micro"]) + int(row["sell_micro"])
    fees = int(row["fees_micro"])
    nav = int(day["nav_micro"])
    need(
        gross == micro(turn["gross_usd"]) and fees == micro(turn["fees_usd"]) and gross * 3 == 10000 * fees,
        k,
        "nominal",
    )
    need(nav == micro(turn["nav_after_usd"]) and row["execution"] == day["date"], k, "close")
    initial = k[2] == "1"
    proxy = micro(turn["pre_proxy_usd"])
    need(proxy == (100_000_000_000 if initial else nav + fees), k, "base")
    need(turn["strict_status"] == ("OK" if initial else "UNKNOWN"), k, "evidence")
    return dict(
        year=k[0],
        model=k[1],
        month=k[2],
        execution=row["execution"],
        gross_micro=gross,
        fees_micro=fees,
        nav_after_micro=nav,
        proxy_micro=proxy,
        strict_status=turn["strict_status"],
        recorded=recorded,
        missing=missing,
    )


def main(dest):
    p = HERE.parent / "r99" / "shared"
    old = HERE.parent / "r95" / "shared" / "packets.csv"
    paths = [p / "days.csv", p / "years.csv", p / "packets.csv", old]
    names = {f.relative_to(ROOT).as_posix(): f for f in paths}
    manifest = {
        n: h for h, n in (line.split("  ", 1) for line in (HERE / "inputs.sha256").read_text().splitlines())
    }
    need({k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in names.items()} == manifest, "inputs")
    days, years, packets, archive = (
        table(f, "year model" + k) for f, k in zip(paths, (" date", "", " month", " month"), strict=True)
    )
    need(
        len(days) == 2280
        and set(years) == set(ACCOUNTS)
        and len(packets) == 108
        and packets.keys() == archive.keys(),
        "keys",
    )
    months, turnover, end = [], [], []
    for y, m in ACCOUNTS:
        info = years[y, m]
        timeline = sorted(dt for year, model, dt in days if (year, model) == (y, m))
        need(
            timeline[0] == info["start"]
            and timeline[-1] == info["end"]
            and len(timeline) == 1 + int(info["transitions"]),
            y,
            m,
        )
        for dt in timeline:
            mark(days[y, m, dt], 0, 0)
        previous = days[y, m, timeline[0]]
        need(int(previous["nav_micro"]) == 100_000_000_000 and int(previous["stocks_micro"]) == 0, y, m)
        for month in range(1, 13):
            key = y, m, str(month)
            row = packets[key]
            dt = row["end"]
            need(dt == max(d for d in timeline if d.startswith(f"{y}-{month:02d}-")), key)
            need(row["signal"] == previous["date"] and previous["date"] < row["execution"] <= dt, key)
            current = days[y, m, dt]
            months.append(
                dict(
                    current,
                    month=month,
                    transitions=timeline.index(dt),
                    prev_date=previous["date"],
                    prev_nav_micro=previous["nav_micro"],
                    submitted=row["submitted"],
                    recorded=row["recorded"],
                )
            )
            turnover.append(packet(row, archive[key], days[y, m, row["execution"]]))
            previous = current
        need(info["nav_micro"] == previous["nav_micro"], y, m, "end")
        end.extend(mark(previous, b, f) for b, f in product(PRICE_BP, FEE_BP))
    need(
        sum(t["missing"] for t in turnover) == 25 and sum(t["recorded"] for t in turnover) == 1387,
        "coverage",
    )
    dest.mkdir()
    for name, rows in [
        ("days", list(days.values())),
        ("months", months),
        ("turnover", turnover),
        ("end", end),
    ]:
        save(dest, name, rows)
    print("R100", len(days), len(months), len(turnover), len(end))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
