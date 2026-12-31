"""Сигналы и история входов для выпуска R133"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import csv
import json
import platform
from hashlib import sha256
from itertools import pairwise

import numpy as np

from r133 import feed
from r133.results.astra import coverage, evidence, report
from r133.results.astra.api import require

HERE = Path(__file__).resolve().parent
HEADERS = ("day", "book", "ready", "eligible", "positive", "prior")


def verify(repo):
    require(HERE == repo / "research/hq_reviews/r133/results/astra", "ROOT")
    require((platform.python_version(), np.__version__) == ("3.13.2", "2.3.5"), "VERSION")
    require(len(feed.DAYS) == 300 and tuple(feed.CALENDAR[:-1]) == tuple(feed.DAYS)
            and feed.END == "2021-12-31" and tuple(feed.BOOKS) == tuple("HBME"), "CALENDAR")
    for line in (HERE.parents[1] / "astra.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        require(sha256((repo / name).read_bytes()).hexdigest() == digest, "HASH")


def save_table(folder, name, rows, header=None):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header or list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows, observed):
    facts = coverage.stats(rows)
    annual = list(coverage.years(rows))
    horizon = list(coverage.calendar_counts(rows, observed))
    runs = list(coverage.runs(rows))
    parts = list(coverage.runs(rows, by_reason=True))
    longest = max(runs, key=lambda x:x["months"])
    require(len(annual) == 25 and all(r["months"] == 12 for r in annual), "YEARS")
    require(facts["months"] == facts["ready"] + facts["j16_only"] + facts["b_only"] + facts["both"]
            and facts["cash"] == sum(b["months"] for b in runs) == sum(b["months"] for b in parts),
            "DENOMINATORS")
    require(sum(h["pair_ends"] for h in horizon) == 359, "WINDOWS")
    require((facts["ready"], facts["feature_rows"]) == (235, 3739)
            and 36*facts["ready"] <= facts["common_used"] <= 60*facts["ready"],
            "READY_HISTORY")
    require((facts["j16_pass"], facts["b_pass"]) == (237, 264), "SEPARATE_CONDITIONS")
    recovery = next(r for r in rows if r["day"] > longest["last"] and r["ready"])
    return dict(counts=facts, longest=longest, cash_runs=runs, parts=parts,
                phases=coverage.phases(rows, longest), recovery=recovery,
                years=annual, horizon=horizon, distinct_common=len(observed),
                full_years=sum(r["full_ready"] for r in annual),
                no_active_years=[r["year"] for r in annual if not r["ready"]],
                partial_years=[r["year"] for r in annual if 0 < r["ready"] < 12],
                first=rows[0], last=rows[-1])


def main(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    summary: dict = dict(status="STOP", stops=[], training_calls=0, solve_calls=0, outcomes_read=0,
                   publication="UNKNOWN", execution="UNKNOWN", strict_after_missing="STOP")
    day, step = "UNKNOWN", "PREFLIGHT"
    rows, signals, observed = [], [], set()
    try:
        verify(repo)
        step = "RECORDS"
        records = iter(feed.records(root))
        for day, end in pairwise(feed.CALENDAR):
            packet = next(records, None)
            if packet is None:
                raise ValueError("RECORD_MISSING")
            job, orders, nodes = packet
            require((day, end) == (job["day"], job["end"]), "SIGNAL_DATE")
            records_for_day, counts = coverage.inspect_day(job, orders, nodes, feed.BOOKS)
            signals.extend(records_for_day)
            rows.append(counts)
            if job["ready"]:
                observed.update(job["dates"])
        require(next(records, None) is None, "EXTRA_RECORD")
        day, step = "ALL", "SUMMARY"
        summary.update(summarize(rows, observed))
        step = "PUBLISHED"
        summary["prior_evidence"] = evidence.reconcile(
            HERE.parents[2], signals, summary["counts"], summary["longest"])
        summary["status"] = "COMPLETE"
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, IndexError) as error:
        code = str(error)
        if not (code.isascii() and code.isupper() and code.replace("_", "").isalnum() and len(code) < 40):
            code = type(error).__name__
        summary["stops"].append(dict(day=day, step=step, code=code))
    summary["checked_signals"] = len(rows)
    summary["checked_descriptions"] = len(signals)
    save_table(out, "signals", signals, HEADERS)
    if rows:
        save_table(out, "admission", rows)
    if summary["status"] == "COMPLETE":
        for name in ("years", "horizon", "cash_runs", "parts", "phases"):
            save_table(out, name, summary[name])
        for name in ("capital", "loss_bp"):
            save_table(out, name, summary["prior_evidence"][name])
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                  sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")
    (out / "section.md").write_text(report.section(summary).strip()+"\n", encoding="utf-8")
    print(summary["status"], len(signals), summary["stops"])
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py repo out R133_DATA")
    summary = main(*(Path(v).resolve() for v in sys.argv[1:]))
    if summary["status"] == "STOP":
        raise SystemExit(1)
