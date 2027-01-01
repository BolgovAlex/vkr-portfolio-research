"""Однократная оценка и проверка разрешенных сводок"""

from fractions import Fraction
from itertools import combinations
import json
from math import ceil, floor, fsum, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r159 import feed
from r159.results.astra import api
from r159.results.astra.report import section


def _safe(vectors):
    return all(
        sum(abs(a - b) > feed.EPS for a, b in zip(left, right, strict=True)) >= 5
        for left, right in combinations(vectors, 2)
    )


def _controls(rows):
    # Помимо трех правил R159 учитываем опубликованные контрасты joint в R158
    for name in feed.RULES:
        yield [s["net"][name] for s in rows]
    for name in ("full", "half", "robust"):
        series = []
        for s in rows:
            lam = feed.prior.line.choose(s["dh"], s["db"])[name]
            series.append(log(s["a"] + lam * (s["b"] - s["a"])))
        yield series


def _public(raw, allowed):
    low, high = raw["lower"], raw["upper"]
    ok = 0 <= high - low <= feed.EPS and 0 <= raw["residual"] <= feed.EPS
    feed.require(ok, "STOP допуск")
    result: dict = dict(lower=None, upper=None, certified=ok, support=raw["support"])
    if not allowed or raw["support"] < 5:
        return result, "SUPPRESSED"
    ticks = 10**7
    result.update(lower=floor(Fraction(low) * ticks) / ticks,
                  upper=ceil(Fraction(high) * ticks) / ticks)
    if low >= feed.DELTA:
        return result, "YES"
    return result, "NO" if high < feed.DELTA else "UNKNOWN"


def _measure(rows):
    feed.require(len(rows) == len({str(s["day"])[:7] for s in rows}) == 270, "STOP календарь")
    raw, direct = api._estimate(rows)
    check = [g - s["net"]["fixed"] for g, s in zip(direct, rows, strict=True)]
    mean = fsum(check) / len(rows)
    feed.require(raw["lower"] - feed.EPS <= mean <= raw["upper"] + feed.EPS,
                 "STOP прямое сравнение")
    feed.require(raw["support"] == sum(abs(v) > feed.EPS for v in check), "STOP опора")
    return _public(raw, _safe([direct, *_controls(rows)]))


def main(root, out, data):
    feed.require(root.resolve() == Path(__file__).resolve().parents[5], "STOP корень")
    out.mkdir(parents=True, exist_ok=False)
    try:
        rows = feed.panel(Path(data), with_close=True)
        result, verdict = _measure(rows)
        page = section(result, verdict)
    except (ValueError, OSError, KeyError) as error:
        status = "UNKNOWN" if "UNKNOWN" in str(error) else "STOP"
        result = dict(lower=None, upper=None, certified=False, support=None)
        page = f"### {status}\n\nНет подтвержденной оценки на полном входе"
    text = json.dumps({"result": result}, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    (out / "section.md").write_text(page.strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
