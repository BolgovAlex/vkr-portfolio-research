"""Independently rebuild fresh synchronized paths and P26 fixed-mask metrics."""

import argparse
import json
import math
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
MASKS = ("small_capacity", "large_capacity", "all")
SIDES = ("reference", "group_first")
PROTOCOL = "e215ff0e286ed5ed865d42bbb3d9bc2a6b79b164c5e67188354c16e6390585d8"


def indices(seed, count, law_rows):
    return np.random.default_rng(seed).integers(0, law_rows, (count, 12))


def keys(rows):
    return {tuple(map(int, row)) for row in rows}


def es99(loss):
    ordered = np.sort(loss)
    n = len(ordered)
    mass = n * 0.01
    complete = int(mass)
    fraction = mass - complete
    return (
        math.fsum(
            [
                *(float(x) for x in ordered[n - complete :]),
                float(ordered[n - complete - 1]) * fraction,
            ]
        )
        / mass
    )


def portfolio_metrics(returns, package):
    exact = package.portfolio.exact_positions
    exposure = np.array([float(x) for x, _ in exact])
    cost = float(sum((c for _, c in exact), F(0)))
    gains = returns[:, package.columns] @ exposure
    wealth = 1 - cost + gains
    assert np.isfinite(wealth).all() and (wealth > 0).all()
    return np.log(wealth), -gains / (1 - cost)


def compute(law, packages, sample, prohibited, seen):
    size = sample["paths"]
    block = sample["chunk_paths"]
    first = sample["first_seed"]
    last = sample["last_seed"]
    assert (size, block, sample["blocks_per_path"], last - first + 1) == (
        16384,
        256,
        12,
        64,
    )
    records = {
        (tag, side): {"log": np.empty(size), "loss": np.empty(size)}
        for tag in MASKS
        for side in SIDES
    }
    digest = sha256()
    for num, seed in enumerate(range(first, last + 1)):
        starts = indices(seed, block, len(law))
        batch = keys(starts)
        assert len(batch) == block and not batch & (prohibited | seen)
        seen.update(batch)
        digest.update(np.asarray(starts, dtype="<i8").tobytes())
        paths = np.expm1(np.log1p(law)[starts].sum(axis=1))
        span = slice(num * block, (num + 1) * block)
        for (tag, side), record in records.items():
            log, loss = portfolio_metrics(paths, packages[tag][side])
            record["log"][span] = log
            record["loss"][span] = loss
    metrics = {}
    for tag in MASKS:
        ref = records[tag, "reference"]
        alt = records[tag, "group_first"]
        delta = alt["log"] - ref["log"]
        mean = float(delta.mean())
        margin = float(t.ppf(0.975, size - 1) * delta.std(ddof=1) / np.sqrt(size))
        es_ref = es99(ref["loss"])
        es_alt = es99(alt["loss"])
        metrics[tag] = {
            "paired_mean_log_bps": mean * 10000,
            "mc95_bps": [(mean - margin) * 10000, (mean + margin) * 10000],
            "wins": int((delta > 0).sum()),
            "ties": int((delta == 0).sum()),
            "losses": int((delta < 0).sum()),
            "reference_es99": es_ref,
            "candidate_es99": es_alt,
            "es99_candidate_minus_reference": es_alt - es_ref,
        }
    return digest.hexdigest(), metrics


