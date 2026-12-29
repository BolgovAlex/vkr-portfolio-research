"""R89 Astra. Публикация результатов из двух закрепленных таблиц"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chapter import section
from orders import bound_dates
from pairs89 import KEY, load
from summary89 import daily_scores, summaries

BASE = "ba8a4c46742b74d2368c71a3e1b87d855b869bc3"
MANIFEST = "76791460328a01d5517739eb1b6b2fd15c88bf1439cbbd45068fd2a6e0f95565"


def printed(x):
    return format(x, ".12f") if isinstance(x, Q) else x


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({f: str(x) if f in ("y_i", "y_j") and x is not None else printed(x)
                             for f, x in row.items()})


def report(scores, limits, metrics, intervals, omissions):
    dates = [r for r in omissions if r["year"] == "ALL" and r["drop"] == "DATE"]
    return dict(
        base_sha=BASE, manifest_sha256=MANIFEST, role="astra", market="US",
        scope="DEVELOPMENT_ONLY", status="CONDITIONAL", unit="Brier", delta="B_MINUS_H",
        benchmark="0.250000000000", primary="DATE",
        forecast_pairs=len(scores), status_counts=Counter(r["status"] for r in scores),
        unavailable=Counter(r["reason"] for r in scores if r["reason"]),
        horizons=len(limits), incomplete_dates=sum(r["unknown"] > 0 for r in limits),
        unknown_returns=sum(r["missing_issues"] for r in limits),
        order_cells_evaluated=sum(r["cells"] for r in limits),
        verified_vectors=2*len(limits), scores=metrics, bounds=intervals,
        omitted_years=[r for r in omissions if r["drop"] == "YEAR"],
        omitted_replacement=[r for r in omissions if r["replacement"]],
        omitted_one_date=dict(minimum_delta=min(r["delta"] for r in dates),
                              maximum_delta=max(r["delta"] for r in dates),
                              smallest_lower=min(r["lower"] for r in dates)),
        limits=dict(missing_outcomes="UNKNOWN", portfolio_return="UNKNOWN",
                    causal_interpretation="UNKNOWN", trading="STOP", out_of_sample="UNKNOWN"))


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Output must be an absolute path")
    groups = load(root / "research/hq_reviews/r89/shared")
    scores = [r for rows in groups.values() for r in rows]
    unavailable = [{f: r[f] for f in (*KEY, "status", "reason", "entry", "exit", "y_i", "y_j")}
                   for r in scores if r["status"] != "CONDITIONAL"]
    days = daily_scores(groups)
    limits, witnesses, incompatible = bound_dates(groups)
    metrics, intervals, omissions = summaries(days, limits)
    overview = report(scores, limits, metrics, intervals, omissions)
    chapter = section(overview, scores, days, limits, omissions, incompatible)
    out.mkdir()
    for name, rows in (
        ("scores", scores), ("unavailable", unavailable), ("dates", days), ("metrics", metrics),
        ("bounds", limits), ("intervals", intervals), ("witnesses", witnesses),
        ("conflicts", incompatible), ("omissions", omissions),
    ):
        table(out / (name + ".csv"), rows)
    (out / "summary.json").write_text(json.dumps(overview, sort_keys=True, indent=2,
                                                  default=printed) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter, encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
