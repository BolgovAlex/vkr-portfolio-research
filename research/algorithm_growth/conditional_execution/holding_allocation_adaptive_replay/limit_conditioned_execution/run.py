"""Лимитное исполнение неизменных пакетов на общей условной траектории S06."""

import json
from argparse import ArgumentParser
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from .. import run as p19
from ..common_fill_robustness import run as p30
from ..fresh_growth_validation import run as p26
from ..holding_horizon_bridge import run as p28

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "c72ffb70a45faf7952139f0481b5b13b5d525a1befb66aba2cc40d1e48611e5e"
NAV = 100000
FEE = F(3, 10000)
RTOL, ATOL = 4e-12, 1e-12
SIDES = ("reference", "group_first")


def verify_inputs(*, require_implementation):
    path = HERE / "implementation.json"
    lock = path.read_bytes() if path.exists() else None
    if lock is None:
        assert not require_implementation
    else:
        files = json.loads(lock)
        assert set(files) == {"protocol.json", "run.py"}
        for name, digest in files.items():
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
    _, protocol26, _ = p30.verify_inputs(require_implementation=True)
    return protocol, protocol26, None if lock is None else sha256(lock).hexdigest()


def reconstruct(source, names, registered, signal):
    """Восстановить q, номинал и лимит, сверив заявки и точные позиции P26."""
    assert len(names) == len(set(names))
    count = len(names)
    positions = {key: i for i, key in enumerate(names)}
    lots = {side: [0] * count for side in SIDES}
    marks = [None] * count
    limits = [None] * count
    for side in SIDES:
        rows = registered["books"][side]["execution"][signal]["orders"]
        assert len({row["security_id"] for row in rows}) == len(rows)
        for row in rows:
            key = row["security_id"]
            q = D(row["lots"])
            limit = F(D(row["limit_usd"]))
            assert key in positions and q > 0 and q == int(q) and limit > 0
            i = positions[key]
            lots[side][i] = int(q)
            if limits[i] is not None:
                assert limits[i] == limit
            limits[i] = limit
        package = source["packages"]["all"][side]
        assert package.columns == [i for i, q in enumerate(lots[side]) if q]
        for i, (exposure, cost) in zip(
            package.columns, package.portfolio.exact_positions, strict=True
        ):
            q = lots[side][i]
            mark = exposure * NAV / q
            assert mark > 0
            if marks[i] is not None:
                assert marks[i] == mark
            marks[i] = mark
            assert cost * NAV == q * (limits[i] * (1 + FEE) - mark)
        marked = sum((lots[side][i] * marks[i] for i in package.columns), F(0))
        reserve = sum(
            (lots[side][i] * limits[i] * (1 + FEE) for i in package.columns), F(0)
        )
        assert marked == F(D(package.cash["marked_usd"]))
        assert reserve == F(D(package.cash["all_orders_initial_reserve_usd"]))
        assert reserve == F(D(package.cash["paid_usd"])) and 0 <= reserve <= NAV
    eligible = [
        i for i in range(count) if lots["reference"][i] or lots["group_first"][i]
    ]
    assert eligible
    assert all(marks[i] is not None and limits[i] is not None for i in eligible)
    return {
        "names": [names[i] for i in eligible],
        "eligible": np.array(eligible),
        "marks_exact": [marks[i] for i in eligible],
        "limits_exact": [limits[i] for i in eligible],
        "lots": {
            side: np.array([lots[side][i] for i in eligible], dtype=np.int64)
            for side in SIDES
        },
        "reserves_usd": {
            side: source["packages"]["all"][side].cash["all_orders_initial_reserve_usd"]
            for side in SIDES
        },
    }


def prefix_factors(history, law, steps):
    """Все возможные первые префиксы скорректированного блока S06."""
    assert 1 <= steps <= 21
    daily = np.diff(np.log(history), axis=0)
    indices = np.arange(len(law))[:, None] + np.arange(21)
    raw = daily[indices]
    correction = (np.log1p(law) - raw.sum(axis=1)) / 21
    return np.exp(raw[:, :steps, :].sum(axis=1) + steps * correction)


