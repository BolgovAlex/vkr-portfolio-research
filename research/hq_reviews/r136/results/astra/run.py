"""Один проход по готовому потоку R136 без использования фактических изменений"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys

import numpy
import scipy
import threadpoolctl

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r136 import feed
from r136.results.astra import analysis136 as analysis
from r136.results.astra.report import section

TASK = Path(__file__).resolve().parents[2]


def publish(out, summary):
    (out/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True,
                                              indent=2, allow_nan=False)+"\n", encoding="utf-8")
    for name in ("signs", "forecasts", "comparisons"):
        if name not in summary:
            continue
        table = summary[name]
        with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, list(table[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
    (out/"section.md").write_text(section(summary).strip()+"\n", encoding="utf-8")


def main(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    summary: dict = dict(status="STOP", reason=None, realized_growth="UNKNOWN",
                   trading="UNKNOWN", portfolio_optimizations=0, tariff=feed.BASE,
                   log_diagnostic=analysis.EPS)
    try:
        if repo / "research/hq_reviews/r136" != TASK:
            raise ValueError("ROOT")
        versions = (platform.python_version(), numpy.__version__, scipy.__version__,
                    threadpoolctl.__version__)
        if versions != ("3.13.2","2.3.5","1.17.0","3.6.0"):
            raise ValueError("VERSIONS")
        if any(t["num_threads"] != 1 for t in threadpoolctl.threadpool_info()):
            raise ValueError("THREADS")
        for line in (TASK/"astra.sha256").read_text(encoding="utf-8").splitlines():
            digest, key = line.split()
            if sha256((repo/key).read_bytes()).hexdigest() != digest:
                raise ValueError("HASH")
        for s, result, _ in feed.walk(root, analysis.measure):
            if (s["day"] != feed.DAYS[len(rows)] or s["t"] != feed.BASE or
                    not s["day"] < s["end"] <= "2021-12-31"):
                raise ValueError("CALENDAR")
            rows.append(result)
        if len(rows) != len(feed.DAYS):
            raise ValueError("COVERAGE")
        summary.update(**analysis.aggregate(rows), status="COMPLETE")
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError, RuntimeError) as err:
        code = str(err)
        summary["reason"] = (code if code.isascii() and code.isupper() and
                             code.replace("_","").isalnum() and len(code)<35 else type(err).__name__)
    summary["scope"] = analysis.scope(rows)
    publish(out, summary)
    print(summary["status"], summary["scope"], summary["reason"])
    return summary["status"]


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py repo out R136_DATA")
    if main(*(Path(v).resolve() for v in sys.argv[1:])) != "COMPLETE":
        raise SystemExit(1)
