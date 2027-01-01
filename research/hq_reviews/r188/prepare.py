"""Проекция опубликованных счетов. Никаких торговых решений."""

from collections import defaultdict
import csv
from decimal import Decimal as D, localcontext
import io
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r180 import feed as m03
from r188 import feed


def require(test, label):
    if not test:
        raise ValueError(f"STOP {label}")


def dec(x):
    return D(x.numerator) / D(x.denominator)


def fills(rows, rate):
    out = defaultdict(lambda: [D(0), D(0)])
    for date, quantity, price, commission in rows:
        amount = abs(D(quantity)) * D(price)
        require(commission == amount * rate / 10000, date)
        out[date][0] += amount
        out[date][1] += commission
    return out


def r67(book):
    base = feed.HQ / "r179/acceptance/output"
    trades = fills(
        (
            (r["execution"], r["fill"], r["price_usd"], D(r["fee_usd"]))
            for r in feed.read(base / "positions.csv")
            if r["book"] == book and r["fill"] not in ("", "0")
        ),
        3,
    )
    start = dict(
        book=book,
        signal=None,
        date="2019-12-31",
        phase="START",
        cash_usd=100000,
        pending_usd=0,
        rights_usd=0,
        equity_usd=0,
        nav_usd=100000,
        price_change_usd=None,
        earned_usd=None,
        fee_usd=None,
        paid_net_usd=None,
        settled_sales_net_usd=None,
        gross_usd=None,
    )
    out = [start]
    for r in feed.read(base / "journal.csv"):
        if r["book"] != book:
            continue
        amount, fee = trades.pop(r["date"], (0, 0))
        require(
            fee == D(r["fee_usd"])
            and D(r["unexplained_usd"]) == 0
            and D(r["cash_residual_usd"]) == 0,
            r["date"],
        )
        require(
            D(r["nav_usd"]) - D(out[-1]["nav_usd"])
            == D(r["price_change_usd"]) + D(r["earned_usd"]) - fee,
            r["date"],
        )
        require(
            r["phase"] == ("MODEL" if r["date"] < "2020-06-12" else "PLAN_CLOSE_3"),
            r["date"],
        )
        r["gross_usd"] = amount
        out.append({k: r[k] for k in start})
    require(not trades and len(out) == 253 and out[-1]["date"] == "2020-12-30", book)
    return out


def m03_days(key):
    b = m03.book(key)
    trades = fills(((date, q, v, D(f)) for date, _, q, v, f in b.fills), 10)
    dates = [b.schedule[0][0]] + [end for _, end in b.schedule]
    out = []
    for i, r in enumerate(b.daily):
        amount, fee = trades.pop(r.date, (0, 0))
        out.append(
            dict(
                book=key,
                date=r.date,
                phase="M03_R2" if i else "START",
                point=dates.index(r.date) if r.date in dates else None,
                cash_usd=dec(r.cash),
                pending_usd=dec(r.sales),
                rights_usd=dec(r.rights),
                equity_usd=dec(r.equity),
                nav_usd=dec(r.nav),
                gross_usd=amount if i else None,
                fee_usd=fee if i else None,
            )
        )
    require(
        not trades
        and [r["point"] for r in out if r["point"] is not None] == list(range(25)),
        key,
    )
    return out


def r133(key):
    source = feed.HQ / "r133/results/sol_2/output"
    rows = [r for r in feed.read(source / "years.csv") if r["book"] == key]
    strict, flat = sorted(
        (r for r in feed.horizons() if r["book"] == key), key=lambda r: r["months"]
    )
    require((strict["months"], flat["months"]) == (270, 300) and len(rows) == 25, key)
    out = [
        dict(
            book=key,
            date=strict["start"],
            phase="START",
            months=0,
            nav_usd=strict["nav_open_usd"],
            cumulative_fees_usd=0,
        )
    ]
    for i, r in enumerate(rows):
        if i == 22:
            out.append(
                dict(
                    book=key,
                    date=strict["end"],
                    phase="STRICT",
                    months=270,
                    nav_usd=strict["nav_usd"],
                    cumulative_fees_usd=strict["fees_usd"],
                )
            )
        require(
            i + 1997 == int(r["year"])
            and r["status"] == ("STRICT" if i < 22 else "FLAT"),
            key,
        )
        out.append(
            dict(
                book=key,
                date=r["end"],
                phase=r["status"],
                months=(i + 1) * 12,
                nav_usd=r["nav_usd"],
                cumulative_fees_usd=r["cumulative_fees_usd"],
            )
        )
    require(
        D(out[-1]["nav_usd"]) == flat["nav_usd"] and out[-1]["date"] == flat["end"], key
    )
    return out


def projection():
    tables = {}
    for panel, build in (("R67", r67), ("M03", m03_days), ("R133", r133)):
        calendar = None
        for key in feed.BOOKS[panel]:
            rows = build(key)
            dates = [r["date"] for r in rows]
            require(
                dates == sorted(set(dates)) and (calendar is None or calendar == dates),
                panel,
            )
            require(D(rows[0]["nav_usd"]) == 100000, panel)
            calendar = dates
            if panel != "R133":
                for r in rows:
                    require(
                        sum(
                            D(r[k + "_usd"])
                            for k in ("cash", "rights", "pending", "equity")
                        )
                        == D(r["nav_usd"])
                        > 0,
                        r["date"],
                    )
            dest = io.StringIO()
            writer = csv.DictWriter(dest, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            tables[feed.HERE / "shared" / f"{panel}-{key}.csv"] = (
                dest.getvalue().encode()
            )
        print(
            "coverage",
            panel,
            len(feed.BOOKS[panel]),
            len(calendar),
            calendar[0],
            calendar[-1],
        )
    return tables


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 60
        tables = projection()
    for path, blob in tables.items():
        if sys.argv[1:] == ["--write"]:
            with path.open("xb") as f:
                f.write(blob)
        else:
            require(len(sys.argv) == 1 and path.read_bytes() == blob, path.name)
