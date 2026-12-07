"""Independent common cancellation bounds, analytic expectation and rowwise stress."""

import argparse
import itertools
import json
from decimal import localcontext
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
PROTOCOL = "e79c84b4653cc1c2abd8d68634a9a69e1150c9daeb94fa5ce4c957964c2d7d8f"
KS = (0, 1, 2, 5)
QUANTILES = (0.01, 0.05, 0.5, 0.95, 0.99)


def paths(history, law, starts, h):
    k, r = divmod(h, 21)
    targets = np.log1p(law)
    full = (
        np.sum(targets[starts[:, :k]], axis=1)
        if k
        else np.zeros((len(starts), law.shape[1]))
    )
    if r:
        ix = starts[:, k]
        hist = np.log(history)
        full += (
            hist[ix + r]
            - hist[ix]
            + r / 21 * (targets[ix] - (hist[ix + 21] - hist[ix]))
        )
    return np.expm1(full)


def gross(history, law, h):
    k, r = divmod(h, 21)
    factor = np.mean(1 + law, axis=0) ** k
    if r:
        hist = np.log(history)
        n = len(law)
        ix = np.arange(n)
        prefix = (
            hist[ix + r]
            - hist[ix]
            + r / 21 * (np.log1p(law) - (hist[ix + 21] - hist[ix]))
        )
        factor *= np.exp(prefix).mean(axis=0)
    return factor


def subsets(names, values):
    base = float(sum(values))
    order_pos = sorted(
        (i for i, v in enumerate(values) if v > 0), key=lambda i: (-values[i], names[i])
    )
    order_neg = sorted(
        (i for i, v in enumerate(values) if v < 0), key=lambda i: (values[i], names[i])
    )
    out = {}
    for k in KS:
        worst = order_pos[:k]
        best = order_neg[:k]
        lower = base - sum(values[i] for i in worst)
        upper = base - sum(values[i] for i in best)
        if k <= 2:
            masks = [
                combo
                for c in range(k + 1)
                for combo in itertools.combinations(range(len(values)), c)
            ]
            assert np.isclose(
                lower,
                min(base - sum(values[i] for i in comb) for comb in masks),
                rtol=1e-12,
                atol=1e-12,
            )
            assert np.isclose(
                upper,
                max(base - sum(values[i] for i in comb) for comb in masks),
                rtol=1e-12,
                atol=1e-12,
            )
        out[str(k)] = {
            "min": lower,
            "max": upper,
            "worst": [names[i] for i in worst],
            "best": [names[i] for i in best],
        }
    cumulative = base
    critical = 0 if cumulative <= 0 else None
    if critical is None:
        for k, i in enumerate(order_pos, 1):
            cumulative -= values[i]
            if cumulative <= 0:
                critical = k
                break
    return out, critical


def extremes(matrix, k):
    base = matrix.sum(axis=1)
    sorted_values = np.sort(matrix, axis=1)
    if not k:
        return base, base
    return base - np.maximum(sorted_values[:, -k:], 0).sum(axis=1), base - np.minimum(
        sorted_values[:, :k], 0
    ).sum(axis=1)


def describe(values):
    return {
        "mean_usd": float(values.mean()),
        "positive_fraction": float((values > 0).mean()),
        "zero_fraction": float((values == 0).mean()),
        "negative_fraction": float((values < 0).mean()),
        "quantiles_usd": {str(q): float(np.quantile(values, q)) for q in QUANTILES},
    }


