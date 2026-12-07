"""Устойчивость ожидаемой денежной разницы к общим отменам бумаг."""

import json
from argparse import ArgumentParser
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from .. import run as p19
from ..fresh_growth_validation import run as p26
from ..holding_horizon_bridge import run as p28

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "e79c84b4653cc1c2abd8d68634a9a69e1150c9daeb94fa5ce4c957964c2d7d8f"
NAV_USD = 100000
RTOL, ATOL = 4e-12, 1e-12
KS = (0, 1, 2, 5)
QUANTILES = (0.01, 0.05, 0.5, 0.95, 0.99)


def verify_inputs(*, require_implementation):
    path = HERE / "implementation.json"
    body = path.read_bytes() if path.exists() else None
    if body is None:
        assert not require_implementation
    else:
        implementation = json.loads(body)
        assert set(implementation) == {"protocol.json", "run.py"}
        for name, digest in implementation.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    for name, digest in protocol["workspace_sha256"].items():
        p19.settlement.checked_bytes(p19.ROOT / name, digest)
    p19.settlement.checked_bytes(
        Path(getfile(p19.GATE.replay.s06_paths)),
        protocol["workspace_sha256"]["tools/s06_paths.py"],
    )
    assert protocol["cancel_counts"] == list(KS)
    assert protocol["horizons"] == ["actual", 252]
    assert protocol["quantiles"] == list(QUANTILES)
    protocol28, protocol26, _, _ = p28.load_protocol()
    assert protocol["states"] == protocol28["states"]
    return protocol, protocol26, None if body is None else sha256(body).hexdigest()


def recover(protocol26, day, sample):
    original = p19.ANNUAL.bounded_orders
    record = {}

    def capture(*args, **kwargs):
        choose = original(*args, **kwargs)

        def wrapped(*a, **kw):
            result = choose(*a, **kw)
            record["orders"] = result[1]
            return result

        return wrapped

    with patch.object(p19.ANNUAL, "bounded_orders", capture):
        source, history, pairs, dates = p28.signal_source(protocol26, day, sample)
    names = [key for key, _, _ in sorted(record["orders"])]
    assert len(names) == history.shape[1] == source["law"].shape[1] and len(
        set(names)
    ) == len(names)
    return source, history, pairs, dates, names


def position_vectors(source, names):
    count = len(names)
    vectors = {}
    marked_totals = {}
    for side in p26.SIDES:
        package = source["packages"]["all"][side]
        exposure = np.zeros(count)
        costs = np.zeros(count)
        exact_marked = sum(
            (marked * NAV_USD for marked, _ in package.portfolio.exact_positions), F(0)
        )
        exact_cost = sum(
            (cost * NAV_USD for _, cost in package.portfolio.exact_positions), F(0)
        )
        assert exact_marked == F(D(package.cash["marked_usd"]))
        assert exact_cost == F(D(package.cash["paid_usd"])) - exact_marked
        marked_totals[side] = exact_marked
        for col, (marked, cost) in zip(
            package.columns, package.portfolio.exact_positions, strict=True
        ):
            exposure[col] = float(marked * NAV_USD)
            costs[col] = float(cost * NAV_USD)
        assert np.isclose(
            exposure.sum(), float(package.cash["marked_usd"]), rtol=RTOL, atol=ATOL
        )
        assert np.isclose(
            costs.sum(),
            float(package.cash["paid_usd"]) - float(package.cash["marked_usd"]),
            rtol=RTOL,
            atol=ATOL,
        )
        vectors[side] = exposure, costs
    assert marked_totals["reference"] == marked_totals["group_first"]
    eligible = (vectors["reference"][0] > 0) | (vectors["group_first"][0] > 0)
    assert eligible.any()
    return (
        np.asarray(names)[eligible].tolist(),
        (vectors["group_first"][0] - vectors["reference"][0])[eligible],
        (vectors["group_first"][1] - vectors["reference"][1])[eligible],
        eligible,
    )


def expected_gross(history, law, horizon):
    """Математическое ожидание S06 по всем допустимым началам блоков."""
    whole, remainder = divmod(horizon, 21)
    block_mean = np.mean(1 + law, axis=0)
    if remainder:
        daily = np.diff(np.log(history), axis=0)
        starts = np.arange(len(law))[:, None] + np.arange(21)
        raw = daily[starts]
        adjustment = (np.log1p(law) - raw.sum(axis=1)) / 21
        partial = np.exp(raw[:, :remainder, :].sum(axis=1) + remainder * adjustment)
        prefix_mean = partial.mean(axis=0)
    else:
        prefix_mean = np.ones(law.shape[1])
    return block_mean**whole * prefix_mean