def first_block_masks(history, law, marks_exact, limits_exact):
    """На границе сравнить конечные двоичные входы точно, без корня."""
    first = prefix_factors(history, law, 1)
    thresholds = np.array(
        [
            float(limit / mark)
            for mark, limit in zip(marks_exact, limits_exact, strict=True)
        ],
        dtype=np.float64,
    )
    distance = np.abs(first - thresholds[None, :])
    approximate = first <= thresholds[None, :]
    accepted = approximate.copy()
    near = np.argwhere(distance <= 1e-12)
    equal = 0
    for row, column in near:
        p0 = F(float(history[row, column]))
        p1 = F(float(history[row + 1, column]))
        p21 = F(float(history[row + 21, column]))
        growth = F(1) + F(float(law[row, column]))
        lhs = (p1 / p0) ** 21 * growth * p0 / p21
        rhs = (limits_exact[column] / marks_exact[column]) ** 21
        accepted[row, column] = lhs <= rhs
        equal += int(lhs == rhs)
    return (
        first,
        thresholds,
        accepted,
        {
            "rule": "float64 G1 and rounded exact limit/mark; within 1e-12 exact rational comparison of input binary values, equality fills",
            "boundary_tolerance": 1e-12,
            "min_absolute_g1_threshold_distance": float(distance.min()),
            "start_instrument_pairs": int(distance.size),
            "pairs_within_tolerance": len(near),
            "exact_equal_pairs": equal,
            "float_decisions_changed_by_exact_comparison": int(
                np.count_nonzero(accepted != approximate)
            ),
        },
    )


def exact_expectation(
    history, law, horizon, marks, limits, lots, *, first=None, fill_mask=None
):
    """Интегрировать точный лимит и конечный доход по всем стартам блоков."""
    total = horizon + 1
    assert 1 < total < 42
    if first is None:
        first = prefix_factors(history, law, 1)
    if total <= 21:
        terminal = prefix_factors(history, law, total)
    else:
        terminal = (1 + law) * prefix_factors(history, law, total - 21).mean(axis=0)
    allowed = first <= (limits / marks)[None, :] if fill_mask is None else fill_mask
    gated_unit = (allowed * (terminal - first * (1 + float(FEE)))).mean(axis=0) * marks
    forced_unit = (terminal - first * (1 + float(FEE))).mean(axis=0) * marks
    return {
        "gated_unit_usd": gated_unit,
        "forced_unit_usd": forced_unit,
        "fill_probability_by_name": allowed.mean(axis=0),
        "expected_profit_usd": {side: float(lots[side] @ gated_unit) for side in SIDES},
        "forced_profit_usd": {side: float(lots[side] @ forced_unit) for side in SIDES},
    }


def outcomes(first, terminal, marks, limits, lots, *, fill_mask=None):
    allowed = first <= (limits / marks)[None, :] if fill_mask is None else fill_mask
    fill_price = first * marks
    terminal_price = terminal * marks
    unit = terminal_price - fill_price * (1 + float(FEE))
    gated = {side: (allowed * unit) @ lots[side] for side in SIDES}
    forced = {side: unit @ lots[side] for side in SIDES}
    paid = {
        side: (allowed * fill_price * (1 + float(FEE))) @ lots[side] for side in SIDES
    }
    return allowed, gated, forced, paid


def mc_compare(samples, exact):
    result = p30.mc_interval(samples)
    result["exact_expectation_usd"] = float(exact)
    result["mc_minus_exact_usd"] = result["mean_usd"] - float(exact)
    result["exact_in_mc95"] = result["mc95_usd"][0] <= exact <= result["mc95_usd"][1]
    return result


