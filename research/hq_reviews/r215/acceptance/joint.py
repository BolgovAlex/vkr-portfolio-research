"""Сопоставление четырех счетов на двух вложенных отрезках США"""

from decimal import Decimal as D
from pathlib import Path
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r215 import feed
from r215.feed import require
from r215.results.astra.api import study as evidence
from r215.results.sol_1.api import study as decision
from r215.results.sol_2.api import study as paths
from r215.results.sol_3.api import study as money
from r215.results.sol_4.api import study as execution
from r215.acceptance import app, report


def same(x, y, tol="0.000001"):
    require(abs(D(x) - D(y)) < D(tol), "несовместимые показатели")


def combine(c, parts):
    a, s, t, u, w = parts
    require(
        all(v["status"] == "OK" and set(v["pairs"]) == set(feed.PAIRS) for v in parts),
        "пары",
    )
    dates = None
    meta = {k: c[k] for k in ("start", "end", "months", "open_usd", "ready", "cash")}
    n, active, end = feed.PERIODS[c["id"]]
    require(
        (n, active, n - active, end, feed.START, D(100000))
        == (c["months"], c["ready"], c["cash"], c["end"], c["start"], D(c["open_usd"]))
        and all(s[k] == v for k, v in meta.items())
        and (t["end"], t["months"]) == (end, n),
        "горизонт",
    )
    books = {}
    for k in feed.BOOKS:
        b = s["books"][k]
        y = t["books"][k]
        points = y["points"]
        d = [p["date"] for p in points]
        if dates is None:
            dates = d
        require(
            d == dates == sorted(set(d))
            and d[0] == c["start"]
            and d[-1] == end
            and len(d) == 1 + (n + 11) // 12,
            "даты капитала",
        )
        same(points[0]["nav_usd"], c["open_usd"])
        for x in (
            points[-1]["nav_usd"],
            c["books"][k]["nav_usd"],
            u["books"][k]["nav_usd"],
            w["books"][k]["levels"]["0"]["nav_usd"],
        ):
            same(b["nav_usd"], x, "0.01")
        same(b["fees_usd"], points[-1]["fee_total_usd"], "0.01")
        same(b["dd_pct"], y["monthly_dd_pct"])
        require(D(y["sparse"]["dd_pct"]) <= D(b["dd_pct"]) + D("1e-8"), "просадка")
        books[k] = dict(
            b,
            marks_dd_pct=y["sparse"]["dd_pct"],
            points=[
                {name: p[name] for name in ("date", "nav_usd", "dd_pct")}
                for p in points
            ],
        )
    pairs = {}
    for pair in feed.PAIRS:
        r, x, y, m, e = [v["pairs"][pair] for v in parts]
        base = feed.compare(c, pair)
        for k, v in base.items():
            same(x[k], v)
        same(r["mean_bp"], x["mean_bp"])
        same(y["monthly_dd_pp"], x["dd_pp"])
        require(y["monthly_dd_status"] == x["dd_status"], "частота")
        same(e["levels"]["0"]["common_usd"], x["delta_usd"], "0.01")
        require(m["route"] == feed.ROUTES[pair], "маршрут")
        components = {k: m[k] for k in ("selection_usd", "equity_usd", "fee_usd")}
        same(sum(map(D, components.values())), x["delta_usd"], "0.01")
        stats = r["blocks"]["6"]
        direct = pair in feed.DIRECT
        require(
            (stats["direct_status"] == "OK")
            == direct
            == (x["direct_interval"]["status"] == "AVAILABLE"),
            "источник интервала",
        )
        if direct:
            for k in ("low", "high"):
                same(stats[k], x["direct_interval"]["interval_bp"][k])
        else:
            require(
                stats["direct_status"] == "UNKNOWN"
                and stats["guaranteed_count"] == 9000,
                "непрямой интервал",
            )
        tests = {
            "growth": base["year_pct"] >= D("0.5"),
            "turn": base["turn_pp"] <= 25,
            "dd": base["dd_pp"] <= 5,
        }
        require(
            {k for k, ok in tests.items() if not ok} == set(x["failed_criteria"]),
            "решение",
        )
        pairs[pair] = dict(
            x,
            statistics=stats,
            route=m["route"],
            components=components,
            paid_delta_usd=m["paid_delta_usd"],
            sparse_dd_pp=y["sparse_dd_pp"],
            sparse_dd_status=y["sparse_dd_status"],
            slip={
                k: {i: v.get(i) for i in ("status", "witness", "difference_usd")}
                for k in ("common", "independent")
                for v in [e["thresholds"][k]["sign"]]
            },
        )
    return dict(meta, books=books, pairs=pairs)


def build():
    studies = [f() for f in (evidence, decision, paths, money, execution)]
    cases = {
        c["id"]: combine(c, [v["cases"][c["id"]] for v in studies])
        for c in feed.cases()
    }
    require(set(cases) == set(feed.PERIODS), "покрытие")
    data = dict(cases=cases, panels=[x["panel"] for x in studies])
    summary = []
    books = []
    points = []
    for window, z in cases.items():
        meta = dict(
            window=window, start=z["start"], end=z["end"], months=z["months"], fee_bp=3
        )
        for k, b in z["books"].items():
            books.append(
                dict(meta, book=k, **{i: v for i, v in b.items() if i != "points"})
            )
            points.extend(dict(window=window, book=k, **p) for p in b["points"])
        for pair, p in z["pairs"].items():
            st = p["statistics"]
            summary.append(
                dict(
                    meta,
                    pair=pair,
                    **{
                        k: p[k]
                        for k in (
                            "delta_usd",
                            "year_pct",
                            "mean_bp",
                            "turn_pp",
                            "dd_pp",
                            "sparse_dd_pp",
                            "growth_status",
                            "turn_status",
                            "dd_status",
                            "fee10_growth_status",
                        )
                    },
                    **p["components"],
                    via_h=pair not in feed.DIRECT,
                    direct_block6=st["direct_status"],
                    block6_low_bp=st["low"],
                    block6_high_bp=st["high"],
                    min_inside_of_10000=st["guaranteed_count"],
                )
            )
    return {
        "summary.csv": csv_bytes(summary),
        "accounts.csv": csv_bytes(books),
        "marks.csv": csv_bytes(points),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (
            app.describe(app.select(data, "STRICT", "B-M")) + "\n"
        ).encode(),
        "figure.svg": report.chart(data).encode(),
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
        print(
            "MATCH R215",
            len(files),
            "files, 12 US comparisons",
        )
