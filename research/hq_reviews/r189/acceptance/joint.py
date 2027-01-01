"""Годовая потеря и риск на пути по сохраненным оценкам M03 R2."""

import argparse
import csv
from decimal import Decimal as D, localcontext
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r189 import feed
from r189.results.astra.api import tail
from r189.results.sol_1.api import pair
from r189.results.sol_2.api import path
from r189.results.sol_3.api import account
from r189.results.sol_4.api import overlap


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def near(x, y):
    return abs(D(x) - D(y)) <= D("1e-8")


def fields(r, keys):
    return {k: r[k] for k in keys.split()}


def interval(rows, w, expected):
    seg = feed.section(rows, w)
    r = path(seg)
    cash = account(seg)
    key = (seg[0]["book"], w["window"], w["start"], w["end"])
    for row in (r, cash):
        require((row["book"], row["window"], row["start"], row["end"]) == key, key)
    loss, s, d = map(D, (r["loss_pct"], r["from_start_pct"], r["drawdown_pct"]))
    change = D(cash["nav_change_usd"])
    require(change == seg[-1]["nav_usd"] - seg[0]["nav_usd"], key)
    require(near(loss, expected) and near(loss, -100 * change / seg[0]["nav_usd"]), key)
    require(d >= s >= max(0, loss) and s >= 0 and 0 <= d < 100, key)
    require(r["gain_with_drop"] == (change > 0 and d >= 10), key)
    top = [
        x["date"]
        for x in seg
        if x["date"] <= r["trough"] and x["nav_usd"] == D(r["peak_nav_usd"])
    ]
    require(top and top[0] == r["peak"] and r["trough"] <= w["end"], key)
    require(r["recovery"] is None or r["trough"] <= r["recovery"] <= w["end"], key)
    return dict(
        **fields(
            r,
            "book window start end start_nav_usd end_nav_usd loss_pct from_start_pct drawdown_pct gain gain_with_drop minimum min_nav_usd peak",
        ),
        peak_last=top[-1],
        peak_dates=len(top),
        **fields(r, "peak_nav_usd trough trough_nav_usd recovery recovery_status"),
        **fields(
            cash,
            "nav_change_usd cash_change_usd pending_change_usd rights_change_usd equity_change_usd gross_usd fee_usd opposite",
        ),
    )


def risk(rows, windows):
    t = tail(rows, windows)
    counts = overlap(rows, windows)
    book = rows[0]["book"]
    require(
        book == t["book"] == counts["book"] and t["adaptive_var"] == "UNKNOWN", book
    )
    events = [interval(rows, w, t["losses_pct"][w["window"]]) for w in windows]
    edges = [events[0], events[-1]]
    for sample, prefix in ((events, ""), (edges, "boundary_")):
        worst = max(D(r["loss_pct"]) for r in sample)
        require(
            near(worst, t[prefix + "var95_pct"])
            and near(worst, t[prefix + "es95_pct"]),
            book,
        )
        require(
            sum(D(r["loss_pct"]) > 25 for r in sample) == t[prefix + "over25_count"],
            book,
        )
    gross, fee = [sum(D(r[k]) for r in edges) for k in ("gross_usd", "fee_usd")]
    require(
        fee == sum(r["fee_usd"] for r in rows[windows[0]["lo"] + 1 :]) == gross / 1000,
        book,
    )
    require(
        sum(counts["counts"]) == 13 * 12 and counts["joint_steps"][0][12] == 0, book
    )
    require(
        near(
            counts["boundary_growth_pct"],
            100 * (rows[-1]["nav_usd"] / rows[windows[0]["lo"]]["nav_usd"] - 1),
        ),
        book,
    )
    summary = dict(
        book=book,
        windows=len(events),
        gains=sum(r["gain"] for r in events),
        gain_with_drop=sum(r["gain_with_drop"] for r in events),
        boundary_gains=sum(r["gain"] for r in edges),
        boundary_gain_with_drop=sum(r["gain_with_drop"] for r in edges),
        cash_opposite=sum(r["opposite"] for r in events),
        max_drawdown_pct=max(D(r["drawdown_pct"]) for r in events),
        **fields(
            t,
            "worst_window var95_pct es95_pct positive_count over25_count boundary_worst_window boundary_var95_pct boundary_es95_pct boundary_positive_count boundary_over25_count adaptive_var",
        ),
        omitting_worst_var95_pct=t["without_one"]["var95_pct"],
        omitting_worst_es95_pct=t["without_one"]["es95_pct"],
        **fields(counts, "worst_step worst_count"),
        **{
            k: f"{D(counts[k]):.12f}"
            for k in (
                "boundary_growth_pct",
                "rolling_mean_log_pct",
                "boundary_mean_log_pct",
                "repeat_effect_log_pp",
            )
        },
        gross_24_usd=gross,
        fee_24_usd=fee,
    )
    return events, summary


def assemble():
    with localcontext() as ctx:
        ctx.prec = 60
        data = feed.paths()
        windows = feed.windows()
        by = {}
        summaries = []
        pairs = []
        for book, rows in data.items():
            by[book], summary = risk(rows, windows)
            summaries.append(summary)
        for book in feed.BOOKS[1:]:
            p = pair(data["H"], data[book], windows)
            gap = p["largest_drawdown_gap"]
            for i, (r, lhs, rhs) in enumerate(
                zip(p["windows"], by["H"], by[book], strict=True)
            ):
                require(
                    p["pair"] == "H-" + book
                    and r["window"] == i
                    and r["start"] == lhs["start"]
                    and r["end"] == rhs["end"],
                    book,
                )
                for k, v in (
                    ("loss_pct", "loss_diff_pp"),
                    ("drawdown_pct", "drawdown_diff_pp"),
                ):
                    require(near(D(lhs[k]) - D(rhs[k]), r[v]), (book, i, k))
                pairs.append(
                    dict(
                        pair=p["pair"],
                        **r,
                        **{
                            side + "_mean_equity_pct": gap[side]["mean_equity_pct"]
                            if i == gap["window"]
                            else None
                            for side in ("left", "right")
                        },
                    )
                )
        return summaries, [r for records in by.values() for r in records], pairs


def csv_bytes(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def build():
    from figure import chart

    summary, events, pairs = assemble()
    seg = feed.section(feed.paths()["M1"], feed.windows()[10])
    return {
        "summary.csv": csv_bytes(summary),
        "windows.csv": csv_bytes(events),
        "pairs.csv": csv_bytes(pairs),
        "risk.svg": chart(events, seg),
    }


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
        print("MATCH R189", len(files), "files, 52 windows and 39 pairs")