def evaluate(source, history, vectors, horizon, sample, previous):
    eligible = vectors["eligible"]
    marks = np.array([float(value) for value in vectors["marks_exact"]])
    limits = np.array([float(value) for value in vectors["limits_exact"]])
    law = source["law"]
    first_all, thresholds, start_masks, boundary = first_block_masks(
        history[:, eligible],
        law[:, eligible],
        vectors["marks_exact"],
        vectors["limits_exact"],
    )
    exact = exact_expectation(
        history[:, eligible],
        law[:, eligible],
        horizon,
        marks,
        limits,
        vectors["lots"],
        first=first_all,
        fill_mask=start_masks,
    )
    count, chunk, blocks = (
        sample["paths"],
        sample["chunk_paths"],
        sample["blocks_per_path"],
    )
    seeds = range(sample["first_seed"], sample["last_seed"] + 1)
    assert (count, chunk, blocks, len(seeds)) == (16384, 256, 12, 64)
    arrays = {
        key: {side: np.empty(count) for side in SIDES} for key in ("gated", "forced")
    }
    refused = np.zeros((count, len(eligible)), dtype=bool)
    max_paid = {side: 0.0 for side in SIDES}
    p28_metrics = {
        (h, side): {"logs": np.empty(count), "losses": np.empty(count)}
        for h in (horizon, 252)
        for side in SIDES
    }
    digest = sha256()
    for offset, seed in enumerate(seeds):
        trajectory, starts = p19.GATE.replay.s06_paths.path_factors(
            history, law, 21, blocks, chunk, seed
        )
        terminal, original = p26.p10.core.terminal_paths(
            law, {"seed": seed, "paths": chunk, "blocks": blocks}
        )
        assert np.array_equal(starts, original)
        np.testing.assert_allclose(
            trajectory[:, -1, :] - 1, terminal, rtol=RTOL, atol=ATOL
        )
        digest.update(np.asarray(starts, dtype="<i8").tobytes())
        segment = slice(offset * chunk, (offset + 1) * chunk)
        first = trajectory[:, 0, eligible]
        last = trajectory[:, horizon, eligible]
        indexed_mask = start_masks[starts[:, 0], :]
        indexed_first = first_all[starts[:, 0], :]
        np.testing.assert_allclose(first, indexed_first, rtol=RTOL, atol=ATOL)
        far = np.abs(indexed_first - thresholds[None, :]) > 1e-12
        assert np.array_equal((first <= thresholds[None, :])[far], indexed_mask[far])
        allowed, gated, forced, paid = outcomes(
            first, last, marks, limits, vectors["lots"], fill_mask=indexed_mask
        )
        assert np.array_equal(allowed, start_masks[starts[:, 0], :])
        refused[segment] = ~allowed
        for side in SIDES:
            arrays["gated"][side][segment] = gated[side]
            arrays["forced"][side][segment] = forced[side]
            reserve = float(D(vectors["reserves_usd"][side]))
            assert np.max(paid[side]) <= reserve + 1e-9 and reserve <= NAV
            max_paid[side] = max(max_paid[side], float(np.max(paid[side])))
        for h in (horizon, 252):
            paths = trajectory[:, h - 1, :] - 1
            for side in SIDES:
                package = source["packages"]["all"][side]
                logs, losses, _, _ = p26.p10.fixed_path_metrics(
                    paths[:, package.columns], package.portfolio
                )
                p28_metrics[h, side]["logs"][segment] = logs
                p28_metrics[h, side]["losses"][segment] = losses
    assert digest.hexdigest() == previous["holding"]["block_starts_le_i64_sha256"]
    for h in (horizon, 252):
        current = p28.summary(
            {side: p28_metrics[h, side]["logs"] for side in SIDES},
            {side: p28_metrics[h, side]["losses"] for side in SIDES},
        )
        prior = previous["holding"]["masks"]["all"][str(h)]
        for key in (
            "paired_mean_log_bps",
            "mc95_bps",
            "reference_es99",
            "candidate_es99",
            "es99_candidate_minus_reference",
        ):
            np.testing.assert_allclose(current[key], prior[key], rtol=RTOL, atol=ATOL)
        for key in ("wins", "ties", "losses"):
            assert current[key] == prior[key]
    exact_delta = (
        exact["expected_profit_usd"]["group_first"]
        - exact["expected_profit_usd"]["reference"]
    )
    forced_delta = (
        exact["forced_profit_usd"]["group_first"]
        - exact["forced_profit_usd"]["reference"]
    )
    paired = arrays["gated"]["group_first"] - arrays["gated"]["reference"]
    forced_paired = arrays["forced"]["group_first"] - arrays["forced"]["reference"]
    rates = {}
    for side in SIDES:
        selected = vectors["lots"][side] > 0
        per_path = refused[:, selected].mean(axis=1)
        exact_rate = float((1 - exact["fill_probability_by_name"])[selected].mean())
        rates[side] = {
            "modeled_mean_canceled_name_share": {
                key.replace("_usd", "_fraction"): value
                for key, value in mc_compare(per_path, exact_rate).items()
            },
            "all_orders_reserved_usd": vectors["reserves_usd"][side],
            "maximum_simulated_spend_usd": max_paid[side],
            "cash_overdraft_paths": 0,
        }
    return {
        "holding_sessions_after_execution": horizon,
        "simulation_steps_from_signal": horizon + 1,
        "block_starts_le_i64_sha256": digest.hexdigest(),
        "p28_short_and_252_reconciled": True,
        "eligible_names": len(eligible),
        "limit_boundary": {**boundary, "mc_mask_uses_first_block_index": True},
        "actual_limit_gated": {
            "by_side": {
                side: {
                    **mc_compare(
                        arrays["gated"][side], exact["expected_profit_usd"][side]
                    ),
                    "expected_terminal_nav_usd": NAV
                    + exact["expected_profit_usd"][side],
                }
                for side in SIDES
            },
            "candidate_minus_reference": mc_compare(paired, exact_delta),
        },
        "forced_all_at_same_close_diagnostic": {
            "by_side": {
                side: mc_compare(
                    arrays["forced"][side], exact["forced_profit_usd"][side]
                )
                for side in SIDES
            },
            "candidate_minus_reference": mc_compare(forced_paired, forced_delta),
            "limit_gating_minus_forced_delta": mc_compare(
                paired - forced_paired, exact_delta - forced_delta
            ),
        },
        "modeled_cancellation": {
            "by_side": rates,
            "by_name": {
                key: {
                    "exact_refusal_probability": float(1 - prob),
                    "sample_refusal_probability": float(refused[:, i].mean()),
                }
                for i, (key, prob) in enumerate(
                    zip(
                        vectors["names"], exact["fill_probability_by_name"], strict=True
                    )
                )
            },
        },
        "difference_contributions_exact_usd": dict(
            zip(
                vectors["names"],
                map(
                    float,
                    exact["gated_unit_usd"]
                    * (vectors["lots"]["group_first"] - vectors["lots"]["reference"]),
                ),
                strict=True,
            )
        ),
    }


