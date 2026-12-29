"""R90 Astra. Только статическая атрибуция сохраненных счетов"""

import csv
import json
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from math import prod
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from attribution import FIELDS, PAIRS, TERMS, YEARS, check, decimal, load
from chapter import section
from evidence import enrich_counts, flip_bounds, replay_means
from geometry import sign
from study import compare, means_and_bounds, period_tables

BASE = "7a2a2e0c25919eb5c8f829b69de497cb01bde48e"
MANIFEST = "4a01644d5bb717060774bace2f089fa765f9b9867b6422bb977b2944d908f3b8"


def formatted(x):
    return format(x, ".18f") if isinstance(x, Decimal) else x


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({f: formatted(v) for f, v in row.items()})


def telescoping(records, means):
    results = []
    for y in (*YEARS, "ALL"):
        for p in PAIRS:
            batch = [r for r in records if r["pair"] == p and y in (r["year"], "ALL")]
            ratio = prod((1+r["r1"])/(1+r["r2"]) for r in batch)
            mean = next(m for m in means if m["coverage"] == "ALL" and m["year"] == y and m["pair"] == p)
            value = decimal(ratio).ln()/len(batch)
            restored = prod(r["before_ratio"] for r in batch)
            check(abs(mean["log_observed_diff"]-value) < Decimal("1e-65"), "log average")
            check(sign(ratio-1) == sign(value), "log sign")
            results.append(dict(year=y, pair=p, n=len(batch), product_ratio=ratio,
                                observed_diff=mean["observed_diff"], log_observed_diff=value,
                                opposite=int(sign(ratio-1)*sign(mean["observed_diff"]) < 0),
                                fee_restored_product=restored,
                                fee_restored_log=decimal(restored).ln()/len(batch),
                                log_fee_flip=int((ratio-1)*(restored-1) < 0)))
    return results


def overview(points, means, intervals, cases, coeff, flips):
    comparisons = compare(points)
    for name, entry in comparisons.items():
        options = [x["opposite"] for x in flips if x["year"] == "ALL" and x["comparison"] == name]
        entry.update(minimum=min(options), maximum=max(options))

    def bp(x):
        if x is None:
            return None
        return format(10000*x, ".9f")

    return dict(
        base_sha=BASE, manifest_sha256=MANIFEST, role="astra", market="US",
        status="CONDITIONAL", horizon="11_FULL_PERIODS_PER_START", years=YEARS,
        comparisons=len(points), unknown_security_periods=len({r["variable"] for r in coeff}),
        known={f: sum(r[f] is not None for r in points) for f in TERMS},
        projected_cancellations=sum(r["gross_known_despite_holes"] for r in points),
        nonzero_known_residuals=sum(r["residual"] not in (None, 0) for r in points),
        comparisons_by_sign=comparisons, log_scale="10000 times natural log difference",
        pooled=[dict(pair=m["pair"], coverage=m["coverage"], n=m["n"], lost=m["lost"],
                     **{field+"_bp": bp(m[field]) for name in FIELDS for field in (name, "log_"+name)})
                for m in means if m["year"] == "ALL"],
        mean_joint_projected_signs={y: [r["signs"] for r in cases if r["year"] == y
                                        and r["family"] == "projected_diff"] for y in (*YEARS, "ALL")},
        projected_signs={y: {r["pair"]: r["projected_diff_signs"] for r in intervals if r["year"] == y}
                         for y in (*YEARS, "ALL")},
        limits=dict(missing_outcomes="UNKNOWN", causal_effect_of_forecast="UNKNOWN",
                    full_year="UNKNOWN", out_of_sample="UNKNOWN", new_trading="STOP"))


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Output must be an absolute path")
    with localcontext() as ctx:
        ctx.prec = 80
        dataset = load(root / "research/hq_reviews/r90/shared")
        records, points, bounds, logs, coeff, joint = period_tables(dataset)
        means, intervals, counts, cases = means_and_bounds(records, points)
        for row in points:
            row["gross_known_despite_holes"] = int(row["unknown_issues"] > 0 and row["projected_diff"] is not None)
        for row, point in zip(logs, points, strict=True):
            row.update({name+"_status": point[name+"_status"] for name in TERMS})
        enrich_counts(counts, records, joint)
        replay_means(records, cases)
        ratios = telescoping(records, means)
        flips = list(flip_bounds(records))
        report = overview(points, means, intervals, cases, coeff, flips)
        text = section(dataset, points, means, intervals, counts, cases, logs, ratios, report)
        out.mkdir()
        for name, rows in (
            ("attribution", points), ("bounds", bounds), ("unknown", coeff),
            ("logarithms", logs), ("means", means), ("mean_bounds", intervals),
            ("joint", joint), ("mean_joint", cases), ("sign_counts", counts), ("products", ratios),
            ("flip_bounds", flips),
        ):
            table(out / (name + ".csv"), rows)
        (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, sort_keys=True,
                                                     indent=2) + "\n", encoding="utf-8")
        (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
