"""R206. Сводка ответов и границ распределения денег"""

import argparse, csv, io, sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r206 import feed
from r206.feed import require
from r206.acceptance import app
from r206.acceptance.figure import chart
from r206.results.astra.api import optimum
from r206.results.sol_1.api import frontier, inverse
from r206.results.sol_4.api import obstacles


def reconcile(c, z):
    a = optimum(c)
    points = frontier(c)
    w = obstacles(c)
    require(a["weight"] == points["weight"] == w["weight"] == z["weight"], "номинал")
    require(
        a["compatible"]
        == points["at_25"]["compatible"]
        == z["with_known_prices"]["compatible"],
        "совместимость",
    )
    used = reserve = covered = 0
    chosen = []
    for r in feed.lines(c):
        k = r["security"]
        price = a["bounds"][k]
        used += feed.risk(r, price)
        reserve += feed.reserve(r, price)
        if feed.compatible(r, price):
            chosen.append(k)
            covered += feed.item(r)["v"]
    require(chosen == sorted(a["selected"]) and covered == a["compatible"], "набор")
    require(
        used == a["used"] <= c["budget"] and reserve <= c["reserve"] + c["slack"],
        "предел",
    )
    require(
        w["split"]["whole"] <= covered <= F(w["fractional"]) <= z["weight"],
        "ослабление",
    )
    return dict(
        id=c["id"],
        book=c["book"],
        execution=c["execution"],
        phase=z["phase"],
        budget=c["budget"],
        start=c["start"],
        common=z["common_compatible"],
        equal=z["compatible"],
        maximum=covered,
        **z["counts"],
        used=used,
        split=w["split"]["whole"],
        fractional=w["fractional"],
        impossible=w["impossible"],
        **{
            k: z[k]
            for k in (
                "fills",
                "rejected",
                "weight",
                "gained",
                "gained_weight",
                "lost",
                "lost_weight",
                "worst",
                "common_worst",
                "slack",
                "common_slack",
            )
        },
    )


def aggregate(rows, model, phase):
    group = [
        r
        for r in rows
        if r["book"] == model and (phase == "ALL" or r["phase"] == phase)
    ]
    den = sum(r["weight"] for r in group)
    d = dict(book=model, phase=phase, packets=len(group), weight=den)
    for k in (
        "common",
        "equal",
        "maximum",
        "split",
        "fractional",
        "impossible",
        "fills",
        "common_count",
        "equal_count",
        "maximum_count",
        "rejected",
        "gained",
        "lost",
        "gained_weight",
        "lost_weight",
    ):
        d[k] = sum(F(r[k]) for r in group)
        if k in ("common", "equal", "maximum", "split", "fractional"):
            d[k + "_share"] = d[k] / den if den else None
    d["meets_95"] = d["maximum_share"] >= F(19, 20) if den else None
    return d


def build():
    ps = feed.plans()
    plans = {k: app.decision(p) for k, p in ps.items()}
    rs = feed.replies()
    require(len(ps) == 36 and ps.keys() == rs.keys(), "набор")
    reports = {k: app.close(p, rs[k], plans[k]) for k, p in ps.items()}
    cases = [feed.combine(p, rs[k]) for k, p in ps.items()]
    rows = [reconcile(c, reports[c["id"]]) for c in cases]
    summary = [
        aggregate(rows, m, phase)
        for phase in ("ALL", "MODEL", "PLAN_CLOSE_3")
        for m in feed.BOOKS
    ]
    thresholds = []
    for m, totals in zip(feed.BOOKS, summary):
        inv = inverse([c for c in cases if c["book"] == m])
        require(inv["at_25"]["compatible"] == totals["maximum"], "обратная задача")
        require(
            20 * inv["compatible_before"]
            < 19 * totals["weight"]
            <= 20 * inv["compatible"],
            "минимум",
        )
        thresholds.append(
            dict(
                book=m,
                **{
                    k: inv[k]
                    for k in (
                        "min_bp",
                        "min_integer_bp",
                        "weight",
                        "compatible_before",
                        "compatible",
                        "share_before",
                        "share",
                    )
                },
            )
        )
    lost = max(
        (o["weight"], k, key)
        for k, z in reports.items()
        for key, o in z["orders"].items()
        if o["common_compatible"] and not o["compatible"]
    )
    _, k, key = lost
    example = "\n\n".join([app.text(plans[k]), app.text(reports[k], key)]) + "\n"
    return {
        "summary.csv": csv_bytes(summary),
        "packets.csv": csv_bytes(rows),
        "thresholds.csv": csv_bytes(thresholds),
        "example.txt": example.encode(),
        "allocation.svg": chart(summary[:3]).encode(),
    }


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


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
        print("MATCH R206", len(files), "files, 36 packets, 431 orders")