def archive_check(args):
    from collections import Counter
    from unittest.mock import patch

    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.fresh_growth_validation import (
        run as loader,
    )

    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "966f34cd1cdc50612ffed1d0f68f58b3048ef866b4a815c68b12945bf159da2f"
    )
    proto_raw = (HERE / "protocol.json").read_bytes()
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"] == PROTOCOL
    protocol = json.loads(proto_raw)
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    captures = {}
    sources = {}
    previous = set()
    old_seeds = set()
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        original = loader.p7.masked_package
        for day, sample in protocol["samples"].items():
            captured = []

            def capture(
                lots, mask, marks, limits, costs, fee, nav, reserve, _captured=captured
            ):
                _captured.append(
                    (
                        list(lots),
                        list(mask),
                        list(marks),
                        list(limits),
                        list(costs),
                        fee,
                        nav,
                        reserve,
                    )
                )
                return original(lots, mask, marks, limits, costs, fee, nav, reserve)

            with patch.object(loader.p7, "masked_package", capture):
                sources[day] = loader.signal_source(protocol, day, sample)
            assert len(captured) == 6
            captures[day] = captured
            source = sources[day]
            scenario = source["scenario"]
            n = source["law_rows"]
            seed = scenario["design_seed"]
            evaluation = scenario["independent_first_seed"]
            batches = [(seed, 768)] + [(evaluation + i, 256) for i in range(16)]
            fresh_old = set()
            for old_seed, count in batches:
                batch = keys(indices(old_seed, count, n))
                assert len(batch) == count and not (batch & fresh_old)
                fresh_old.update(batch)
                old_seeds.add(old_seed)
            assert len(fresh_old) == 768 + 4096
            # Compare reconstructed complete sequences, independent of the loader's byte encoding
            decoded = {
                tuple(np.frombuffer(b, dtype="<i8").tolist())
                for b in source["old_keys"]
            }
            assert decoded == fresh_old
            previous |= fresh_old
            archive = json.loads((HERE.parent / sample["source_result"]).read_bytes())
            for side in SIDES:
                book = archive["books"][side]
                decision = book["decisions"][day]
                assert (
                    decision["signal_positions"] == {}
                    and D(decision["signal_nav_usd"]) == D(100000)
                    and D(decision["settled_cash_on_signal_usd"]) == D(100000)
                )
                orders = book["execution"][day]["orders"]
                values = Counter(
                    (
                        int(D(r["lots"])),
                        D(decision["signal_marks_usd"][r["security_id"]]),
                        D(r["limit_usd"]),
                    )
                    for r in orders
                )
                cap = captured[4 if side == "reference" else 5]
                lots, mask, marks, limits, costs, fee, nav, reserve = cap
                assert all(mask) and nav == D(100000) and fee == D(".0003")
                rebuilt = Counter(
                    (int(q), D(m), D(lim))
                    for q, m, lim in zip(lots, marks, limits, strict=True)
                    if q
                )
                assert values == rebuilt
                assert all(
                    cost == lim * (1 + fee) - mark
                    for cost, lim, mark in zip(costs, limits, marks, strict=True)
                )
                assert (
                    reserve
                    == sum(
                        (
                            D(q) * lim * (1 + fee)
                            for q, lim in zip(lots, limits, strict=True)
                        ),
                        D(0),
                    )
                    <= nav
                )
                assert reserve == D(decision["policy_limit_reserve_usd"])
            for i, tag in enumerate(MASKS):
                lhs, rhs = captured[2 * i], captured[2 * i + 1]
                assert lhs[1] == rhs[1] and lhs[2:7] == rhs[2:7]
                budgets = [
                    sum(
                        (
                            D(q) * m
                            for q, m, allowed in zip(
                                cap[0], cap[2], cap[1], strict=True
                            )
                            if allowed
                        ),
                        D(0),
                    )
                    for cap in (lhs, rhs)
                ]
                assert (
                    budgets[0]
                    == budgets[1]
                    == D(source["masks"][tag]["marked_budget_usd"])
                )
                for j, side in enumerate(SIDES):
                    pkg = source["packages"][tag][side]
                    cap = (lhs, rhs)[j]
                    marked = F(budgets[j])
                    exposure = sum(
                        (mark for mark, _ in pkg.portfolio.exact_positions), F(0)
                    )
                    transition = sum(
                        (cost for _, cost in pkg.portfolio.exact_positions), F(0)
                    )
                    assert exposure * F(cap[6]) == marked
                    exact_cost = sum(
                        (
                            F(q) * F(c)
                            for q, c, allowed in zip(
                                cap[0], cap[4], cap[1], strict=True
                            )
                            if allowed
                        ),
                        F(0),
                    )
                    assert transition * F(cap[6]) == exact_cost
        fresh_seeds = [
            seed
            for s in protocol["samples"].values()
            for seed in range(s["first_seed"], s["last_seed"] + 1)
        ]
        assert (
            len(fresh_seeds) == len(set(fresh_seeds))
            and not set(fresh_seeds) & old_seeds
        )
        seen = set()
        out = {
            "result_sha256": args.result_sha256,
            "protocol_sha256": PROTOCOL,
            "dates": {},
            "scope": "same conditional law and reconstructed packages; MC intervals describe simulation error only",
        }
        for day, sample in protocol["samples"].items():
            source = sources[day]
            digest, metrics = compute(
                source["law"], source["packages"], sample, previous, seen
            )
            actual = result["dates"][day]["fresh_evaluation"]
            assert digest == actual["block_starts_le_i64_sha256"]
            for tag, m in metrics.items():
                expected = actual["masks"][tag]
                for key in ("wins", "ties", "losses"):
                    assert m[key] == expected[key], (
                        day,
                        tag,
                        key,
                        m[key],
                        expected[key],
                    )
                for key in (
                    "paired_mean_log_bps",
                    "reference_es99",
                    "candidate_es99",
                    "es99_candidate_minus_reference",
                ):
                    assert abs(m[key] - expected[key]) < 1e-9, (
                        day,
                        tag,
                        key,
                        m[key],
                        expected[key],
                    )
                assert all(
                    abs(a - b) < 1e-9
                    for a, b in zip(m["mc95_bps"], expected["mc95_bps"], strict=True)
                )
                for key, count in [
                    ("win_fraction", "wins"),
                    ("tie_fraction", "ties"),
                    ("loss_fraction", "losses"),
                ]:
                    assert abs(expected[key] - m[count] / sample["paths"]) < 1e-15
            primary = metrics["all"]
            passed = (
                primary["mc95_bps"][0] > 0
                and primary["es99_candidate_minus_reference"] <= 0
            )
            assert passed == actual["all_lower_mc95_positive_and_es99_nonincreasing"]
            out["dates"][day] = {
                "index_sha256": digest,
                "old_sequences": 768 + 4096,
                "fresh_sequences": sample["paths"],
                "masks": metrics,
                "primary_passed": passed,
            }
        assert result["primary_both_dates"] == all(
            x["primary_passed"] for x in out["dates"].values()
        )
        out["primary_both_dates"] = result["primary_both_dates"]
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P26 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    class P:
        pass

    class Package:
        pass

    p = Package()
    p.columns = [0, 1]
    p.portfolio = P()
    p.portfolio.exact_positions = [(F(1, 10), F(0)), (F(1, 10), F(0))]
    logs, loss = portfolio_metrics(np.array([[0.1, -0.1], [0.0, 0.0]]), p)
    assert np.allclose(logs, 0) and np.allclose(loss, 0)
    assert es99(np.arange(100, dtype=float)) == 99
    assert len(keys(np.array([[1, 300], [1, 44]]))) == 2
    print("synthetic portfolio, ES99 and full index keys passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--result-sha256")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.result_sha256:
        parser.error("frozen result SHA and explicit GO required")
    archive_check(args)


if __name__ == "__main__":
    main()