def run():
    protocol, protocol26, implementation = verify_inputs(require_implementation=True)
    previous = p19.second.checked_json(
        HERE.parent / "holding_horizon_bridge/result.json",
        protocol["inputs_sha256"]["holding_horizon_bridge/result.json"],
    )
    prior26 = p19.second.checked_json(
        HERE.parent / "fresh_growth_validation/result.json",
        protocol["inputs_sha256"]["fresh_growth_validation/result.json"],
    )
    results = {}
    for day, state in protocol["states"].items():
        sample = protocol26["samples"][day]
        source, history, pairs, dates, names = p30.recover(protocol26, day, sample)
        past = prior26["dates"][day]
        assert (
            p26.p7.canonical_hash(names)
            == past["mask_definitions"]["all"]["ordered_ids_sha256"]
        )
        assert source["packet_sha256"] == past["ordered_packet_sha256"]
        assert (
            source["masks"] == past["mask_definitions"]
            and source["scenario"] == past["scenario"]
            and source["reserves_usd"] == past["reserves_usd"]
        )
        first, second = sorted(pairs)
        assert (
            str(first) == day
            and str(pairs[first]) == state["first_execution"]
            and str(second) == state["second_signal"]
        )
        h = sum(pairs[first] < stamp <= second for stamp in dates)
        assert (
            h
            == state["expected_h"]
            == previous["dates"][day]["holding"]["actual_sessions"]
        )
        registered = p19.second.checked_json(
            HERE.parent / sample["source_result"],
            protocol["inputs_sha256"][sample["source_result"]],
        )
        vectors = reconstruct(source, names, registered, day)
        results[day] = evaluate(
            source, history, vectors, h, sample, previous["dates"][day]
        )
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "dates": results,
        "both_dates_strict_positive_expected_limit_gated_delta": all(
            row["actual_limit_gated"]["candidate_minus_reference"][
                "exact_expectation_usd"
            ]
            > 0
            for row in results.values()
        ),
        "scope": "Моделируемое исполнение по одной условной котировке и лимиту, не вероятность реального исполнения и не рыночное подтверждение",
    }