def archive_check(args):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.holding_horizon_bridge import (
        run as source_loader,
    )

    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    proto = (HERE / "protocol.json").read_bytes()
    assert sha256(proto).hexdigest() == result["protocol_sha256"] == PROTOCOL
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "b8ad94a38832d553070f968575cbb28591139f7c11da8d9e7792ad42823ef6af"
    )
    protocol = json.loads(proto)
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    for path, digest in protocol["workspace_sha256"].items():
        assert sha256((p19.ROOT / path).read_bytes()).hexdigest() == digest
    p26 = json.loads(
        (HERE.parent / "fresh_growth_validation/protocol.json").read_bytes()
    )
    p28 = json.loads((HERE.parent / "holding_horizon_bridge/result.json").read_bytes())
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": PROTOCOL,
        "dates": {},
        "scope": "conditional same law and frozen packets, fixed subsets distinct from pathwise hindsight stress",
    }
    original = p19.ANNUAL.bounded_orders
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        for day, state in protocol["states"].items():
            captured = []

            def recorder(*rargs, _captured=captured, **kwargs):
                chooser = original(*rargs, **kwargs)

                def wrapped(*a, **kw):
                    res = chooser(*a, **kw)
                    _captured.append(res[1])
                    return res

                return wrapped

            sample = p26["samples"][day]
            with patch.object(p19.ANNUAL, "bounded_orders", recorder):
                source, history, pairs, dates = source_loader.signal_source(
                    p26, day, sample
                )
            assert len(captured) == 1
            names = [r[0] for r in sorted(captured[0])]
            assert len(names) == history.shape[1] == source["law"].shape[1]
            exposure = {}
            costs = {}
            n = len(names)
            for side in ("reference", "group_first"):
                package = source["packages"]["all"][side]
                ev = np.zeros(n)
                cv = np.zeros(n)
                for col, (mark, cost) in zip(
                    package.columns, package.portfolio.exact_positions, strict=True
                ):
                    ev[col] = float(mark * 100000)
                    cv[col] = float(cost * 100000)
                assert sum(
                    (mark * 100000 for mark, _ in package.portfolio.exact_positions),
                    F(0),
                ) == F(package.cash["marked_usd"])
                assert sum(
                    (cost * 100000 for _, cost in package.portfolio.exact_positions),
                    F(0),
                ) == F(package.cash["paid_usd"]) - F(package.cash["marked_usd"])
                exposure[side] = ev
                costs[side] = cv
            eligible = (exposure["reference"] > 0) | (exposure["group_first"] > 0)
            ids = np.asarray(names)[eligible].tolist()
            exp = (exposure["group_first"] - exposure["reference"])[eligible]
            cost = (costs["group_first"] - costs["reference"])[eligible]
            h = state["expected_h"]
            horizons = sorted({h, 252})
            assert sum(pairs[min(pairs)] < d <= max(pairs) for d in dates) == h
            expected = result["dates"][day]
            assert len(ids) == expected["eligible_names"]
            max_contribution_error = 0.0
            histories = {}
            bounds = {}
            outputs = {}
            for hz in horizons:
                factor = gross(history, source["law"], hz)[eligible]
                contributions = exp * (factor - 1) - cost
                stored = expected["horizons"][str(hz)]
                recorded = stored["individual_expected_contributions_usd"]
                for name, v in zip(ids, contributions, strict=True):
                    max_contribution_error = max(
                        max_contribution_error, abs(v - recorded[name])
                    )
                    assert abs(v - recorded[name]) < 1e-9
                b, critical = subsets(ids, contributions)
                ref = stored["fixed_subset_exact"]
                assert critical == ref["critical_k_nonpositive"]
                assert abs(sum(contributions) - ref["base_expected_usd"]) < 1e-9
                for k in KS:
                    row = ref["by_k"][str(k)]
                    assert (
                        abs(b[str(k)]["min"] - row["minimum_expected_usd"]) < 1e-9
                        and abs(b[str(k)]["max"] - row["maximum_expected_usd"]) < 1e-9
                    )
                    assert (
                        b[str(k)]["worst"] == row["worst_canceled_ids"]
                        and b[str(k)]["best"] == row["best_canceled_ids"]
                    )
                histories[hz] = contributions
                bounds[hz] = b
                outputs[hz] = {k: {"lo": [], "hi": [], "fixed": []} for k in KS}
            digest = sha256()
            full_logs = {
                hz: {side: [] for side in ("reference", "group_first")}
                for hz in horizons
            }
            for seed in range(sample["first_seed"], sample["last_seed"] + 1):
                starts = np.random.default_rng(seed).integers(
                    0, len(source["law"]), (sample["chunk_paths"], 12)
                )
                digest.update(np.asarray(starts, dtype="<i8").tobytes())
                for hz in horizons:
                    returns = paths(history, source["law"], starts, hz)
                    delta = returns[:, eligible] * exp - cost
                    for k in KS:
                        lo, hi = extremes(delta, k)
                        canceled = set(bounds[hz][str(k)]["worst"])
                        keep = np.array([name not in canceled for name in ids])
                        outputs[hz][k]["lo"].extend(lo.tolist())
                        outputs[hz][k]["hi"].extend(hi.tolist())
                        outputs[hz][k]["fixed"].extend(
                            delta[:, keep].sum(axis=1).tolist()
                        )
                    for side in ("reference", "group_first"):
                        wealth = (
                            1 + (returns @ exposure[side] - costs[side].sum()) / 100000
                        )
                        full_logs[hz][side].extend(np.log(wealth).tolist())
                    assert np.allclose(
                        delta.sum(axis=1),
                        (
                            np.exp(full_logs[hz]["group_first"][-len(delta) :])
                            - np.exp(full_logs[hz]["reference"][-len(delta) :])
                        )
                        * 100000,
                        rtol=4e-12,
                        atol=1e-9,
                    )
            assert (
                digest.hexdigest()
                == expected["block_starts_le_i64_sha256"]
                == p28["dates"][day]["holding"]["block_starts_le_i64_sha256"]
            )
            dayout = {
                "eligible_names": len(ids),
                "max_contribution_error_usd": max_contribution_error,
                "index_sha256": digest.hexdigest(),
                "horizons": {},
            }
            for hz in horizons:
                reference = p28["dates"][day]["holding"]["masks"]["all"][str(hz)]
                paired = np.array(full_logs[hz]["group_first"]) - np.array(
                    full_logs[hz]["reference"]
                )
                assert (
                    abs(float(paired.mean()) * 10000 - reference["paired_mean_log_bps"])
                    < 1e-9
                )
                result_h = expected["horizons"][str(hz)]
                detail = {}
                for k in KS:
                    data = outputs[hz][k]
                    r = result_h["by_k"][str(k)]
                    for which, label in [
                        ("lo", "pathwise_min"),
                        ("hi", "pathwise_max"),
                    ]:
                        own = describe(np.array(data[which]))
                        old = r[label]
                        for key in (
                            "mean_usd",
                            "positive_fraction",
                            "zero_fraction",
                            "negative_fraction",
                        ):
                            assert abs(own[key] - old[key]) < 1e-9
                        for q, v in own["quantiles_usd"].items():
                            assert abs(v - old["quantiles_usd"][q]) < 1e-9
                    fixed = np.array(data["fixed"])
                    mean = float(fixed.mean())
                    err = float(
                        t.ppf(0.975, len(fixed) - 1)
                        * fixed.std(ddof=1)
                        / np.sqrt(len(fixed))
                    )
                    assert abs(mean - r["fixed_worst_subset_mc"]["mean_usd"]) < 1e-9
                    assert all(
                        abs(x - y) < 1e-9
                        for x, y in zip(
                            [mean - err, mean + err],
                            r["fixed_worst_subset_mc"]["mc95_usd"],
                            strict=True,
                        )
                    )
                    detail[str(k)] = {
                        "fixed_min_usd": bounds[hz][str(k)]["min"],
                        "fixed_max_usd": bounds[hz][str(k)]["max"],
                        "worst_ids": bounds[hz][str(k)]["worst"],
                        "pathwise_min": describe(np.array(data["lo"])),
                        "fixed_min_mc_mean_usd": mean,
                    }
                dayout["horizons"][str(hz)] = {
                    "fixed": detail,
                    "critical_k_nonpositive": subsets(ids, histories[hz])[1],
                }
            out["dates"][day] = dayout
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P30 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    names = ["a", "b", "c"]
    v = np.array([3.0, 2.0, -1.0])
    bounds, critical = subsets(names, v)
    assert bounds["1"]["min"] == 1 and bounds["2"]["min"] == -1 and critical == 2
    low, high = extremes(v[None, :], 2)
    assert low[0] == -1 and high[0] == 5
    history = np.exp(np.arange(50, dtype=float)[:, None] * 0.001)
    law = history[21:] / history[:-21] - 1
    assert np.allclose(gross(history, law, 22), np.exp(0.022)) and np.allclose(
        gross(history, law, 252), np.exp(0.252)
    )
    print("synthetic gross and cancellation corners passed")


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
        parser.error("frozen result SHA and GO required")
    archive_check(args)


if __name__ == "__main__":
    main()
