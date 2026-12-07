"""Independent finite-law limit execution, two-step expectations and paired MC."""

import argparse
import json
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
SIDES = ("reference", "group_first")


def prefix(history, law, r):
    logs = np.log(history)
    ix = np.arange(len(law))
    return np.exp(
        logs[ix + r]
        - logs[ix]
        + (r / 21) * (np.log1p(law) - (logs[ix + 21] - logs[ix]))
    )


def blocks(history, law, starts, h):
    k, r = divmod(h, 21)
    loglaw = np.log1p(law)
    accum = (
        np.sum(loglaw[starts[:, :k]], axis=1)
        if k
        else np.zeros((len(starts), law.shape[1]))
    )
    if r:
        hist = np.log(history)
        ix = starts[:, k]
        accum += (
            hist[ix + r] - hist[ix] + r / 21 * (loglaw[ix] - (hist[ix + 21] - hist[ix]))
        )
    return np.exp(accum)


def limit_table(history, law, marks, limits):
    first = prefix(history, law, 1)
    threshold = np.array([float(l / m) for l, m in zip(limits, marks, strict=True)])
    distance = np.abs(first - threshold)
    mask = first <= threshold
    approximate = mask.copy()
    equal = 0
    for r, c in np.argwhere(distance <= 1e-12):
        p0, p1, p21 = (F(float(history[r + x, c])) for x in (0, 1, 21))
        lhs = (p1 / p0) ** 21 * (1 + F(float(law[r, c]))) * p0 / p21
        rhs = (limits[c] / marks[c]) ** 21
        mask[r, c] = lhs <= rhs
        equal += int(lhs == rhs)
    return (
        first,
        mask,
        {
            "min_gap": float(distance.min()),
            "pairs": distance.size,
            "near": int((distance <= 1e-12).sum()),
            "equal": equal,
            "changed": int((mask != approximate).sum()),
        },
    )


def direct_expectation(history, law, h, marks, limits, lots):
    first, mask, info = limit_table(history, law, marks, limits)
    terminal = (
        prefix(history, law, h + 1)
        if h + 1 <= 21
        else (1 + law) * prefix(history, law, h + 1 - 21).mean(axis=0)
    )
    # Explicitly sum every pair of block starts for the crossed-block horizon
    if h + 1 > 21:
        second = prefix(history, law, h + 1 - 21)
        terminal = np.column_stack(
            [
                ((1 + law[:, c])[:, None] * second[None, :, c]).mean(axis=1)
                for c in range(law.shape[1])
            ]
        )
    m = np.array([float(x) for x in marks])
    profit = (terminal - first * (1 + 0.0003)) * m
    gated = mask * profit
    return (
        first,
        mask,
        info,
        terminal,
        {side: float(np.sum(gated * lots[side][None, :]) / len(law)) for side in SIDES},
        {
            side: float(np.sum(profit * lots[side][None, :]) / len(law))
            for side in SIDES
        },
        gated.mean(axis=0),
        mask.mean(axis=0),
    )