def self_test():
    history = np.exp(np.arange(50)[:, None] * 0.001)
    law = history[21:] / history[:-21] - 1
    lots = {"reference": np.array([1]), "group_first": np.array([2])}
    marks, limits = np.array([100.0]), np.array([100 * np.exp(0.001)])
    first = prefix_factors(history, law, 1)
    # Равенство лимиту должно исполняться в обоих пакетах
    threshold = np.array([[1.05]])
    allowed, gated, forced, paid = outcomes(
        threshold, np.array([[1.1]]), np.array([100.0]), np.array([105.0]), lots
    )
    assert allowed[0, 0] and gated["reference"][0] == forced["reference"][0]
    assert paid["reference"][0] <= 105 * (1 + float(FEE)) + 1e-12
    allowed, gated, _, paid = outcomes(
        np.array([[1.051]]),
        np.array([[1.1]]),
        np.array([100.0]),
        np.array([105.0]),
        lots,
    )
    assert not allowed[0, 0] and gated["reference"][0] == paid["reference"][0] == 0
    limits = np.array([200.0])
    for h in (19, 22):
        exact = exact_expectation(history, law, h, marks, limits, lots)
        expected = 100 * (np.exp((h + 1) * 0.001) - np.exp(0.001) * (1 + float(FEE)))
        np.testing.assert_allclose(
            exact["gated_unit_usd"], [expected], rtol=RTOL, atol=ATOL
        )
    same = {"reference": np.array([2]), "group_first": np.array([2])}
    ok, gated, forced, _ = outcomes(
        np.array([[1.0], [1.04]]),
        np.array([[1.1], [0.9]]),
        np.array([100.0]),
        np.array([105.0]),
        same,
    )
    assert ok.all()
    np.testing.assert_array_equal(gated["reference"], gated["group_first"])
    np.testing.assert_array_equal(gated["reference"], forced["reference"])
    variable = np.exp(np.cumsum(np.sin(np.arange(50) * 0.4) * 0.01))[:, None]
    variable_law = variable[21:] / variable[:-21] - 1
    firsts = prefix_factors(variable, variable_law, 1)[:, 0]
    g21 = (1 + variable_law)[:, 0]
    g2 = prefix_factors(variable, variable_law, 2)[:, 0]
    threshold = 1.001
    integrated = np.array(
        [
            100 * ((a * b - x * (1 + float(FEE))) if x <= threshold else 0)
            for x, a in zip(firsts, g21, strict=True)
            for b in g2
        ]
    ).mean()
    analytic = exact_expectation(
        variable, variable_law, 22, np.array([100.0]), np.array([100.1]), lots
    )
    np.testing.assert_allclose(
        analytic["gated_unit_usd"], [integrated], rtol=RTOL, atol=ATOL
    )
    exact_marks = [F(100)] * 3
    exact_limits = [F(100), F(100) - F(1, 10**13), F(100) + F(1, 10**13)]
    boundary_history = np.ones((24, 3), dtype=np.float64)
    boundary_law = np.zeros((3, 3), dtype=np.float64)
    gross, _, mask, report = first_block_masks(
        boundary_history, boundary_law, exact_marks, exact_limits
    )
    assert report["pairs_within_tolerance"] == 9 and report["exact_equal_pairs"] == 3
    np.testing.assert_array_equal(mask, np.tile([True, False, True], (3, 1)))
    sampled = np.array([2, 0, 2, 1])
    same_lots = {"reference": np.ones(3), "group_first": np.ones(3)}
    used, _, _, _ = outcomes(
        gross[sampled],
        gross[sampled],
        np.full(3, 100.0),
        np.array([float(x) for x in exact_limits]),
        same_lots,
        fill_mask=mask[sampled],
    )
    np.testing.assert_array_equal(used, mask[sampled])
    assert np.isfinite(first).all()
    print(
        "synthetic: equality fill, common quote, cancellation, reserve and one/two block exact expectation OK"
    )


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    mode.add_argument("--self-test", action="store_true")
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
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == body
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