def subset_bounds(names, expected_delta):
    values = list(map(float, expected_delta))
    positives = sorted(
        (i for i, v in enumerate(values) if v > 0), key=lambda i: (-values[i], names[i])
    )
    negatives = sorted(
        (i for i, v in enumerate(values) if v < 0), key=lambda i: (values[i], names[i])
    )
    base = sum(values)
    result = {}
    for k in KS:
        worst = positives[:k]
        best = negatives[:k]
        result[str(k)] = {
            "minimum_expected_usd": base - sum(values[i] for i in worst),
            "maximum_expected_usd": base - sum(values[i] for i in best),
            "worst_canceled_ids": [names[i] for i in worst],
            "best_canceled_ids": [names[i] for i in best],
        }
    safe = [
        k
        for k in range(len(names) + 1)
        if base - sum(values[i] for i in positives[:k]) > 0
    ]
    first_unsafe = next(
        (
            k
            for k in range(len(names) + 1)
            if base - sum(values[i] for i in positives[:k]) <= 0
        ),
        None,
    )
    return {
        "base_expected_usd": base,
        "by_k": result,
        "critical_k_nonpositive": first_unsafe,
        "maximum_guaranteed_positive_k": max(safe) if safe else None,
        "maximum_guaranteed_positive_share": max(safe) / len(names) if safe else None,
        "eligible_names": len(names),
    }


def pathwise_bounds(delta, k):
    n = delta.shape[1]
    k = min(k, n)
    base = delta.sum(axis=1)
    if not k:
        return base, base
    upper = np.partition(delta, n - k, axis=1)[:, n - k :]
    lower = np.partition(delta, k - 1, axis=1)[:, :k]
    return base - np.maximum(upper, 0).sum(axis=1), base - np.minimum(lower, 0).sum(
        axis=1
    )


def describe(values):
    return {
        "mean_usd": float(np.mean(values)),
        "positive_fraction": float((values > 0).mean()),
        "zero_fraction": float((values == 0).mean()),
        "negative_fraction": float((values < 0).mean()),
        "quantiles_usd": {str(q): float(np.quantile(values, q)) for q in QUANTILES},
    }


def mc_interval(values):
    count = len(values)
    mean = float(values.mean())
    error = float(t.ppf(0.975, count - 1) * values.std(ddof=1) / np.sqrt(count))
    return {"mean_usd": mean, "mc95_usd": [mean - error, mean + error]}


def evaluate(source, history, names, actual_h, sample, prior):
    names, exposure, costs, eligible = position_vectors(source, names)
    horizons = sorted({actual_h, 252})
    expected = {}
    for h in horizons:
        gross = expected_gross(history, source["law"], h)[eligible]
        contributions = exposure * (gross - 1) - costs
        expected[h] = {
            "contributions": contributions,
            "bounds": subset_bounds(names, contributions),
        }
    count, chunk, blocks = (
        sample["paths"],
        sample["chunk_paths"],
        sample["blocks_per_path"],
    )
    seeds = range(sample["first_seed"], sample["last_seed"] + 1)
    assert (count, chunk, blocks, len(seeds)) == (16384, 256, 12, 64)
    outcomes = {
        h: {k: {"min": np.empty(count), "max": np.empty(count)} for k in KS}
        for h in horizons
    }
    fixed = {h: {k: np.empty(count) for k in KS} for h in horizons}
    p28_metrics = {
        (h, side): {"logs": np.empty(count), "losses": np.empty(count)}
        for h in horizons
        for side in p26.SIDES
    }
    digest = sha256()
    for offset, seed in enumerate(seeds):
        trajectory, starts = p19.GATE.replay.s06_paths.path_factors(
            history, source["law"], 21, blocks, chunk, seed
        )
        terminal, original = p26.p10.core.terminal_paths(
            source["law"], {"seed": seed, "paths": chunk, "blocks": blocks}
        )
        assert np.array_equal(starts, original)
        np.testing.assert_allclose(
            trajectory[:, -1, :] - 1, terminal, rtol=RTOL, atol=ATOL
        )
        digest.update(np.asarray(starts, dtype="<i8").tobytes())
        span = slice(offset * chunk, (offset + 1) * chunk)
        for h in horizons:
            paths = trajectory[:, h - 1, :] - 1
            delta = paths[:, eligible] * exposure - costs
            for k in KS:
                low, high = pathwise_bounds(delta, k)
                outcomes[h][k]["min"][span] = low
                outcomes[h][k]["max"][span] = high
                canceled = set(
                    expected[h]["bounds"]["by_k"][str(k)]["worst_canceled_ids"]
                )
                keep = np.array([name not in canceled for name in names])
                fixed[h][k][span] = delta[:, keep].sum(axis=1)
            for side in p26.SIDES:
                package = source["packages"]["all"][side]
                logs, losses, _, _ = p26.p10.fixed_path_metrics(
                    paths[:, package.columns], package.portfolio
                )
                p28_metrics[h, side]["logs"][span] = logs
                p28_metrics[h, side]["losses"][span] = losses
            reference = p28_metrics[h, "reference"]["logs"][span]
            candidate = p28_metrics[h, "group_first"]["logs"][span]
            from_log = (np.exp(candidate) - np.exp(reference)) * NAV_USD
            np.testing.assert_allclose(
                delta.sum(axis=1), from_log, rtol=RTOL, atol=1e-9
            )
    assert digest.hexdigest() == prior["holding"]["block_starts_le_i64_sha256"]
    results = {}
    for h in horizons:
        current = p28.summary(
            {side: p28_metrics[h, side]["logs"] for side in p26.SIDES},
            {side: p28_metrics[h, side]["losses"] for side in p26.SIDES},
        )
        existing = prior["holding"]["masks"]["all"][str(h)]
        for key in (
            "paired_mean_log_bps",
            "mc95_bps",
            "reference_es99",
            "candidate_es99",
            "es99_candidate_minus_reference",
        ):
            np.testing.assert_allclose(
                current[key], existing[key], rtol=RTOL, atol=ATOL
            )
        for key in ("wins", "ties", "losses"):
            assert current[key] == existing[key]
        analytic = expected[h]["bounds"]
        rows = {}
        for k in KS:
            pair = outcomes[h][k]
            mc = mc_interval(fixed[h][k])
            rows[str(k)] = {
                "pathwise_min": describe(pair["min"]),
                "pathwise_max": describe(pair["max"]),
                "fixed_worst_subset_mc": mc,
                "fixed_subset_mc_minus_exact_usd": mc["mean_usd"]
                - analytic["by_k"][str(k)]["minimum_expected_usd"],
            }
        results[str(h)] = {
            "fixed_subset_exact": analytic,
            "by_k": rows,
            "individual_expected_contributions_usd": dict(
                zip(names, map(float, expected[h]["contributions"]), strict=True)
            ),
            "p28_all_metrics_match": True,
        }
    return {
        "block_starts_le_i64_sha256": digest.hexdigest(),
        "eligible_names": len(names),
        "horizons": results,
    }


