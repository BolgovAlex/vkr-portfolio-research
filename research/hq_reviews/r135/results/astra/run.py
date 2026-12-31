"""Сборка агрегатов R135 на общем потоке"""

import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import sys

import numpy as np
import scipy
import threadpoolctl

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135 import feed
from r135.results.astra import aggregate, api, metrics, release, report

TASK = Path(__file__).resolve().parents[2]
VERSIONS = ("3.13.2", "2.3.5", "1.17.0", "3.6.0")


def preflight(repo):
    if repo / "research/hq_reviews/r135" != TASK:
        raise ValueError("ROOT")
    versions = platform.python_version(), np.__version__, scipy.__version__, threadpoolctl.__version__
    if versions != VERSIONS:
        raise ValueError("VERSIONS")
    if any(os.getenv(v) != "1" for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS",
                                         "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")):
        raise ValueError("THREADS")
    if any(t["num_threads"] != 1 for t in threadpoolctl.threadpool_info()):
        raise ValueError("POOLS")
    for line in (TASK/"astra.sha256").read_text(encoding="utf-8").splitlines():
        digest, key = line.split()
        if sha256((repo / key).read_bytes()).hexdigest() != digest:
            raise ValueError("HASH")


def stream(root, rows, counts):
    pending = {}

    def predict(s):
        if not s["rank_ok"]:
            return {}
        counts["fits_per_depth"] += 1
        if counts["fits_per_depth"] > 235:
            raise ValueError("BUDGET")
        scores, usage = api.forecast(s)
        pending[s["day"]] = usage
        return scores

    for r in feed.walk(root, predict):
        if (r["day"] != feed.DAYS[len(rows)] or not r["day"] < r["end"] <= "2021-12-31"
                or (rows and rows[-1]["end"] != r["day"])):
            raise ValueError("CALENDAR")
        rows.append(metrics.observe(r, pending.pop(r["day"], None)))
    if (pending or len(rows) != len(feed.DAYS) or rows[-1]["end"] != "2021-12-31"
            or sum(r["rank_ok"] for r in rows) != counts["fits_per_depth"]):
        raise ValueError("COVERAGE")


def publish(folder, summary, tables):
    (folder/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True,
                                      indent=2, allow_nan=False)+"\n", encoding="utf-8")
    for name, entries in tables.items():
        with (folder/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, list(entries[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(entries)
    (folder/"section.md").write_text(report.section(summary, tables).strip()+"\n", encoding="utf-8")


def main(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    rows, tables = [], {}
    counts = dict(fits_per_depth=0, portfolio_optimization=0, new_accounts=0)
    summary: dict = dict(status="STOP", versions=VERSIONS, budget=counts, stops=[],
                         real_execution="UNKNOWN", independent_evidence="UNKNOWN",
                         bootstrap=dict(draws=aggregate.DRAWS, seed=aggregate.SEED, lengths=[6,3,12]))
    phase = "PREFLIGHT"
    try:
        preflight(repo)
        phase = "WALK"
        stream(root, rows, counts)
        phase = "AGGREGATE"
        tables = release.public(aggregate.tables(rows))
        summary.update(status="COMPLETE", training=tables["training"],
                       paired=[v for v in tables["paired"] if v["left"]=="trees"],
                       decisions=[v for v in tables["decisions"] if v["left"]=="trees"],
                       unknowns="UNKNOWN при пустой поддержке, WITHHELD при защите малого среза")
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError, RuntimeError) as err:
        code = str(err)
        if not (code.isupper() and code.isascii() and code.replace("_","").isalnum() and len(code)<40):
            code = type(err).__name__
        summary["stops"].append(dict(phase=phase, reason=code, observed=len(rows)))
    summary["scope"] = metrics.scopes(rows)
    publish(out, summary, tables)
    print(summary["status"], summary["scope"], counts, summary["stops"])
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py repo out R135_DATA")
    result = main(*(Path(v).resolve() for v in sys.argv[1:]))
    if result["status"] != "COMPLETE":
        raise SystemExit(1)
