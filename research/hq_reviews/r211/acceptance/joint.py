"""Денежное объяснение капиталов на длинной истории США"""

import argparse, csv, io, json, sys
from pathlib import Path
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r211 import feed
from r211.feed import require
from r211.results.astra.api import study as average
from r211.results.sol_1.api import study as orders
from r211.results.sol_2.api import study as paths
from r211.results.sol_3.api import study as expenses
from r211.results.sol_4.api import study as bounds
from r211.acceptance import app, report


def consistent(c, results):
    a, s, t, u, w = results
    delta = D(c["left"]["nav_usd"]) - D(c["right"]["nav_usd"])
    for part in results:
        require(
            part["status"] in ("OK", "PASS")
            and abs(D(part["delta_usd"]) - delta) < feed.CENT,
            c["id"],
        )
    checks = []
    for method, variants in {"average": a["modes"], **s["methods"]}.items():
        for mode in feed.MODES:
            values = {k: D(variants[mode][k]) for k in feed.KEYS}
            require(abs(sum(values.values()) - delta) < feed.CENT, "капитал")
            values["q_fee"] = values["q"] + values["fee"]
            if method != "global":
                for k, v in values.items():
                    r = w["bounds"][k]
                    require(D(r["low"]) <= v <= D(r["high"]), "порядок " + k)
            checks.append(
                dict(
                    id=c["id"],
                    method=method,
                    mode=mode,
                    **{k: f"{v:.9f}" for k, v in values.items()},
                )
            )
    paid = D(c["left"]["fees_usd"]) - D(c["right"]["fees_usd"])
    require(
        abs(paid - D(u["paid_delta_usd"])) < feed.CENT
        and abs(D(u["turnover_effect_usd"]) + D(u["scale_effect_usd"]) - paid)
        < feed.CENT,
        "платежи",
    )
    rows = []
    require(
        t["path"][0]["date"] == "1996-12-31" and D(t["path"][0]["delta"]) == 0, "старт"
    )
    for y, attrib, p, prev in zip(
        c["years"], a["years"], t["path"][1:], t["path"][:-1], strict=True
    ):
        require(
            attrib["year"] == y["year"]
            and p["date"] == y["end"]
            and prev["date"] == y["start"],
            "даты",
        )
        require(
            all(D(p[k]) == D(y[k]["close"]) for k in ("left", "right")),
            "капитал на конец",
        )
        rows.append(
            dict(
                id=c["id"],
                **p,
                months=y["months"],
                change=str(D(p["delta"]) - D(prev["delta"])),
                **{k: f"{D(attrib[k]):.9f}" for k in (*feed.KEYS, "total")},
            )
        )
    for k in feed.KEYS:
        require(
            abs(sum(D(v[k]) for v in rows) - D(a["modes"]["mean"][k])) < feed.CENT, k
        )
    require(
        abs(sum(D(v["change"]) for v in rows) - delta) < feed.CENT, "изменение разницы"
    )
    for key in ("left", "right"):
        r = t["drawdowns"][key]
        require(
            D(r["monthly"]) == D(c[key]["max_drawdown"])
            and D(r["sampled"]) <= D(r["monthly"]) + D("1e-10"),
            "просадка",
        )
    main = checks[0]

    def outward(key, side):
        mode = ROUND_FLOOR if side == "low" else ROUND_CEILING
        return str(D(w["bounds"][key][side]).quantize(feed.CENT, rounding=mode))

    summary = dict(
        id=c["id"],
        months=c["months"],
        ready=c["ready"],
        end=c["end"],
        left=c["left"]["nav_usd"],
        right=c["right"]["nav_usd"],
        delta=str(delta),
        **{k: main[k] for k in (*feed.KEYS, "q_fee")},
        q_fee_min=outward("q_fee", "low"),
        q_fee_max=outward("q_fee", "high"),
        r_min=outward("r", "low"),
        r_max=outward("r", "high"),
        paid=str(paid),
        turnover_effect=f"{D(u['turnover_effect_usd']):.6f}",
        scale_effect=f"{D(u['scale_effect_usd']):.6f}",
        left_dd=t["drawdowns"]["left"]["monthly"],
        right_dd=t["drawdowns"]["right"]["monthly"],
        left_sampled=t["drawdowns"]["left"]["sampled"],
        right_sampled=t["drawdowns"]["right"]["sampled"],
    )
    return summary, rows, checks


def build():
    results = [part() for part in (average, orders, paths, expenses, bounds)]
    cases = feed.cases()
    require(all(set(z["cases"]) == {c["id"] for c in cases} for z in results), "пары")
    db = {}
    year_rows = []
    all_orders = []
    for c in cases:
        k = c["id"]
        h, years, checks = consistent(c, [z["cases"][k] for z in results])
        db[k] = dict(summary=h, years=years)
        year_rows.extend(years)
        all_orders.extend(checks)
    require(len(all_orders) == 72 and len(year_rows) == 144, "охват")
    panels = [z["panel"] for z in results]
    data = dict(cases=db, panels=panels)
    return dict(
        [
            ("summary.csv", csv_bytes([z["summary"] for z in db.values()])),
            ("years.csv", csv_bytes(year_rows)),
            ("methods.csv", csv_bytes(all_orders)),
            (
                "data.json",
                (
                    json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
                ).encode(),
            ),
            ("history.html", report.render(data, "STRICT/B-H").encode()),
            ("selection.svg", report.plot(db["STRICT/B-H"]).encode()),
            ("example.txt", app.message(db["STRICT/B-H"], 2013).encode()),
        ]
    )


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
            "MATCH R211",
            len(files),
            "files, 144 annual segments, 72 decompositions",
        )
