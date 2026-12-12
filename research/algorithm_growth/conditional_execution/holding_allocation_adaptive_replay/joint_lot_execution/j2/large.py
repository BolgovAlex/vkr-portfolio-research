"""Полный денежный контроль C2 на 24 искусственных именах."""

import argparse
import json
import os
import resource
import sys
from decimal import Decimal as D
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path
from time import perf_counter

import numpy as np
from threadpoolctl import threadpool_limits

from ..h2.study import moments
from ..selection import Buy, Forecast
from .selection import evaluate

SHA256 = "ba19d93ce16ab774764707983beb07f4092c9f264081e770d691916196dc9799"


def fixture():
    names = tuple(f"i{i:02}" for i in range(24))
    reference = tuple(int(i % 12 < 6) for i in range(24))
    buys = tuple(
        Buy(key, 100, D("1.01"), i // 12, 1, reference[i])
        for i, key in enumerate(names)
    )
    p = (Fraction(51, 101),) * len(names)
    a = (Fraction(102, 101),) * len(names)
    b = (Fraction(51, 101),) * len(names)
    forced = tuple(Fraction(0 if s else 1, 8) for s in reference)
    gated = tuple(Fraction(0 if s else 3, 32) for s in reference)
    stats = moments(p, a, b, forced, gated)
    refusal = tuple(1 - value for value in stats.probability)
    models = {
        "F": Forecast(stats.a, stats.F, (0.0,) * len(names)),
        "J": Forecast(stats.b, stats.J, refusal),
        "H": Forecast(stats.b, stats.H, refusal),
    }
    return names, reference, buys, models


def require(actual, expected, key):
    if actual != expected:
        raise ValueError(f"{key}: {actual!r}, ожидалось {expected!r}")


def check(names, reference, models, packages, receipt):
    for key, value in {
        "status": "selected",
        "complete": True,
        "work": 862270,
        "group_roots": [1, 1],
        "group_budget_cents": [600, 600],
        "group_shifts": [24, 24],
        "group_trials": [4222, 4222],
        "group_leaves": [924, 924],
        "pair_trials": 853776,
        "enumerated_vectors": 853776,
        "nominal_rejected": 0,
        "cash_rejected": 0,
        "paired_buckets": 1,
        "matched_controls": 1,
        "variance_rejected": 0,
        "variance_eligible": 853775,
        "canonical_rows": 853776,
        "canonical_bytes": 119528809,
        "canonical_sha256": SHA256,
    }.items():
        require(receipt[key], value, key)
    require(
        models["H"].net, tuple(0.0 if s else 1 / 16 for s in reference), "H на акцию"
    )
    require(packages["S"], reference, "S")
    require(packages["M"], reference, "M")
    winner = tuple(1 - s for s in reference)
    mask = names[reference.index(0)]
    decisions = {}
    for role, slot, score in (
        ("F", "full_execution", Fraction(11, 8)),
        ("H", "auxiliary", Fraction(11, 16)),
        ("J", "limit_conditioned", Fraction(33, 32)),
    ):
        require(receipt["winners"][role], True, f"winners.{role}")
        positive = receipt["positive_candidates"][role]
        require(positive, 853703, f"positive_candidates.{role}")
        require(packages[role], winner, f"winner.{role}")
        detail = receipt["packages"][role]
        require(tuple(detail["matched_lots"].values()), reference, f"M.{role}")
        require(D(detail["reserve_usd"]), D("12.123636"), f"reserve.{role}")
        require(detail[slot]["worst_gap_usd"], float(score), f"score.{role}")
        require(detail[slot]["worst_cancelled_id"], mask, f"mask.{role}")
        decisions[role] = {
            "positive": positive,
            "zero_after_variance": receipt["variance_eligible"] - positive,
            "winner": [key for key, q in zip(names, winner, strict=True) if q],
            "matched": [key for key, q in zip(names, reference, strict=True) if q],
            "score_usd": str(score),
            "mask": mask,
        }
    return decisions


def save(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, sort_keys=True, indent=2)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve(strict=True)
    if not out.is_dir() or any(
        (parent / ".git").exists() for parent in (out, *out.parents)
    ):
        parser.error("--out должен указывать на новый каталог вне Git")
    os.umask(0o077)
    names, reference, buys, models = fixture()
    start = perf_counter()
    path = out / "candidates.jsonl"
    with path.open("xb") as journal, threadpool_limits(limits=1):
        packages, receipt = evaluate(
            buys,
            D("12.123636"),
            np.diag(reference),
            models["J"],
            models["F"],
            extra={"H": models["H"]},
            journal=journal,
        )
    elapsed = perf_counter() - start
    try:
        cases = check(names, reference, models, packages, receipt)
        with path.open("rb") as stream:
            require(file_digest(stream, "sha256").hexdigest(), SHA256, "файл перечня")
        require(path.stat().st_size, receipt["canonical_bytes"], "размер перечня")
    except (KeyError, ValueError) as error:
        save(out / "failure.json", {"mismatch": str(error), "receipt": receipt})
        raise
    fields = (
        "counter_version",
        "work",
        "group_roots",
        "group_shifts",
        "group_trials",
        "group_leaves",
        "pair_trials",
        "enumerated_vectors",
        "cash_rejected",
        "paired_buckets",
        "variance_eligible",
        "variance_rejected",
        "matched_controls",
        "canonical_version",
        "canonical_sha256",
        "canonical_bytes",
        "canonical_rows",
    )
    result = {
        "selection": {field: receipt[field] for field in fields},
        "reserve_usd": "12.123636",
        "decisions": cases,
    }
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    resources = {
        "elapsed_seconds": elapsed,
        "peak_rss_bytes": peak if sys.platform == "darwin" else peak * 1024,
    }
    save(out / "large.json", result)
    save(out / "resources.json", resources)
    print(json.dumps({**result, "resources": resources}, sort_keys=True))


if __name__ == "__main__":
    main()
