"""Келли и Марковиц. Сходство портфелей и граница эквивалентности по месяцам."""

import argparse
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r193 import feed
from r193.results.astra.api import blocks
from r193.results.sol_1.api import allocation
from r193.results.sol_2.api import path
from r193.results.sol_3.api import attribution
from r193.results.sol_4.api import overlap

STEP = F(201, 200)


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def pick(row, keys):
    return {k: row[k] for k in keys.split()}


def fmt(x):
    return format(x, ".12f")


def inside(product, months):
    return 1 / STEP**months < product**12 < STEP**months


def mean_bp(product, months):
    return D(10000) * (D(product.numerator) / D(product.denominator)).ln() / months


def bounds(name, periods, factors, circular):
    n = len(periods)
    require(n == len(factors) and n > 0 and min(factors) > 0, "factors")
    products = [F(1)] * n
    result = []
    for length in range(1, n + 1):
        for i in range(n):
            products[i] *= factors[(i + length - 1) % n]
        span = products[: n if circular else n - length + 1]
        row = dict(
            control=name,
            calendar="circular" if circular else "ordinary",
            months=length,
            starts=len(span),
        )
        for side, value in (("low", min(span)), ("high", max(span))):
            i = span.index(value)
            row.update(
                {
                    side + "_bp": fmt(mean_bp(value, length)),
                    side + "_index": i,
                    side + "_start": periods[i][0],
                    side + "_end": periods[(i + length - 1) % n][1],
                    side + "_wrap": int(i + length > n),
                }
            )
        row["all_inside"] = int(inside(min(span), length) and inside(max(span), length))
        result.append(row)
    return result


def cutoff(rows):
    k = max((r["months"] for r in rows if not r["all_inside"]), default=0) + 1
    return k if k <= len(rows) else None


def durations(name, left, right, source):
    periods = feed.intervals(left)
    require(periods == feed.intervals(right) and len(periods) == 24, "calendar")
    a, b = left["nav"], right["nav"]
    x = [F(a[j]) * F(b[i]) / (F(a[i]) * F(b[j])) for i, j in periods]
    regions = [bounds(name, periods, x, k) for k in (False, True)]
    mass = []
    for key, stats in source["lengths"].items():
        length = int(key)
        row = regions[1][length - 1]
        require(bool(row["all_inside"]) == stats["all_inside"], "threshold")
        require(
            all(
                abs(D(row[k]) - D(stats[k])) < D("1e-10") for k in ("low_bp", "high_bp")
            ),
            "extrema",
        )
        require(
            sum(stats[k] for k in ("below", "inside", "above"))
            == stats["total"]
            == 24 ** (24 // length),
            "counts",
        )
        mass.append(
            dict(
                control=name,
                months=length,
                **pick(stats, "low_bp high_bp total below inside above all_inside"),
            )
        )
    return regions, mass


def link(name, left, right, goals, trajectory, flow, fills):
    transfers = {x["execution"]: x for x in flow["execution_rows"]}
    rows = []
    for i, (r, q, start, stop) in enumerate(
        zip(
            goals["rows"], fills["rows"], left["signals"], right["signals"], strict=True
        )
    ):
        day = r["execution"]
        require(
            all(
                x["execution"] == day and x["signal"] == r["signal"]
                for x in (q, start, stop)
            ),
            "signal",
        )
        ticket = transfers[day]
        n, m, common = (
            D(q[k]) for k in ("notional_left_usd", "notional_right_usd", "common_usd")
        )
        require(
            (n - m) * feed.FEE == D(ticket["fee_usd"]) and common <= min(n, m),
            "turnover",
        )
        if i:
            changes = trajectory["rows"][i - 1]
            require(
                changes["start"] == rows[-1]["execution"] and changes["end"] == day,
                "interval",
            )
            move = changes["net_bp"]
        else:
            move = trajectory["initial_bp"]
        rows.append(
            dict(
                control=name,
                **pick(r, "signal execution group same_gate target_tv weight_tv"),
                **pick(q, "same_orders same_fills common_usd"),
                unmatched_usd=fmt(n + m - 2 * common),
                **pick(ticket, "net_usd"),
                step_bp=move,
                initial=int(not i),
            )
        )
    require(sum(D(r["net_usd"]) for r in rows) == D(flow["net_usd"]), "flows")
    require(D(flow["gap_usd"]) == D(trajectory["end_gap_usd"]), "capital")
    return rows


def assemble():
    with localcontext() as ctx:
        ctx.prec = 60
        data = feed.books()
        out = dict(summary=[], signals=[], intervals=[], sets=[], money=[])
        for name in feed.CONTROLS:
            l, r = data["H"], data[name]
            b, a, p, t, o = [
                fn(l, r) for fn in (blocks, allocation, path, attribution, overlap)
            ]
            require(all(x["status"] == "PASS" for x in (b, a, p, t, o)), "role")
            require(
                abs(D(p["total_bp"]) - D(b["mean_bp"]) * 24) < D("1e-10"), "24 months"
            )
            rows = link(name, l, r, a, p, t, o)
            limits, mass = durations(name, l, r, b)
            positive = [row for row in rows if row["group"] == "both_positive"]

            def avg(key):
                return (
                    fmt(sum(D(x[key]) for x in positive) / len(positive))
                    if positive
                    else None
                )

            out["summary"].append(
                dict(
                    control=name,
                    **pick(
                        a,
                        "same_gate both_zero both_positive mean_target_tv mean_weight_tv",
                    ),
                    positive_target_tv=avg("target_tv"),
                    positive_weight_tv=avg("weight_tv"),
                    **pick(
                        o,
                        "same_orders same_fills notional_left_usd notional_right_usd common_usd overlap_ratio threshold_pass",
                    ),
                    **pick(t, "gap_usd"),
                    **pick(
                        p,
                        "initial_bp total_bp execution_bp other_bp daily_abs_bp daily_cancellation monthly_cancellation peak_abs_bp peak_date",
                    ),
                    **pick(b, "mean_bp delta_bp"),
                    ordinary_k=cutoff(limits[0]),
                    circular_k=cutoff(limits[1]),
                )
            )
            out["signals"].extend(rows)
            out["intervals"].extend(limits[0] + limits[1])
            out["sets"].extend(mass)
            out["money"].append(
                dict(
                    control=name,
                    **pick(
                        t,
                        "trade_usd fee_usd net_usd paid_usd rights_usd equity_usd gap_usd",
                    ),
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
        print("MATCH R193", len(files), "files, 144 ranges, 75 paired decisions")