def stats(values):
    n = len(values)
    mean = float(values.mean())
    margin = float(t.ppf(0.975, n - 1) * values.std(ddof=1) / np.sqrt(n))
    return mean, [mean - margin, mean + margin]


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
    protocol = json.loads(proto_raw)
    assert (
        sha256(proto_raw).hexdigest()
        == "c72ffb70a45faf7952139f0481b5b13b5d525a1befb66aba2cc40d1e48611e5e"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "e1c6d9da0824c3c915e30fdc869a81f1e1f4a0490ff3cbb0f54e8a468b8f71ac"
    )
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"]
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
        "protocol_sha256": result["protocol_sha256"],
        "dates": {},
        "scope": "conditional one-close model and frozen packages, not observed volume or market execution probability",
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
                source, history, pairs, dates = loader.signal_source(p26, day, sample)
            assert len(captured) == 1
            names = [r[0] for r in sorted(captured[0])]
            assert len(names) == history.shape[1] == source["law"].shape[1]
            archived = json.loads((HERE.parent / state["source_result"]).read_bytes())
            by_side = {}
            marks = {}
            limits = {}
            for side in SIDES:
                book = archived["books"][side]
                decision = book["decisions"][day]
                assert (
                    not decision["signal_positions"]
                    and D(decision["signal_nav_usd"]) == D(100000)
                    and D(decision["settled_cash_on_signal_usd"]) == D(100000)
                )
                lots = {}
                for row in book["execution"][day]["orders"]:
                    k = row["security_id"]
                    q = int(D(row["lots"]))
                    mark = F(D(decision["signal_marks_usd"][k]))
                    limit = F(D(row["limit_usd"]))
                    assert q > 0 and k in names
                    if k in marks:
                        assert marks[k] == mark and limits[k] == limit
                    marks[k] = mark
                    limits[k] = limit
                    lots[k] = q
                reserve = sum(
                    (F(q) * limits[k] * F(10003, 10000) for k, q in lots.items()), F(0)
                )
                assert reserve == F(D(decision["policy_limit_reserve_usd"])) <= 100000
                assert reserve == F(
                    D(
                        source["packages"]["all"][side].cash[
                            "all_orders_initial_reserve_usd"
                        ]
                    )
                )
                marked = sum((F(q) * marks[k] for k, q in lots.items()), F(0))
                assert marked == F(
                    D(source["packages"]["all"][side].cash["marked_usd"])
                )
                by_side[side] = lots
            eligible = [i for i, k in enumerate(names) if k in marks]
            ids = [names[i] for i in eligible]
            m = [marks[k] for k in ids]
            lim = [limits[k] for k in ids]
            law = source["law"][:, eligible]
            hist = history[:, eligible]
            lots = {
                side: np.array([by_side[side].get(k, 0) for k in ids]) for side in SIDES
            }
            h = state["expected_h"]
            assert sum(pairs[min(pairs)] < d <= max(pairs) for d in dates) == h
            first, mask, meta, _terminal, gated, forced, unit, prob = (
                direct_expectation(hist, law, h, m, lim, lots)
            )
            actual = result["dates"][day]
            assert (
                actual["eligible_names"] == len(ids)
                and actual["holding_sessions_after_execution"] == h
            )
            boundary = actual["limit_boundary"]
            assert (
                abs(meta["min_gap"] - boundary["min_absolute_g1_threshold_distance"])
                < 1e-12
            )
            assert (
                meta["pairs"],
                meta["near"],
                meta["equal"],
                meta["changed"],
            ) == tuple(
                boundary[k]
                for k in (
                    "start_instrument_pairs",
                    "pairs_within_tolerance",
                    "exact_equal_pairs",
                    "float_decisions_changed_by_exact_comparison",
                )
            )
            for side in SIDES:
                assert (
                    abs(
                        gated[side]
                        - actual["actual_limit_gated"]["by_side"][side][
                            "exact_expectation_usd"
                        ]
                    )
                    < 1e-8
                )
                assert (
                    abs(
                        forced[side]
                        - actual["forced_all_at_same_close_diagnostic"]["by_side"][
                            side
                        ]["exact_expectation_usd"]
                    )
                    < 1e-8
                )
            exact = gated["group_first"] - gated["reference"]
            forced_delta = forced["group_first"] - forced["reference"]
            assert (
                abs(
                    exact
                    - actual["actual_limit_gated"]["candidate_minus_reference"][
                        "exact_expectation_usd"
                    ]
                )
                < 1e-8
            )
            assert (
                abs(
                    forced_delta
                    - actual["forced_all_at_same_close_diagnostic"][
                        "candidate_minus_reference"
                    ]["exact_expectation_usd"]
                )
                < 1e-8
            )
            assert (
                abs(
                    (exact - forced_delta)
                    - actual["forced_all_at_same_close_diagnostic"][
                        "limit_gating_minus_forced_delta"
                    ]["exact_expectation_usd"]
                )
                < 1e-8
            )
            for i, k in enumerate(ids):
                assert (
                    abs(
                        unit[i] * (lots["group_first"][i] - lots["reference"][i])
                        - actual["difference_contributions_exact_usd"][k]
                    )
                    < 1e-8
                )
            arrays = {
                mode: {side: [] for side in SIDES} for mode in ("gated", "forced")
            }
            refused = []
            digest = sha256()
            max_paid = {side: 0.0 for side in SIDES}
            mfloat = np.array([float(x) for x in m])
            np.array([float(x) for x in lim])
            for seed in range(sample["first_seed"], sample["last_seed"] + 1):
                starts = np.random.default_rng(seed).integers(
                    0, len(law), (sample["chunk_paths"], 12)
                )
                digest.update(np.asarray(starts, dtype="<i8").tobytes())
                first_path = first[starts[:, 0]]
                last = blocks(hist, law, starts, h + 1)
                allowed = mask[starts[:, 0]]
                refused.extend((~allowed).tolist())
                perunit = mfloat * (last - first_path * 1.0003)
                for side in SIDES:
                    arrays["gated"][side].extend(
                        ((allowed * perunit) @ lots[side]).tolist()
                    )
                    arrays["forced"][side].extend((perunit @ lots[side]).tolist())
                    paid = (allowed * (first_path * mfloat * 1.0003)) @ lots[side]
                    max_paid[side] = max(max_paid[side], float(paid.max()))
                    assert (
                        float(paid.max())
                        <= float(
                            F(
                                D(
                                    source["packages"]["all"][side].cash[
                                        "all_orders_initial_reserve_usd"
                                    ]
                                )
                            )
                        )
                        + 1e-9
                    )
            assert (
                digest.hexdigest()
                == actual["block_starts_le_i64_sha256"]
                == p28["dates"][day]["holding"]["block_starts_le_i64_sha256"]
            )

            def verify_mc(record, values, analytic, unit_type="usd"):
                values = np.asarray(values)
                mean, ci = stats(values)
                mean_key = "mean_" + unit_type
                ci_key = "mc95_" + unit_type
                exact_key = "exact_expectation_" + unit_type
                difference_key = "mc_minus_exact_" + unit_type
                assert abs(mean - record[mean_key]) < 1e-8 and all(
                    abs(x - y) < 1e-8 for x, y in zip(ci, record[ci_key], strict=True)
                )
                assert (
                    abs(analytic - record[exact_key]) < 1e-8
                    and abs((mean - analytic) - record[difference_key]) < 1e-8
                )
                assert (ci[0] <= analytic <= ci[1]) == record["exact_in_mc95"]

            for mode, label, ex in [
                ("gated", "actual_limit_gated", gated),
                ("forced", "forced_all_at_same_close_diagnostic", forced),
            ]:
                for side in SIDES:
                    verify_mc(
                        actual[label]["by_side"][side], arrays[mode][side], ex[side]
                    )
                delta = np.array(arrays[mode]["group_first"]) - np.array(
                    arrays[mode]["reference"]
                )
                verify_mc(
                    actual[label]["candidate_minus_reference"],
                    delta,
                    ex["group_first"] - ex["reference"],
                )
            dg = np.array(arrays["gated"]["group_first"]) - np.array(
                arrays["gated"]["reference"]
            )
            df = np.array(arrays["forced"]["group_first"]) - np.array(
                arrays["forced"]["reference"]
            )
            verify_mc(
                actual["forced_all_at_same_close_diagnostic"][
                    "limit_gating_minus_forced_delta"
                ],
                dg - df,
                exact - forced_delta,
            )
            refusals = np.asarray(refused)
            rates = {}
            for side in SIDES:
                selected = lots[side] > 0
                rate = refusals[:, selected].mean(axis=1)
                analytic = float((1 - prob)[selected].mean())
                record = actual["modeled_cancellation"]["by_side"][side]
                verify_mc(
                    record["modeled_mean_canceled_name_share"],
                    rate,
                    analytic,
                    "fraction",
                )
                assert (
                    abs(max_paid[side] - record["maximum_simulated_spend_usd"]) < 1e-8
                    and record["cash_overdraft_paths"] == 0
                )
                rates[side] = {"exact": analytic, "sample": float(rate.mean())}
            for i, k in enumerate(ids):
                r = actual["modeled_cancellation"]["by_name"][k]
                assert (
                    abs((1 - prob[i]) - r["exact_refusal_probability"]) < 1e-12
                    and abs(refusals[:, i].mean() - r["sample_refusal_probability"])
                    < 1e-12
                )
            out["dates"][day] = {
                "holding_sessions": h,
                "eligible": len(ids),
                "index_sha256": digest.hexdigest(),
                "exact_gated_delta_usd": exact,
                "exact_forced_delta_usd": forced_delta,
                "gating_effect_usd": exact - forced_delta,
                "paired_mc_mean_usd": float(dg.mean()),
                "cancellation_share": rates,
                "boundary": meta,
            }
        assert result["both_dates_strict_positive_expected_limit_gated_delta"] == all(
            x["exact_gated_delta_usd"] > 0 for x in out["dates"].values()
        )
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P34 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    history = np.exp(np.arange(50, dtype=float)[:, None] * 0.001)
    law = history[21:] / history[:-21] - 1
    for h in (19, 22):
        _, mask, _, _, gated, _, _, _ = direct_expectation(
            history,
            law,
            h,
            [F(100)],
            [F(200)],
            {"reference": np.array([1]), "group_first": np.array([2])},
        )
        assert (
            mask.all()
            and abs(
                gated["reference"]
                - 100 * (np.exp((h + 1) * 0.001) - np.exp(0.001) * 1.0003)
            )
            < 1e-11
        )
    h = np.ones((24, 3))
    l = np.zeros((3, 3))
    _, mask, meta = limit_table(
        h, l, [F(100)] * 3, [F(100), F(100) - F(1, 10**13), F(100) + F(1, 10**13)]
    )
    assert (
        np.array_equal(mask, np.tile([True, False, True], (3, 1)))
        and meta["equal"] == 3
    )
    print("synthetic limit equality and one/two block expectations passed")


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
