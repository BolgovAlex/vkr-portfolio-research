"""Сверка прогноза по разрешенному потоку R134"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import csv
import json
import os
import platform
from hashlib import sha256
from math import isclose

import numpy as np
import scipy
import threadpoolctl

from r134 import feed
from r134.results.astra import aggregate as agg
from r134.results.astra import report
from r134.results.astra.diagnosis import BP, LEVELS, WEIGHTS, collect, require

HERE = Path(__file__).resolve().parent
TASK = HERE.parents[1]
VERSIONS = ("3.13.2", "2.3.5", "1.17.0", "3.6.0")


def preflight(repo):
    require(repo / "research/hq_reviews/r134" == TASK, "ROOT")
    versions = platform.python_version(), np.__version__, scipy.__version__, threadpoolctl.__version__
    require(versions == VERSIONS, "VERSIONS")
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS"):
        require(os.environ.get(var) == "1", "THREADS")
    require(all(t["num_threads"] == 1 for t in threadpoolctl.threadpool_info()), "POOLS")
    for line in (TASK / "astra.sha256").read_text(encoding="utf-8").splitlines():
        digest, key = line.split()
        require(sha256((repo / key).read_bytes()).hexdigest() == digest, "HASH")
    require(tuple(LEVELS) == (.01,.05,.1,.25,.5,.75,.9,.95,.99), "LEVELS")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write(out, name, rows):
    with (out / (name+".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def reference(rows):
    sample = [r for r in rows if r["n"] and r["scores"]["EQUAL"]["status"]=="OK"]
    scores = [r["scores"]["EQUAL"] for r in sample]
    old = read(TASK.parent / "r131/results/astra/output/accuracy.csv")
    checks = []
    for mode in ("MONTH", "ROW"):
        w = None if mode=="MONTH" else [r["observed"] for r in sample]
        loss = BP * np.average([v["loss"] for v in scores], axis=0, weights=w)
        hit = np.average([v["hits"] for v in scores], axis=0, weights=w)
        for q in ("5","50","95","MEAN"):
            ref, = [v for v in old if v["weight"]==mode and v["q"]==q]
            h, b = (float(loss[i,list(agg.ANCHOR if q=="MEAN" else agg.GROUPS[q])].mean())
                    for i in range(2))
            compare = dict(h_bp=h, b_bp=b, delta_bp=b-h)
            if q != "MEAN":
                j = agg.GROUPS[q][0]
                z, t = float(hit[0,j]), float(hit[1,j])
                compare.update(h_hit=z, b_hit=t, hit_delta_bp=(t-z)*BP,
                               h_gap_bp=(z-LEVELS[j])*BP, b_gap_bp=(t-LEVELS[j])*BP)
            error = max(abs(float(value)-float(ref[key])) for key,value in compare.items())
            require(error <= 1e-8, "REFERENCE_R131")
            checks.append(dict(mode=mode, q=q, months=len(sample), fields=len(compare),
                               H_bp=h, B_bp=b, B_minus_H_bp=b-h, max_error=error))
    return checks


def baseline(capital):
    original = read(TASK / "baseline.csv")
    errors = []
    for item in capital:
        if item["period"] == "LATE":
            continue
        row, = [v for v in original if v["end"]==item["end"] and v["case"]=="FEE_3_S0"
                and v["left"]=="B" and v["right"]=="H"]
        require(item["months"]==int(row["months"]), "BASELINE_MONTHS")
        errors.extend([abs(item["H_usd"]-float(row["right_usd"])),
                       abs(item["B_usd"]-float(row["left_usd"]))])
    require(max(errors) <= .005001, "BASELINE_NAV")
    return max(errors)


def common_dates(rows):
    active = [r for r in rows if r["n"] and r["end"]<=feed.STRICT_END]
    paired = [r for r in active if all(r["scores"][w]["status"]=="OK" for w in WEIGHTS)]
    delta = {}
    for w in WEIGHTS:
        value, = (v for v in agg.quality("STRICT", paired, w) if v["level"]=="NINE")
        delta[w] = value["B_minus_H_bp"]
    return dict(months=len(paired), excluded=len(active)-len(paired), B_minus_H_bp=delta)


def main(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    summary: dict = dict(status="STOP", stops=[], training=0, optimization=0,
                         individual_missing="UNKNOWN", execution="UNKNOWN",
                         strict_after_first_missing="STOP", versions=VERSIONS)
    phase = "PREFLIGHT"
    try:
        preflight(repo)
        phase = "STREAM"
        for row in collect(feed.events(root, with_close=True)):
            require(row["day"] == feed.DAYS[len(rows)] and row["day"] < row["end"] <= feed.END,
                    "CALENDAR")
            rows.append(row)
        require(len(rows) == len(feed.DAYS) and rows[-1]["end"] == feed.END, "COVERAGE")
        phase = "SUMMARY"
        tables = agg.aggregate(rows)
        phase = "REFERENCES"
        tables["reference"] = reference(rows)
        nav_error = baseline(tables["capital"])
        for name, entries in tables.items():
            write(out, name, entries)
        summary.update(status="COMPLETE", mass=tables["mass"], capital=tables["capital"],
                       ranks=tables["ranks"], common_strict=common_dates(rows),
                       nodes=tables["nodes"], key_levels=[v for v in tables["quality"]
                                     if v["level"] in ("THREE","NINE","OTHER_SIX")],
                       max_accuracy_error=max(t["max_error"] for t in tables["reference"]),
                       max_rounded_nav_error_usd=nav_error)
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError) as exc:
        code = str(exc)
        if not (code.isupper() and code.isascii() and code.replace("_","").isalnum() and len(code)<40):
            code = type(exc).__name__
        summary["stops"].append(dict(phase=phase, reason=code,
                      day=feed.DAYS[len(rows)] if phase=="STREAM" and len(rows)<len(feed.DAYS) else None))
        tables = {}
    summary["scope"] = agg.scopes(rows)
    (out/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True,
                                                allow_nan=False, indent=2)+"\n", encoding="utf-8")
    (out/"section.md").write_text(report.section(summary, tables).strip()+"\n", encoding="utf-8")
    print(summary["status"],summary["scope"],summary["stops"])
    return summary


if __name__=="__main__":
    if len(sys.argv)!=4:
        raise SystemExit("run.py repo out R134_DATA")
    result = main(*(Path(v).resolve() for v in sys.argv[1:]))
    if result["status"]!="COMPLETE":
        raise SystemExit(1)