def run():
    protocol, protocol26, implementation = verify_inputs(require_implementation=True)
    prior = p19.second.checked_json(
        HERE.parent / "holding_horizon_bridge/result.json",
        protocol["inputs_sha256"]["holding_horizon_bridge/result.json"],
    )
    results = {}
    for day, state in protocol["states"].items():
        sample = protocol26["samples"][day]
        source, history, pairs, dates, names = recover(protocol26, day, sample)
        assert (
            sample["calendar"] == state["calendar"]
            and sample["source_result"] == state["source_result"]
        )
        prior26 = p19.second.checked_json(
            HERE.parent / "fresh_growth_validation/result.json",
            protocol["inputs_sha256"]["fresh_growth_validation/result.json"],
        )["dates"][day]
        assert (
            p26.p7.canonical_hash(names)
            == prior26["mask_definitions"]["all"]["ordered_ids_sha256"]
        )
        assert source["packet_sha256"] == prior26["ordered_packet_sha256"]
        assert source["masks"] == prior26["mask_definitions"]
        assert source["scenario"] == prior26["scenario"]
        assert source["reserves_usd"] == prior26["reserves_usd"]
        first, second = sorted(pairs)
        assert (
            str(first) == day
            and str(pairs[first]) == state["first_execution"]
            and str(second) == state["second_signal"]
            and str(pairs[second]) == state["second_execution"]
        )
        h = sum(pairs[first] < stamp <= second for stamp in dates)
        assert (
            h
            == state["expected_h"]
            == prior["dates"][day]["holding"]["actual_sessions"]
        )
        results[day] = evaluate(source, history, names, h, sample, prior["dates"][day])
        results[day]["native_ordered_ids_sha256"] = p26.p7.canonical_hash(names)
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "dates": results,
        "both_dates_one_cancellation_short_horizon_strictly_positive": all(
            results[day]["horizons"][str(state["expected_h"])]["fixed_subset_exact"][
                "by_k"
            ]["1"]["minimum_expected_usd"]
            > 0
            for day, state in protocol["states"].items()
        ),
        "scope": "Условные фиксированные заявки и общие отмены, построчная экстремизация не является вероятностью рыночных отказов",
    }


def self_test():
    names = ["a", "b", "c"]
    expected = np.array([3.0, 2.0, -1.0])
    bounds = subset_bounds(names, expected)
    assert bounds["by_k"]["1"]["minimum_expected_usd"] == 1
    assert bounds["by_k"]["2"]["minimum_expected_usd"] == -1
    assert (
        bounds["critical_k_nonpositive"] == 2
        and bounds["maximum_guaranteed_positive_share"] == 1 / 3
    )
    low, high = pathwise_bounds(expected[None, :], 2)
    assert low[0] == -1 and high[0] == 5
    history = np.exp(np.arange(50)[:, None] * 0.001)
    law = history[21:] / history[:-21] - 1
    np.testing.assert_allclose(
        expected_gross(history, law, 22), np.exp(0.022), rtol=RTOL, atol=ATOL
    )
    np.testing.assert_allclose(
        expected_gross(history, law, 252), np.exp(0.252), rtol=RTOL, atol=ATOL
    )
    print("synthetic: analytic horizon, cancellation extrema and critical k OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.preflight:
        protocol, _, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "states": sorted(protocol["states"]),
                    "implementation_sha256": implementation,
                }
            )
        )
        return
    with threadpool_limits(limits=1):
        result = run()
    body = (
        json.dumps(
            p19.settlement.plain(result), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()
    target = HERE / "result.json"
    if args.check:
        assert target.read_bytes() == body
    else:
        with target.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
