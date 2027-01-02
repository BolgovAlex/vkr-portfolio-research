"""Единая цена выпуска и достижимый порядок капиталов"""

from pathlib import Path
from fractions import Fraction as Q
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r216 import feed
from r216.feed import require
from r216.results.astra import api as rank
from r216.results.sol_1.api import study as frontier
from r216.results.sol_2.api import study as calendar
from r216.results.sol_3.api import study as balances
from r216.results.sol_4.api import study as concentration
from r216.acceptance import app, report


def order(c, key, src):
    require(src["status"] == "OK", "нет порядка")
    xx, yy = [feed.linear(c, p + "-" + q) for p, q in zip(key, key[1:])]
    z = dict(
        rho_bp=src["rho_bp"],
        pair_bound_bp=src["pair_bound_bp"],
        lines=[
            [str(a / feed.USD), str(b / feed.USD)] for _, a, b in rank._cuts(xx, yy)
        ],
    )
    r = Q(z["rho_bp"]) / 10000
    require(
        0 <= r <= 1 and app.margin(z, r) >= 0 and (not r or app.margin(z, r) == 0),
        "порог порядка",
    )
    for bp in feed.STRESS:
        require(app.margin(z, Q(bp, 10000)) == Q(src["worst_usd"][str(bp)]), "запас")
    if c["id"] == feed.FINAL:
        shifts = {i: Q(v) / 10000 for i, v in src["shifts_bp"].items()}
        require(
            set(shifts) == set(c["prices"]) and max(map(abs, shifts.values())) <= r,
            "сдвиги",
        )
        gaps = [v + sum(a[i] * shifts[i] for i in shifts) for v, a in (xx, yy)]
        require(min(gaps) == app.margin(z, r) * feed.USD, "вектор цен")
        t = Q(src["dual_weight"])
        bound = (
            xx[0] * t
            + yy[0] * (1 - t)
            + r * sum(abs(t * xx[1][i] + (1 - t) * yy[1][i]) for i in shifts)
        )
        require(0 <= t <= 1 and bound == min(gaps), "двойственная граница")
    return z


def combine(c, parts):
    a, s, t, u, w = parts
    require(
        all(v["status"] == "OK" for v in parts)
        and all(v["phase"] == c["phase"] for v in parts[1:])
        and t["end"] == c["id"],
        "фаза",
    )
    out = dict(
        id=c["id"],
        phase=c["phase"],
        orders={k: order(c, k, v) for k, v in a["orders"].items()},
        pairs={},
    )
    require(len(out["orders"]) == 6, "порядки")
    if c["id"] == feed.FINAL:
        out["comparison"] = {}
    for pair in feed.PAIRS:
        cal = t["pairs"][pair]
        x = out["pairs"][pair] = dict(excess_bp=cal["excess_bp"], targets={})
        for name, q in feed.targets(c, pair).items():
            f, m, b = [r["pairs"][pair]["targets"][name] for r in (s, u, w)]
            gap, coefs = feed.linear(c, pair, q)
            gap /= feed.USD
            norm = sum(map(abs, coefs.values()), Q()) / feed.USD
            require(
                all(Q(v["gap_usd"]) == gap and Q(v["q"]) == q for v in (f, m, b))
                and sum(
                    Q(m[k + "_usd"]) for k in ("cash", "rights", "pending", "equity")
                )
                == gap,
                "разность капитала",
            )
            require(
                norm
                == Q(b["absolute_loading_usd"])
                == Q(m["norm_usd"])
                == Q(f["norm_usd"]),
                "общая цена",
            )
            rho = str(abs(gap) * 10000 / norm) if norm and abs(gap) <= norm else None
            require(f["rho_bp"] == m["rho_bp"] == rho, "порог цен")
            v = x["targets"][name] = dict(
                gap_usd=str(gap),
                norm_usd=str(norm),
                rho_bp=rho,
                independent_bp=f["independent_bp"],
                single_bp=b["single_bp"],
                market_bp=b["market_bp"],
                min_gap_1pct_usd=m["stress_1pct"]["over_rights"]["min_shortfall_usd"],
            )
            if name == "ORDER":
                require(gap == Q(cal["delta_usd"]), "сумма по календарю")
                x.update(v)
                x["reverse"] = {}
                for cap, case in b["counts"].items():
                    lo, hi = (Q(case["gap_bounds_usd"][i]) for i in ("low", "high"))
                    r = Q(cap) / 10000
                    require(
                        (lo, hi) == (gap - r * norm, gap + r * norm)
                        and (lo < 0 < hi) == (case["reverse"] is not None),
                        "границы цены",
                    )
                    x["reverse"][cap] = case["reverse"]
            if name == "YEAR":
                excess = str(10000 * (q - 1))
                require(
                    excess
                    == t["history"]["comparison_2020"]["pairs"][pair]["r133"][
                        "excess_bp"
                    ],
                    "база календарного года",
                )
                out["comparison"][pair] = excess
    return out


def build():
    studies = [f() for f in (rank.study, frontier, calendar, balances, concentration)]
    cases = {
        c["id"]: combine(c, [v["cases"][c["id"]] for v in studies])
        for c in feed.cases()
    }
    require(len(cases) == 13, "даты")
    data = dict(cases=cases, panels=[x["panel"] for x in studies])
    summary = []
    orders = []
    for d, c in cases.items():
        for pair, p in c["pairs"].items():
            for target, values in p["targets"].items():
                summary.append(
                    dict(date=d, phase=c["phase"], pair=pair, target=target, **values)
                )
        for key, z in c["orders"].items():
            orders.append(
                dict(
                    date=d,
                    order=key,
                    rho_bp=z["rho_bp"],
                    pair_bound_bp=z["pair_bound_bp"],
                    **{
                        "margin_" + str(bp) + "bp_usd": str(app.margin(z, Q(bp, 10000)))
                        for bp in feed.STRESS
                    },
                )
            )
    return {
        "summary.csv": csv_bytes(summary),
        "orders.csv": csv_bytes(orders),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (
            app.describe(app.evaluate(cases[feed.FINAL], Q(5))) + "\n"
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
            "MATCH R216",
            len(files),
            "files, 45 pair comparisons, 78 orders",
        )
