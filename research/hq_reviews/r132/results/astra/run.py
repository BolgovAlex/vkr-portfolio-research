"""R132 Astra, один контроль и одна конфигурация хвостов"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import csv
import json
import os
import platform
from hashlib import sha256

import numpy
import scipy
import threadpoolctl

from r132 import feed
from r132.results.astra import chain, metrics, chapter

HERE = Path(__file__).resolve().parent
VERSION = ("3.13.2", "2.3.5", "1.17.0", "3.6.0")


def preflight(repo):
    chain.require(HERE == repo / "research/hq_reviews/r132/results/astra", "ROOT")
    versions = platform.python_version(), numpy.__version__, scipy.__version__, threadpoolctl.__version__
    chain.require(versions == VERSION, "VERSIONS")
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        chain.require(os.environ.get(var) == "1", "THREAD_VARIABLE")
    chain.require(all(t["num_threads"] == 1 for t in threadpoolctl.threadpool_info()), "THREAD_COUNT")
    manifest = HERE.parents[1] / "astra.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        chain.require(sha256((repo / name).read_bytes()).hexdigest() == digest, "HASH")
    chain.require(tuple(feed.CALENDAR[:-1]) == tuple(feed.DAYS) and len(feed.DAYS) == 300
                  and feed.END == chain.ENDPOINTS[-1], "CALENDAR")


def write_csv(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def serialize(out, summary, text):
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                  sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(text.strip() + "\n", encoding="utf-8")


def diagnostics(out, runs):
    calendar, gaps = [], []
    for version, run in runs.items():
        calendar.extend(dict(version=version, **row) for row in run.diagnostics)
        # Диагностика решателя без привязки зазоров к отдельным датам
        for book, values in run.gaps.items():
            gaps.extend(dict(version=version, book=book, rank=i, gap=v)
                        for i, v in enumerate(sorted(values), 1))
    if calendar:
        write_csv(out, "calendar", calendar)
    if gaps:
        write_csv(out, "gaps", gaps)


def experiment(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    summary: dict = dict(status="STOP", versions=VERSION, training=0, execution="UNKNOWN",
                   wide_market_years=0, publication_time="UNKNOWN",
                   original_missing_returns="UNKNOWN", strict_after_gap="STOP")
    runs = {}
    controls = {}
    step = "PREFLIGHT"
    try:
        preflight(repo)
        step = "CONTROL"
        base = chain.traverse(feed.records(root), feed.outcomes(root), feed.CALENDAR,
                              alternative=False)
        runs["R131"] = base
        summary["control_stops"] = base.stops()
        summary["control_calls"] = sum(base.budget.by_book.values())
        controls = metrics.endpoints(base)
        step = "CONTROL_CHECK"
        check = metrics.check_control(base, repo / "research/hq_reviews/r131/acceptance/output")
        counts = tuple(map(sum, zip(*base.coverage)))
        chain.require(counts == (235, 3739, 5), "COVERAGE")
        summary.update(control_check=check, signals=len(base.coverage), eligible=counts[0],
                       selected=counts[1], missing=counts[2])
        step = "LIMIT"
        budget = chain.Budget()
        summary["solve_calls"] = budget.by_book
        alt = chain.traverse(feed.records(root), feed.outcomes(root), feed.CALENDAR,
                             alternative=True, budget=budget)
        runs["LIMIT"] = alt
        summary["stops"] = alt.stops()
        chain.require(base.coverage == alt.coverage, "COVERAGE_CHANGED")
        if not alt.stops():
            chain.require(all(v == 235 for v in budget.by_book.values()), "CALL_COUNT")
            chain.require(len(alt.measures) == 235, "MEASURES")
        step = "SUMMARY"
        books = metrics.summaries(base, alt)
        pairs = metrics.pair_table(base, alt)
        matrices = metrics.scenario_table(alt)
        write_csv(out, "books", books)
        write_csv(out, "pairs", pairs)
        if matrices:
            write_csv(out, "scenarios", matrices)
        summary.update(books=books, pairs=pairs, scenarios=matrices,
                       calls=sum(budget.by_book.values()), first_reversal=min(
                           (p["first_reversal"] for p in pairs
                            if p["first_reversal"] not in (metrics.NONE, chain.UNKNOWN)),
                           default=chain.UNKNOWN if alt.stops() else metrics.NONE))
        if not alt.stops():
            rows = [r for account in alt.books.values() for r in account.rows]
            summary.update(max_balance_error=max(r["balance"] for r in rows),
                           iterations=sum(r["iterations"] for r in rows),
                           gap_max=max(r["gap"] for r in rows),
                           status="COMPLETE")
    except (ValueError, ArithmeticError, RuntimeError, OSError, KeyError) as error:
        summary["status"] = "STOP"
        summary["failure"] = dict(stage=step, error=type(error).__name__)
        if isinstance(error, ValueError) and str(error).isascii() and str(error).isupper() and str(error).replace("_", "").isalpha():
            summary["failure"]["code"] = str(error)
    diagnostics(out, runs)
    write_csv(out, "control", metrics.control_rows(controls))
    serialize(out, summary, chapter.render(summary))
    print(summary["status"], summary.get("solve_calls", {}), summary.get("failure", {}))
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py repo out R132_DATA")
    result = experiment(*(Path(v).resolve() for v in sys.argv[1:]))
    if result["status"] == "STOP":
        raise SystemExit(1)
