"""Границы ошибки прогноза и связь с результатом двух сохраненных счетов"""

from decimal import Decimal as D, localcontext
from pathlib import Path
import sys, argparse, csv, io, json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r214 import feed
from r214.feed import require
from r214.results.astra.api import study as frontier
from r214.results.sol_1.api import study as distances
from r214.results.sol_2.api import study as concordance
from r214.results.sol_3.api import study as coverage
from r214.results.sol_4.api import study as calibration
from r214.acceptance import app, report


def same(a, b):
    require(abs(D(a) - D(b)) < feed.TOL, "несогласованные показатели")


def combine(c, parts):
    a, s, t, u, w = parts
    require(all(v["status"] == "OK" for v in parts), "расчет роли")
    require(
        c["active"] == u["active_months"] == t["active"]
        and c["rank_unknown"] == t["rank_unknown"],
        "размер выборки",
    )
    row = {
        k: c[k]
        for k in (
            "id",
            "period",
            "weight",
            "months",
            "end",
            "active",
            "coverage",
            "rank_unknown",
            "account",
        )
    }
    row["groups"] = {}
    for group, g in a["groups"].items():
        v = feed.losses(c, group)
        base = min(v["H"], v["B"])
        same(base - v["MID"], g["mid_gain_bp"])
        same(base - max(feed.chord(v, x) for x in feed.CONTROL), g["control_margin_bp"])
        row["groups"][group] = dict(g, loss_bp={k: str(x) for k, x in v.items()})
    row["sensitivity"] = {}
    v = feed.losses(c)
    for m in ("H", "B"):
        gap = v[m] - v["MID"]
        x = s["comparators"][m]
        y = u["comparisons"][m]
        z = w["mid_vs"][m]["contribution_bp"]
        for result in (x["gap_bp"], y["gap_bp"], z["total"]):
            same(gap, result)
        row["sensitivity"][m] = dict(
            gap_bp=str(gap),
            radius=x["radius"],
            symmetric=x["symmetric"]["radius"],
            critical_k_bp=y["critical_k_bp"],
            critical_k_status=y["critical_k_status"],
        )
    row["calibration_pp"] = {}
    for m in feed.MODELS:
        e = (
            sum(
                abs(D(c["nodes"][str(q)][m + "_hit"]) * 100 - q) for q in feed.QUANTILES
            )
            / 9
        )
        same(e, w["models"][m]["mean_abs_hit_error_pp"])
        row["calibration_pp"][m] = str(e)
    row["triple"] = {
        k: dict(low=z["low"], high=z["high"]) for k, z in t["bounds"].items()
    }
    row["shares"] = t["shares"]
    for key in ("LOSS_GROWTH", "RANK_GROWTH"):
        r = c["counts"][key]
        wins = r["H"]["H"] + r["B"]["B"]
        require(
            wins == row["shares"][key]["numerator"]
            and wins + r["H"]["B"] + r["B"]["H"] == row["shares"][key]["denominator"],
            "знаменатели без ничьих",
        )
    return row


def flat(r, group):
    v = r["groups"][group]
    z = {k: r[k] for k in ("period", "weight", "months", "active")}
    z.update(group=group, **{m + "_bp": x for m, x in v["loss_bp"].items()})
    z.update(
        mid_gain_bp=v["mid_gain_bp"],
        control_margin_bp=v["control_margin_bp"],
        decision=v["decision"],
        empty=v["interval"]["empty"],
        open_low=v["interval"]["low"],
        open_high=v["interval"]["high"],
    )
    return z


def build():
    studies = [f() for f in (frontier, distances, concordance, coverage, calibration)]
    cases = {}
    with localcontext() as ctx:
        ctx.prec = 55
        for c in feed.cases():
            cases[c["id"]] = combine(c, [v["cases"][c["id"]] for v in studies])
    data = dict(
        cases=cases,
        areas=studies[0]["summary"]["intersections"],
        panels=[x["panel"] for x in studies],
    )
    require(len(cases) == 9, "покрытие")
    for p in app.PERIODS:
        for g in app.GROUPS:
            margin = min(
                D(app.evaluate(data, p, g, x)["minimum_gain_bound_bp"])
                for x in ("40", "60")
            )
            z = data["areas"][p][g]
            same(margin, z["control_margin_bp"])
            require((margin > feed.TOL) == (z["decision"] == "PASS"), "решение")
    summary = [flat(r, g) for r in cases.values() for g in app.GROUPS]
    example = app.evaluate(data, "STRICT", "NINE", "40")
    return {
        "summary.csv": csv_bytes(summary),
        "data.json": (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(),
        "example.txt": (app.describe(example) + "\n").encode(),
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
            "MATCH R214",
            len(files),
            "files, 27 forecast comparisons",
        )
