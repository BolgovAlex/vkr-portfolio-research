"""Границы исторического исследования США по четырем опубликованным счетам."""

import argparse
from decimal import Decimal as D, localcontext
import csv
import io
from itertools import combinations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r190 import feed
from r190.results.astra.api import identify
from r190.results.sol_1.api import limits
from r190.results.sol_2.api import calendar
from r190.results.sol_3.api import crossover
from r190.results.sol_4.api import exposure


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def pick(r, keys):
    return {k: r[k] for k in keys.split()}


def join_windows(cal, events, months):
    out = []
    for i, w in enumerate(cal["windows"]):
        keys = set()
        row = dict(w)
        require(
            i == w["window"]
            and w["start"] == months[i]["day"]
            and w["end"] == months[i + 11]["end"],
            i,
        )
        for book, e in events.items():
            r = e["windows"][i]
            require(i == r["window"] and r["prior"] != w["strict_start"], (book, i))
            touched = r["direct_steps"]
            require((not r["prior"] and not touched) == w["strict"], (book, i))
            require(
                all(i < k <= i + 12 and months[k - 1][book] for k in touched), (book, i)
            )
            keys.update(touched)
            row[book] = "DIRECT" if touched else "INHERITED" if r["prior"] else "STRICT"
        row["union"] = "DIRECT" if keys else "STRICT" if w["strict"] else "INHERITED"
        row["direct_dates"] = " ".join(months[k - 1]["end"] for k in sorted(keys))
        out.append(row)
    require(sum(v["strict"] for v in out) == cal["strict_windows"], "horizon")
    return out


def summary(cal, events, risks, periods):
    out = []
    for b, r in risks.items():
        a = identify(r, len(periods))
        e = events[b]
        require(
            a["known"] == e["strict"] == cal["strict_windows"]
            and a["unknown"] == e["direct"] + e["inherited_only"],
            b,
        )
        require(
            a["above_25"] == r["above_25"] and a["max_allowed"] == len(periods) // 20, b
        )
        phases = [p for p in cal["phases"] if p["book"] == b]
        require(len(phases) == 12, b)
        for p in phases:
            seq = [w for w in periods if w["phase"] == p["phase"]]
            require(
                p["known"] == sum(w["strict"] for w in seq) and len(seq) == p["total"],
                b,
            )
            require(
                p["max_allowed"] == len(seq) // 20 and p["var_status"] == "UNKNOWN",
                (b, p["phase"]),
            )
        for key in ("known", "unknown", "total", "above_25"):
            require(sum(p[key] for p in phases) == a[key], (b, key))
        out.append(
            dict(
                book=b,
                substitutions=len(e["dates"]),
                **pick(e, "direct inherited_only hits"),
                **pick(
                    a,
                    "known unknown total above_25 published_es_pct max_allowed lower_pct upper_pct new_to_breach safe_to_pass var_status es_status es_no_new_excess",
                ),
                strict_var_vs_25=r["var_vs_25"],
                adaptive_var="UNKNOWN",
            )
        )
    return out


def compare(accounts, risks):
    rows = []
    for b, a in accounts.items():
        if b == "M":
            continue
        result = limits(a, accounts["M"])
        for r in result["rows"]:
            if r["scope"] == "STRICT":
                require(
                    abs(D(r["turnover_pct"]) - risks[b]["annual_turnover_pct"])
                    < D("0.000001"),
                    b,
                )
            rows.append(
                dict(
                    book=b,
                    **r,
                    **pick(
                        result,
                        "remaining_turnover_gap actual_turnover_gap minimum_m_drawdown_pct",
                    ),
                )
            )
    gaps = []
    for b, c in combinations(feed.BOOKS, 2):
        u, v = accounts[b], accounts[c]
        r = crossover(u, v)
        for scope in feed.SCOPES:
            diff = u[scope]["nav_usd"] - v[scope]["nav_usd"]
            require(
                abs(diff - D(r[scope.lower() + "_gap_usd"])) < D("0.00000001"), (b, c)
            )
        require((D(r["observed_ratio"]) > D(r["tie_ratio"])) == (diff > 0), (b, c))
        gaps.append(
            pick(
                r,
                "pair strict_gap_usd continuation_gap_usd flat_gap_usd left_factor right_factor tie_ratio observed_ratio relative_buffer_pct tie_monthly_log_bp observed_monthly_log_bp fee_gap_usd reversed",
            )
        )
    return rows, gaps


def assemble():
    with localcontext() as ctx:
        ctx.prec = 60
        months = feed.months()
        risks = feed.risks()
        cal = calendar(months, feed.phases())
        events = {b: exposure(months, b) for b in feed.BOOKS}
        periods = join_windows(cal, events, months)
        stats = summary(cal, events, risks, periods)
        controls, gaps = compare(feed.accounts(), risks)
        return dict(
            summary=stats,
            windows=periods,
            phases=cal["phases"],
            limits=controls,
            crossover=gaps,
        )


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
    files["coverage.svg"] = chart(feed.months(), tables["windows"])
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
        print("MATCH R190", len(files), "files, 289 windows, 4 accounts")
