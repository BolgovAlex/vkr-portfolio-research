"""Сертификация готовых решений, без использования следующей цены"""

import csv
from fractions import Fraction as R
from hashlib import sha256
import json
from math import fsum
from pathlib import Path
import platform
import sys

import numpy
import scipy
import threadpoolctl

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r137 import feed
from r137.results.astra.geometry import inspect
from r137.results.astra.report import section

TASK = Path(__file__).resolve().parents[2]
MAIN = ("robust", "delayed")
COUNTS = ("equal_optimum", "strict", "separated", "material", "room_at_ray", "capital_only",
          "raw_positive", "equal_vector", "close_vector", "close_stock", "turnover_saved",
          "narrower_1e14", "small_residual")


def on_signal(s):
    return {(name, mode): inspect(s, name, mode) for name in feed.RULES for mode in feed.MODES}


def headline(values):
    """Единственный денежный итог, без пересекающихся сумм по подгруппам"""
    n = len(values)
    result: dict = dict(n=n, status="WITHHELD")
    if n < 5 or sum(v["material"] for v in values) < 5:
        return result
    low = sum((v["lower_gain"] for v in values), R(0))/n
    high = sum((v["upper_gain"] for v in values), R(0))/n
    observed = fsum(v["gain"] for v in values)/n
    if not low - R(feed.TOL) <= R(observed) <= high + R(feed.TOL):
        raise ValueError("MEAN")
    # Обе рациональные границы и разность по пакетам должны давать те же центы
    cents = {round(v*10_000_000) for v in (low, high, R(observed))}
    if len(cents) != 1:
        result["status"] = "UNKNOWN"
        return result
    value = cents.pop()
    result.update(status="CERTIFIED", mean_gain_pp=value/100000, mean_usd_per_100k=value/100)
    return result


def summarize(rows):
    strict = [r for r in rows if r[0]]
    scope = dict(signals=len(rows), ready=sum(r[1] for r in rows),
                 strict_signals=len(strict), strict_ready=sum(r[1] for r in strict))
    counts = []
    for period, group in (("STRICT", strict), ("LATE", [r for r in rows if not r[0]])):
        if not group:
            continue
        ready = sum(r[1] for r in group)
        for name in feed.RULES:
            for mode in feed.MODES:
                values = [r[2][name,mode] for r in group]
                cases = {key:sum(int(v[key]) for v in values) for key in COUNTS}
                if (cases["equal_optimum"] + cases["strict"] != len(group) or
                        cases["room_at_ray"] + cases["capital_only"] != cases["strict"] or
                        not cases["material"] <= cases["separated"] <= cases["strict"]):
                    raise ValueError("COUNTS")
                counts.append(dict(period=period, name=name, mode=mode, n=len(group),
                                   ready=ready, **cases))
    return scope, counts


def main(repo, out, root):
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    summary: dict = dict(status="STOP", reason=None, primary=dict(status="UNKNOWN"),
                         future_growth="UNKNOWN", execution="UNKNOWN")
    try:
        if repo / "research/hq_reviews/r137" != TASK:
            raise ValueError("ROOT")
        versions = platform.python_version(), numpy.__version__, scipy.__version__, threadpoolctl.__version__
        if versions != ("3.13.2","2.3.5","1.17.0","3.6.0"):
            raise ValueError("VERSIONS")
        if any(t["num_threads"] != 1 for t in threadpoolctl.threadpool_info()):
            raise ValueError("THREADS")
        for line in (TASK/"astra.sha256").read_text(encoding="utf-8").splitlines():
            digest, key = line.split()
            if sha256((repo/key).read_bytes()).hexdigest() != digest:
                raise ValueError("HASH")
        for s, prepared, _ in feed.walk(root, on_signal):
            if s["day"] != feed.DAYS[len(rows)] or not s["day"] < s["end"] <= "2021-12-31":
                raise ValueError("CALENDAR")
            rows.append((s["end"] <= feed.STRICT_END, bool(s["ready"]), prepared))
        if len(rows) != len(feed.DAYS):
            raise ValueError("COVERAGE")
        summary.update(status="COMPLETE", primary=headline([r[2][MAIN] for r in rows if r[0]]))
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError, RuntimeError) as err:
        code = str(err)
        summary["reason"] = (code if code.isascii() and code.isupper() and
                             code.replace("_","").isalnum() and len(code)<35 else type(err).__name__)
    summary["scope"], summary["counts"] = summarize(rows)
    (out/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, sort_keys=True,
                                              indent=2, allow_nan=False)+"\n", encoding="utf-8")
    if summary["counts"]:
        with (out/"certificates.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, list(summary["counts"][0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(summary["counts"])
    (out/"section.md").write_text(section(summary).strip()+"\n", encoding="utf-8")
    print(summary["status"], summary["scope"], summary["reason"])
    return summary["status"]


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py repo out R137_DATA")
    if main(*(Path(v).resolve() for v in sys.argv[1:])) != "COMPLETE":
        raise SystemExit(1)
