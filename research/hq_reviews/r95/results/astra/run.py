"""R95 Astra. Создание таблиц, рисунка и раздела главы из двух закрепленных CSV"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import chapter
import circular
import figure
import inputs
import study


PANEL = ("year,pair,status,reason,mean_bp,mc6_low_bp,mc6_high_bp,exact6_low_bp,exact6_high_bp,"
         "effect_case,delta_bp,year_left_q,year_right_q,year_ratio_q,year_diff_bp,year_sign,"
         "practical_side,mean_minus_delta_bp,mean_plus_delta_bp,abs_gap_bp,distance_bp").split(",")


def summary(tables):
    panel = tables["panel"]
    issues = [r for r in panel if r["status"] != "OK"]
    counts = Counter(r["status"] for r in panel)
    blocks = []
    for length in inputs.LENGTHS:
        rows = [r for r in tables["intervals"] if r["block"] == length]
        if not rows:
            continue
        biggest = max(abs(Q(r["mc_minus_exact_"+tail+"_bp"])) for r in rows for tail in ("low","high"))
        blocks.append(dict(length=length, pairs_years=len(rows), ordered_sets=rows[0]["ordered_sets"],
                           distinct=sorted({r["exact_distinct"] for r in rows}),
                           mc_cases=dict(Counter(r["mc_case"] for r in rows)),
                           exact_cases=dict(Counter(r["exact_case"] for r in rows)),
                           max_abs_endpoint_shift_bp=circular.fmt(biggest)))
    return dict(base=inputs.BASE, inputs=inputs.PINS, scope="US_LEGACY_DEVELOPMENT",
                status="STOP" if counts["STOP"] else "UNKNOWN" if issues else "OK",
                counts={k: counts[k] for k in ("OK","STOP","UNKNOWN")}, issues=issues,
                precision=circular.PREC, delta_bp=circular.fmt(circular.DELTA),
                year_positive_q=str(circular.TARGET), year_negative_q=str(1/circular.TARGET),
                main="MC6", calendar="within each year", draws=10_000, seed_of_supplied_indices=1729,
                effect_cases=dict(Counter(r["effect_case"] for r in panel if r["status"]=="OK")),
                averages=tables["averages"], blocks=blocks, s01="UNKNOWN",
                coverage_of_true_effect="UNKNOWN", actual_execution="UNKNOWN")


def save_table(path, rows, fields=None):
    if fields is None and not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, out):
    if root.resolve() != HERE.parents[4]:
        raise ValueError("repository root")
    raw = inputs.source(root, "r95/shared/months.csv")
    draws = inputs.indices(inputs.source(root, "r68/shared/starts_12.csv"))
    tables = study.analyze(raw, draws)
    report = summary(tables)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        save_table(out/(name+".csv"), rows, PANEL if name=="panel" else None)
    (out/"summary.json").write_text(json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False,
                                               allow_nan=False)+"\n", encoding="utf-8")
    if report["status"] == "OK":
        (out/"intervals.svg").write_text(figure.plot(tables["panel"]), encoding="utf-8")
    (out/"section.md").write_text(chapter.section(report, tables), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
