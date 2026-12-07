"""Independent block-prefix horizon arithmetic and exact cash checkpoint bridge."""

import argparse
import json
import math
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
PROTOCOL = "f03ab23b935b1aad2eef359e22e6dd60885e6e4a6af6ebc4bdf9b6d4b40dbd0a"
FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)
MASKS = ("small_capacity", "large_capacity", "all")
SIDES = ("reference", "group_first")


def horizon(history, law, starts, h):
    k, r = divmod(h, 21)
    log_target = np.log1p(law)
    aggregate = (
        np.sum(log_target[starts[:, :k]], axis=1)
        if k
        else np.zeros((len(starts), law.shape[1]))
    )
    if r:
        ix = starts[:, k]
        hist = np.log(history)
        historical_prefix = hist[ix + r] - hist[ix]
        historical_block = hist[ix + 21] - hist[ix]
        aggregate += historical_prefix + (r / 21) * (log_target[ix] - historical_block)
    return np.expm1(aggregate)


def es99(loss):
    ordered = np.sort(loss)
    n = len(ordered)
    mass = n * 0.01
    whole = int(mass)
    fraction = mass - whole
    return (
        math.fsum(
            [
                *(float(x) for x in ordered[n - whole :]),
                float(ordered[n - whole - 1]) * fraction,
            ]
        )
        / mass
    )


def outcome(paths, package):
    exact = package.portfolio.exact_positions
    exposure = np.array([float(x) for x, _ in exact])
    cost = float(sum((x for _, x in exact), F(0)))
    gains = paths[:, package.columns] @ exposure
    wealth = 1 - cost + gains
    assert np.isfinite(wealth).all() and (wealth > 0).all()
    return np.log(wealth), -gains / (1 - cost)


def summarize(ref, alt):
    paired = alt["log"] - ref["log"]
    n = len(paired)
    mean = float(paired.mean())
    margin = float(t.ppf(0.975, n - 1) * paired.std(ddof=1) / np.sqrt(n))
    er = es99(ref["loss"])
    ea = es99(alt["loss"])
    return {
        "paired_mean_log_bps": mean * 10000,
        "mc95_bps": [(mean - margin) * 10000, (mean + margin) * 10000],
        "wins": int((paired > 0).sum()),
        "ties": int((paired == 0).sum()),
        "losses": int((paired < 0).sum()),
        "reference_es99": er,
        "candidate_es99": ea,
        "es99_candidate_minus_reference": ea - er,
    }


def bridge(archived, state):
    points = {}
    labels = ("after_first_execution", "at_second_signal", "after_second_execution")
    dates = [state[x] for x in ("first_execution", "second_signal", "second_execution")]
    for label, day in zip(labels, dates, strict=True):
        a = archived["books"]["group_first"]["checkpoints"][day]
        b = archived["books"]["reference"]["checkpoints"][day]
        for book in (a, b):
            assert sum((D(book[k]) for k in FIELDS), D(0)) == D(book["nav_usd"])
        components = {k: D(a[k]) - D(b[k]) for k in FIELDS}
        nav = D(a["nav_usd"]) - D(b["nav_usd"])
        assert sum(components.values(), D(0)) == nav
        points[label] = {
            "date": day,
            "nav_delta_usd": str(nav),
            "component_deltas_usd": {k: str(v) for k, v in components.items()},
        }
    phases = {}
    for x, y in pairwise(labels):
        delta = D(points[y]["nav_delta_usd"]) - D(points[x]["nav_delta_usd"])
        components = {
            k: D(points[y]["component_deltas_usd"][k])
            - D(points[x]["component_deltas_usd"][k])
            for k in FIELDS
        }
        assert sum(components.values(), D(0)) == delta
        phases[x + "_to_" + y] = {
            "nav_delta_change_usd": str(delta),
            "component_changes_usd": {k: str(v) for k, v in components.items()},
        }
    return {"points": points, "phases": phases}


