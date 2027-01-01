"""Срок отставания и общие календарные годы на опубликованных счетах R133"""

import argparse
import csv
from decimal import Decimal as D, localcontext
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r194 import feed
from r194.feed import require, growth
from r194.results.astra.api import frontier
from r194.results.sol_1.api import regret
from r194.results.sol_2.api import recovery
from r194.results.sol_3.api import carry
from r194.results.sol_4.api import timing


def pick(row, fields):
    return {k: row[k] for k in fields.split()}


def fmt(value):
    return f"{value:.12f}"


def number(x):
    return D(x.numerator) / D(x.denominator)


def log_bp(x):
    return fmt(number(x).ln() * 10000)


def residuals(pair, left, right, sign, L):
    """Исключаем только вклад одного общего года без пересчета остальных"""
    windows = {
        (i, j): growth(left, i, j) / growth(right, i, j)
        for i, j in feed.windows()
        if j <= 22 and j - i >= L
    }
    require(len(windows) == (23 - L) * (24 - L) // 2, pair)
    require(all(sign * (r - 1) > 0 for r in windows.values()), "знак " + pair)
    result = []
    for y in range(22 - L, L):
        factor = growth(left, y, y + 1) / growth(right, y, y + 1)
        rest = {k: r / factor for k, r in windows.items()}
        i, j = min(rest, key=lambda k: sign * (rest[k] - 1))
        result.append(
            dict(
                pair=pair,
                years_from=L,
                sign=sign,
                year=left[y + 1].date[:4],
                contribution_bp=log_bp(factor),
                n=len(rest),
                kept=sum(sign * (r - 1) > 0 for r in rest.values()),
                tied=sum(r == 1 for r in rest.values()),
                reversed=sum(sign * (r - 1) < 0 for r in rest.values()),
                weakest_start=left[i].date,
                weakest_end=left[j].date,
                original_bp=log_bp(windows[i, j]),
                residual_bp=log_bp(rest[i, j]),
            )
        )
    return result


def pair_report(out, key, left, right):
    a = frontier(left, right)
    t = recovery(left, right)
    u = carry(left, right)
    w = timing(left, right)
    require(all(m["status"] == "PASS" for m in (a, t, u, w)), key)
    require(sum(r["n"] for r in a["years"].values()) == u["calendar"]["n"] == 253, key)
    require(a["suffix"]["n"] == w["ends"]["23"]["n"] == 23, key)
    for k, row in a["years"].items():
        out["lengths"].append(dict(pair=key, years=int(k), **row))
    limits = a["minimum"]
    L = limits["positive"] or limits["negative"]
    common = []
    if L is not None:
        sign = 1 if limits["positive"] else -1
        common = residuals(key, left, right, sign, L)
        out["overlap"].extend(common)
    for j in (22, 23):
        r = w["ends"][str(j)]
        require(
            abs(D(r["single"]) - number(growth(left, 0, j) - growth(right, 0, j)))
            < D("1e-12"),
            "даты",
        )
        out["timing"].append(
            dict(
                pair=key,
                end=left[j].date,
                **pick(r, "n single equal lowest highest moved reverse_possible"),
            )
        )
    out["summary"].append(
        dict(
            pair=key,
            **limits,
            n_from_sign=(23 - L) * (24 - L) // 2 if L else None,
            disjoint=22 // L if L else None,
            shared_years=len(common) if L else None,
            first_wins=t["summary"]["first_win_seen"],
            sustained=t["summary"]["win_sustained"],
            deepest=fmt(number(t["deepest"]["depth"])) if t["deepest"] else 0,
            changed_basis=u["changed"],
            undefined=u["ready"]["undefined"],
            fee_flips=u["fees"]["strict_flips"],
            **pick(u["full"], "gap_usd fee_gap_usd before_direct_usd calendar_bp"),
            june_positive=a["suffix"]["positive"],
            june_negative=a["suffix"]["negative"],
        )
    )


def assemble():
    with localcontext() as ctx:
        ctx.prec = 64
        books = feed.books()
        s = regret(books)
        require(s["status"] == "PASS", "отставание")
        out = {k: [] for k in ("summary", "lengths", "overlap", "timing", "regret")}
        for key in feed.PAIRS:
            x, y = key.split("-")
            pair_report(out, key, books[x], books[y])
        for grid, values in (
            ("fixed", s["years"]),
            ("from", s["tail"]),
            ("june", {"": s["june"]}),
        ):
            for years, r in values.items():
                for b, data in r["by_book"].items():
                    i, j = data["i"], data["j"]
                    path = books[b]
                    gs = {name: growth(series, i, j) for name, series in books.items()}
                    lead = max(gs.values())
                    require(
                        abs(number(1 - gs[b] / lead) - D(data["worst"])) < D("1e-12"),
                        (grid, b, i, j),
                    )
                    out["regret"].append(
                        dict(
                            grid=grid,
                            years=years,
                            book=b,
                            n=r["n"],
                            selected=b in r["winners"],
                            **pick(data, "solo tied_first worst"),
                            start=path[i].date,
                            end=path[j].date,
                            leader="+".join(k for k in gs if gs[k] == lead),
                            capital_usd=fmt(100000 * number(gs[b])),
                            gap_usd=fmt(100000 * number(lead - gs[b])),
                        )
                    )
        return out


def csv_bytes(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def build():
    from figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["comparison.svg"] = chart(tables)
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print(
            "MATCH R194",
            len(files),
            "files, 253 annual windows and 23 June windows per pair",
        )
