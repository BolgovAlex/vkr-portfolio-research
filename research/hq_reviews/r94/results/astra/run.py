"""R94 Astra. Воспроизводимый статический анализ из windows.csv"""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import chapter
import figure
import growth as g
import simplex as sx


def save_table(path, rows):
    if rows:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def study(rows):
    panel, ranks, growth = g.measure(rows)
    bridges = g.bridges(panel)
    tables = dict(panel=panel, ranks=ranks, bridges=bridges)
    issues = [r for r in panel if r["status"] != "OK"]
    counts = Counter(r["status"] for r in panel)
    annual = [r for r in rows if r["window"] == "YEAR"]
    report: dict = dict(base=g.BASE, input_sha256=g.PIN, input="shared/windows.csv",
                  scope="US_LEGACY_CONDITIONAL_2019_2021", log_precision=g.PREC,
                  status="STOP" if counts["STOP"] else "UNKNOWN" if issues else "OK",
                  counts={k: counts[k] for k in ("OK", "STOP", "UNKNOWN")}, issues=issues,
                  windows=len(ranks), annual_orders=[r for r in ranks if r["window"] == "YEAR"],
                  future_performance="UNKNOWN", actual_execution="UNKNOWN")
    if len(annual) == 9:
        report["submissions"] = [
            dict(year=y, model=m, **{k: int(r[k]) for k in ("submitted", "recorded", "missing")})
            for y in g.YEARS for m in g.MODELS for r in annual if r["year"] == y and r["model"] == m
        ]
    report["parts"] = {p: dict(
        opposite=sum(r["opposite_count"] for r in bridges if r["pair"] == p),
        third_wins=sum(r["third_wins_count"] for r in bridges if r["pair"] == p),
        third_known=sum(r["third_known"] for r in bridges if r["pair"] == p),
        complete_parts=11*sum(r["pair"] == p for r in bridges))
        for p in g.PAIRS}
    svg = None
    if all((y, "YEAR") in growth for y in g.YEARS):
        books, coefs, ranges = sx.annual_data(growth)
        weights = sx.checkpoints(books)
        polygons, segments, vertices, ties = sx.triangle(coefs)
        axes, intervals = sx.axes(books)
        tables.update(ranges=ranges, weights=weights, regions=vertices, ties=ties,
                      axes=axes, intervals=intervals)
        report.update(ranges=ranges, weights=weights, ties=ties,
                      leader_changes=[r for r in axes if r["event"] == "LEADER_CHANGE"])
        svg = figure.svg(polygons, segments, weights, axes)
    return report, tables, svg


def main(root, out):
    if root.resolve() != HERE.parents[4]:
        raise ValueError("repository root")
    report, tables, svg = study(g.read_rows(root))
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        save_table(out / (name+".csv"), rows)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                 sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
    if svg is not None:
        (out / "simplex.svg").write_text(svg, encoding="utf-8")
    (out / "section.md").write_text(chapter.section(report, tables), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