def archive_check(args):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.holding_horizon_bridge import (
        run as loader,
    )

    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    proto_raw = (HERE / "protocol.json").read_bytes()
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"] == PROTOCOL
    protocol = json.loads(proto_raw)
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "9867bf56b92296657a985a600fc57f664f14ade3da8de9a7b3c7fce9c0899d29"
    )
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    for path, digest in protocol["workspace_sha256"].items():
        assert sha256((p19.ROOT / path).read_bytes()).hexdigest() == digest
    p26raw = (HERE.parent / "fresh_growth_validation/protocol.json").read_bytes()
    p26 = json.loads(p26raw)
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": PROTOCOL,
        "dates": {},
        "scope": "shared conditional law, packages, and within-block interpolation; no candidate reoptimization or market inference",
    }
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        for day, state in protocol["states"].items():
            sample = p26["samples"][day]
            source, history, pairs, dates = loader.signal_source(p26, day, sample)
            assert result["dates"][day]["holding"]["fixed_costs"] == {
                tag: {side: source["packages"][tag][side].cash for side in SIDES}
                for tag in MASKS
            }
            for tag in MASKS:
                for side in SIDES:
                    pkg = source["packages"][tag][side]
                    marked = (
                        sum((m for m, _ in pkg.portfolio.exact_positions), F(0))
                        * 100000
                    )
                    cost = (
                        sum((c for _, c in pkg.portfolio.exact_positions), F(0))
                        * 100000
                    )
                    assert marked == F(pkg.cash["marked_usd"])
                    assert cost == F(pkg.cash["paid_usd"]) - marked
                    assert F(pkg.cash["postfill_nav_usd"]) == 100000 - cost
            first, second = sorted(pairs)
            h = sum(pairs[first] < d <= second for d in dates)
            assert (
                h == state["expected_h"]
                and str(pairs[first]) == state["first_execution"]
                and str(second) == state["second_signal"]
                and str(pairs[second]) == state["second_execution"]
            )
            horizons = sorted({h, 21, 252})
            n = sample["paths"]
            chunk = sample["chunk_paths"]
            assert (n, chunk, sample["blocks_per_path"]) == (16384, 256, 12)
            records = {
                (hz, tag, side): {"log": np.empty(n), "loss": np.empty(n)}
                for hz in horizons
                for tag in MASKS
                for side in SIDES
            }
            digest = sha256()
            seen = set()
            max_terminal = 0.0
            for i, seed in enumerate(
                range(sample["first_seed"], sample["last_seed"] + 1)
            ):
                starts = np.random.default_rng(seed).integers(
                    0, len(source["law"]), (chunk, 12)
                )
                keys = {tuple(int(x) for x in row) for row in starts}
                assert len(keys) == chunk and not keys & seen
                seen.update(keys)
                digest.update(np.asarray(starts, dtype="<i8").tobytes())
                direct = np.expm1(np.log1p(source["law"])[starts].sum(axis=1))
                actual252 = horizon(history, source["law"], starts, 252)
                np.testing.assert_allclose(actual252, direct, rtol=4e-12, atol=1e-12)
                np.testing.assert_allclose(
                    horizon(history, source["law"], starts, 21),
                    source["law"][starts[:, 0]],
                    rtol=4e-12,
                    atol=1e-12,
                )
                max_terminal = max(
                    max_terminal, float(np.max(np.abs(actual252 - direct)))
                )
                for hz in horizons:
                    paths = horizon(history, source["law"], starts, hz)
                    rows = slice(i * chunk, (i + 1) * chunk)
                    for tag in MASKS:
                        for side in SIDES:
                            log, loss = outcome(paths, source["packages"][tag][side])
                            records[hz, tag, side]["log"][rows] = log
                            records[hz, tag, side]["loss"][rows] = loss
            digest_hex = digest.hexdigest()
            expected = result["dates"][day]["holding"]
            assert digest_hex == expected["block_starts_le_i64_sha256"]
            assert (
                len(seen) == n
                and expected["actual_sessions"] == h
                and expected["horizons"] == horizons
            )
            metrics = {}
            count_diffs = {}
            for tag in MASKS:
                metrics[tag] = {}
                for hz in horizons:
                    own = summarize(
                        records[hz, tag, "reference"], records[hz, tag, "group_first"]
                    )
                    reference = expected["masks"][tag][str(hz)]
                    for key in (
                        "paired_mean_log_bps",
                        "reference_es99",
                        "candidate_es99",
                        "es99_candidate_minus_reference",
                    ):
                        assert abs(own[key] - reference[key]) < 1e-9, (
                            day,
                            tag,
                            hz,
                            key,
                            own[key],
                            reference[key],
                        )
                    assert all(
                        abs(a - b) < 1e-9
                        for a, b in zip(
                            own["mc95_bps"], reference["mc95_bps"], strict=True
                        )
                    )
                    differences = {
                        key: own[key] - reference[key]
                        for key in ("wins", "ties", "losses")
                    }
                    if any(differences.values()):
                        paired = (
                            records[hz, tag, "group_first"]["log"]
                            - records[hz, tag, "reference"]["log"]
                        )
                        ambiguous = int((np.abs(paired) < 1e-12).sum())
                        assert max(abs(x) for x in differences.values()) <= ambiguous
                        count_diffs[f"{tag}:{hz}"] = {
                            "differences": differences,
                            "near_zero": ambiguous,
                        }
                    metrics[tag][str(hz)] = own
            p26_expected = json.loads(
                (HERE.parent / "fresh_growth_validation/result.json").read_bytes()
            )["dates"][day]["fresh_evaluation"]["masks"]
            for tag in MASKS:
                for key in (
                    "paired_mean_log_bps",
                    "reference_es99",
                    "candidate_es99",
                    "es99_candidate_minus_reference",
                ):
                    assert abs(metrics[tag]["252"][key] - p26_expected[tag][key]) < 1e-9
                assert all(
                    abs(x - y) < 1e-9
                    for x, y in zip(
                        metrics[tag]["252"]["mc95_bps"],
                        p26_expected[tag]["mc95_bps"],
                        strict=True,
                    )
                )
            archived = json.loads((HERE.parent / state["source_result"]).read_bytes())
            actual_bridge = bridge(archived, state)
            saved = result["dates"][day]["accounting"]
            for label, point in actual_bridge["points"].items():
                stored = saved["points"][label]
                assert point["date"] == stored["date"] and D(
                    point["nav_delta_usd"]
                ) == D(stored["nav_delta_usd"])
                assert {k: D(v) for k, v in point["component_deltas_usd"].items()} == {
                    k: D(v) for k, v in stored["component_deltas_usd"].items()
                }
            for label, phase in actual_bridge["phases"].items():
                stored = saved["phases"][label]
                assert D(phase["nav_delta_change_usd"]) == D(
                    stored["nav_delta_change_usd"]
                )
                assert {k: D(v) for k, v in phase["component_changes_usd"].items()} == {
                    k: D(v) for k, v in stored["component_changes_usd"].items()
                }
            primary = metrics["all"][str(h)]
            passed = (
                primary["mc95_bps"][0] > 0
                and primary["es99_candidate_minus_reference"] <= 0
            )
            assert (
                passed
                == expected["actual_all_lower_mc95_positive_and_es99_nonincreasing"]
            )
            out["dates"][day] = {
                "actual_sessions": h,
                "index_sha256": digest_hex,
                "max_terminal_direct_difference": max_terminal,
                "masks": metrics,
                "primary_passed": passed,
                "count_differences": count_diffs,
                "accounting": actual_bridge,
            }
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P28 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    history = np.exp(np.arange(50, dtype=float)[:, None] * 0.01)
    law = np.array([[math.expm1(0.21)]])
    starts = np.zeros((2, 12), dtype=int)
    for h in (1, 19, 21, 22, 252):
        assert np.allclose(horizon(history, law, starts, h), math.expm1(0.01 * h))
    assert es99(np.arange(100, dtype=float)) == 99
    print("synthetic block prefix and ES passed")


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
