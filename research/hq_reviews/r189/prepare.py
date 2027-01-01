"""Записать календарь границ один раз, затем только сравнивать его."""

import argparse
import csv
from datetime import date
from decimal import Decimal as D
import io
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r189 import feed


def check(ok, key):
    if not ok:
        raise ValueError("STOP " + key)


def calendar(paths):
    check(set(paths) == set(feed.BOOKS), "books")
    base = None
    for book in feed.BOOKS:
        rows = paths[book]
        check(len(rows) == 503, book)
        key = [(r["date"], r["point"]) for r in rows]
        check(base is None or base == key, book + " calendar")
        base = key
        for j, r in enumerate(rows):
            check(
                r["book"] == book and r["phase"] == ("M03_R2" if j else "START"), book
            )
            check(
                r["nav_usd"] > 0
                and r["nav_usd"]
                == sum(r[k + "_usd"] for k in ("cash", "equity", "pending", "rights")),
                book + " " + r["date"],
            )
            if j:
                check(
                    r["date"] > rows[j - 1]["date"]
                    and r["gross_usd"] >= 0
                    and r["fee_usd"] == r["gross_usd"] * D("0.001"),
                    book + " fee " + r["date"],
                )
    bounds = [j for j, (_, p) in enumerate(base) if p is not None]
    check([base[j][1] for j in bounds] == list(range(25)), "boundaries")
    check(
        (base[0], base[1], base[-1])
        == (("2017-03-31", None), ("2017-04-03", 0), ("2019-04-01", 24)),
        "dates",
    )
    out = []
    for i in range(13):
        lo, hi = bounds[i], bounds[i + 12]
        start, end = base[lo][0], base[hi][0]
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        out.append(
            dict(window=i, lo=lo, hi=hi, start=start, end=end, days=days, steps=hi - lo)
        )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    rows = calendar(feed.paths())
    dst = feed.HERE / "shared/windows.csv"
    s = io.StringIO()
    w = csv.DictWriter(s, fieldnames=feed.FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    if args.write:
        with dst.open("xb") as f:
            f.write(s.getvalue().encode())
    check(
        dst.read_bytes() == s.getvalue().encode() and feed.windows() == rows, "windows"
    )
    days = [r["days"] for r in rows]
    print(
        "calendar",
        len(rows),
        "spans",
        min(days),
        max(days),
        "days",
        len(rows) * len(feed.BOOKS),
        "windows",
    )
