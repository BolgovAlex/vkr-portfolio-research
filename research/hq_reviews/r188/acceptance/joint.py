"""Главная таблица трех архивных опытов США без пересчета стратегий."""

import argparse
import csv
from decimal import Decimal as D, localcontext
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r188 import feed
from r188.results.astra.api import split
from r188.results.sol_1.api import compare
from r188.results.sol_2.api import profile
from r188.results.sol_3.api import bridge
from r188.results.sol_4.api import history


def require(test, label):
    if not test:
        raise ValueError(f"STOP {label}")


def near(x, y):
    return abs(D(x) - D(y)) <= D("0.00000001")


def subset(r, names):
    return {f: r[f] for f in names.split()}


def headline(panel, r):
    monthly = panel == "R133"
    return dict(
        panel=panel,
        scope=r.get("scope", "M03_R2" if panel == "M03" else "MODEL+PLAN_CLOSE_3"),
        **subset(r, "book start end"),
        fee_bp=10 if panel == "M03" else 3,
        count=r["checkpoints"] if monthly else r["observations"],
        months=r.get("months"),
        measure="monthly" if monthly else "daily",
        start_nav_usd=100000,
        **subset(
            r, "end_nav_usd return_pct gross_usd fees_usd drawdown_pct peak trough"
        ),
        recovery=r.get("recovery"),
        underwater_steps=r.get("underwater_steps"),
        checkpoint_drawdown_pct=r.get("checkpoint_drawdown_pct"),
        exit_share_pct=r.get("exit_share_pct"),
    )


def breakdown(left, right, phase):
    s = split(left, right)
    b = bridge(left, right)
    label = s["pair"]
    require((label, s["start"], s["end"]) == (b["pair"], b["start"], b["end"]), label)
    delta = (
        left[-1]["nav_usd"]
        - right[-1]["nav_usd"]
        - left[0]["nav_usd"]
        + right[0]["nav_usd"]
    )
    require(near(s["change_usd"], delta) and near(b["nav_change_usd"], delta), label)
    require(
        near(s["earned_usd"], b["earned_usd"])
        and near(s["fee_effect_usd"], b["fee_effect_usd"]),
        label,
    )
    for name in ("effects", "alternate"):
        total = sum(D(x) for x in s[name].values())
        require(
            near(s["price_usd"], total)
            and near(total + D(s["earned_usd"]) + D(s["fee_effect_usd"]), delta),
            label,
        )
    return dict(
        phase=phase,
        **subset(s, "pair start end transitions"),
        **s["effects"],
        **subset(s, "price_usd earned_usd fee_effect_usd change_usd dominant"),
        **{"alt_" + k: v for k, v in s["alternate"].items()},
        alternate_dominant=s["alternate_dominant"],
        **subset(
            b,
            "paid_usd rights_change_usd available_change_usd pending_change_usd equity_change_usd opposite_days",
        ),
    )


def effects(paths):
    rows = []
    for a, b in feed.PAIRS:
        left, right = paths[a], paths[b]
        i = next(i for i, r in enumerate(left) if r["phase"] == "PLAN_CLOSE_3")
        require(
            left[i]["date"] == "2020-06-12" and left[i - 1]["date"] == "2020-06-11",
            "boundary",
        )
        complete = breakdown(left, right, "ALL")
        before = breakdown(left[:i], right[:i], "MODEL")
        after = breakdown(left[i - 1 :], right[i - 1 :], "PLAN_CLOSE_3")
        for key in (
            "capital_usd",
            "weight_usd",
            "basket_usd",
            "change_usd",
            "opposite_days",
        ):
            require(near(complete[key], D(before[key]) + D(after[key])), key)
        rows.extend((complete, before, after))
    return rows


def compare_controls(paths):
    rows = []
    for c in feed.controls():
        a, b = c["pair"].split("-")
        s = compare(paths[a], paths[b], c)
        require(near(c["monthly_log_bp"], s["monthly_log_bp"]), "S01")
        require(
            near(
                s["total_log_bp"],
                D(s["initial_log_bp"]) + c["intervals"] * D(s["monthly_log_bp"]),
            ),
            "start",
        )
        rows.append(
            subset(
                s,
                "pair total_log_bp initial_log_bp monthly_log_bp positive zero negative verdict limits_met adaptive_var",
            )
            | subset(
                c,
                "intervals lower_bp upper_bp delta_bp drawdown_diff_pp turnover_diff_pp",
            )
        )
    return rows


def curves(panel, paths):
    dates = [r["date"] for r in next(iter(paths.values()))]
    payload = dict(dates=dates, series={})
    for key, rows in paths.items():
        require(
            [r["date"] for r in rows] == dates and rows[0]["nav_usd"] == 100000, panel
        )
        peak = D(0)
        series = []
        for r in rows:
            v = r["nav_usd"]
            peak = max(v, peak)
            series.append((float(round(v, 6)), float(round(100 * (1 - v / peak), 8))))
        payload["series"][key] = series
    return payload


def csv_bytes(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def assemble():
    with localcontext() as ctx:
        ctx.prec = 60
        data = {p: feed.paths(p) for p in feed.BOOKS}
        summary = []
        for c in feed.horizons():
            rows = data["R133"][c["book"]]
            summary.append(headline("R133", history(rows, c)))
        for panel in ("M03", "R67"):
            summary.extend(headline(panel, profile(r)) for r in data[panel].values())
        charts = {panel: curves(panel, paths) for panel, paths in data.items()}
        for r in summary:
            series = charts[r["panel"]]["series"][r["book"]][: r["count"]]
            dd = r["checkpoint_drawdown_pct"] or r["drawdown_pct"]
            require(near(str(max(v[1] for v in series)), dd), r["book"])
            require(
                abs(D(str(series[-1][0])) - D(r["end_nav_usd"])) <= D("0.000001"),
                r["book"],
            )
        return summary, effects(data["R67"]), compare_controls(data["M03"]), charts


def build():
    import report

    summary, parts, tests, charts = assemble()
    files = {
        "summary.csv": csv_bytes(summary),
        "attribution.csv": csv_bytes(parts),
        "controls.csv": csv_bytes(tests),
    }
    files.update(report.render(summary, parts, tests, charts))
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for file, content in files.items():
        if target:
            (target / file).write_bytes(content)
        else:
            require((HERE / "output" / file).read_bytes() == content, file)
    if not target:
        print("MATCH R188", len(files), "files, 3 separate panels")
