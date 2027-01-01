"""Сверка версии исходных сводок до передачи задач."""

import argparse
import csv
from decimal import Decimal as D
import io
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r190 import feed


def check(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def extract(r, keys):
    return {k: r[k] for k in keys.split()}


def one(rows, **filters):
    (r,) = [r for r in rows if all(r[k] == v for k, v in filters.items())]
    return r


def build():
    cal, old, books, yearly, hor, risk, phases, limits, windows = [
        feed.read(feed.ROOT / p) for p in feed.INPUTS
    ]
    check(
        len(cal) == 300 and len(hor) == 8 and len(phases) == 48 and len(yearly) == 100,
        "size",
    )
    cases = [r for r in old if r["version"] == "R131"]
    keyed = {(r["day"], r["book"]): r for r in cases}
    check(len(keyed) == len(cases) == 1200, "keys")
    start = "1996-12-31"
    months = []
    for i, r in enumerate(cal, 1):
        check(r["day"] == start and start < r["end"], i)
        strict = r["strict_out"] == "True"
        check(strict == (i <= 270) and (r["strict_in"] == "True") == (i <= 271), i)
        event = dict(step=i, day=start, end=r["end"], ready=r["ready"], strict=strict)
        for b in feed.BOOKS:
            a = keyed[start, b]
            check(
                a["end"] == r["end"] and int(a["ready"]) == (r["ready"] == "True"),
                (b, i),
            )
            check(
                (a["status"] == "STRICT") == strict
                and (a["prior"] == "STRICT") == (i <= 271),
                (b, i),
            )
            check(a["substituted"] in ("0", "1"), (b, i))
            event[b] = a["substituted"] == "1"
        months.append(event)
        start = r["end"]
    check(start == "2021-12-31" and months[269]["end"] == "2019-06-28", "dates")
    accounts = []
    risks = []
    for b in feed.BOOKS:
        for year in range(1997, 2022):
            closes = [
                m["end"] for m in months if m["end"].startswith(str(year)) and m[b]
            ]
            r = one(yearly, year=str(year), book=b)
            check(
                len(closes) == int(r["substitutions"])
                and (closes or ["UNKNOWN"])[0] == r["first_missing_end"],
                (year, b),
            )
        for scope in feed.SCOPES:
            r = one(hor, scope=scope, book=b)
            a = one(books, version="R131", book=b, status=scope)
            n = int(r["months"])
            check(
                n == (270 if scope == "STRICT" else 300)
                and months[n - 1]["end"] == r["end"] == a["end"],
                (b, scope),
            )
            check(
                sum(m[b] for m in months[:n])
                == int(a["substitutions"])
                == int(r["substitutions"]),
                (b, scope),
            )
            for x, y in (
                ("nav_usd", "nav"),
                ("fees_usd", "fees"),
                ("max_drawdown", "drawdown"),
                ("turnover", "turnover"),
            ):
                check(abs(D(r[x]) - D(a[y])) <= D("1e-8"), (b, scope, x))
            accounts.append(
                extract(
                    r,
                    "book scope months end nav_usd fees_usd turnover max_drawdown substitutions",
                )
            )
        q = one(risk, book=b)
        l = one(limits, book=b)
        stats = one(windows, book=b)
        pieces = [one(phases, book=b, phase=str(i)) for i in range(12)]
        check(
            int(q["windows"]) == 259
            and all(
                sum(int(p[k]) for p in pieces) == int(q[k])
                for k in ("above_25", "windows")
            ),
            b,
        )
        check(
            int(q["above_25"]) == int(stats["both"]) + int(stats["loss_only"])
            and q["es_status"] == "OK",
            b,
        )
        check(
            abs(D(l["year_turnover_pct"]) - D(accounts[-2]["turnover"]) * 1200 / 270)
            < D("1e-6"),
            b,
        )
        risks.append(
            dict(
                **extract(q, "book windows above_25 var_vs_25"),
                es_pct=q["es_percent"],
                annual_turnover_pct=l["year_turnover_pct"],
                drawdowns=int(stats["both"]) + int(stats["drawdown_only"]),
            )
        )
    return {
        "months.csv": months,
        "accounts.csv": accounts,
        "risk.csv": risks,
        "phases.csv": [extract(r, "phase book windows above_25") for r in phases],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    tables = build()
    for name, rows in tables.items():
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        dst = feed.HERE / "shared" / name
        if args.write:
            with dst.open("xb") as f:
                f.write(out.getvalue().encode())
        check(dst.read_bytes() == out.getvalue().encode(), name)
    print(
        "calendar",
        len(feed.months()),
        "months",
        len(feed.phases()),
        "phases by book",
        len(feed.risks()),
        "books",
    )
