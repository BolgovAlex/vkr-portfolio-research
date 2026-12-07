"""Independent bounded vector enumeration and selection; no P21 search arithmetic."""

import argparse
import json
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
PROTOCOL = "e0bce40417b334a1b8705839d6188317469cdcc1c680305a5332cb542a56d23d"
TAGS = ("small_capacity", "large_capacity")


def vectors(prices, caps, target, limit):
    """Enumerate using suffix reachability sets, distinct from the author bitset."""
    suffix = [set() for _ in range(len(prices) + 1)]
    suffix[-1].add(0)
    for i in range(len(prices) - 1, -1, -1):
        suffix[i] = {
            v + q * prices[i]
            for v in suffix[i + 1]
            for q in range(caps[i] + 1)
            if v + q * prices[i] <= target
        }
    if target not in suffix[0]:
        return []
    out = []
    path = []

    def visit(i, remaining):
        if i == len(prices):
            out.append(tuple(path))
            if len(out) > limit:
                raise RuntimeError("group_vector_limit")
            return
        for q in range(min(caps[i], remaining // prices[i]) + 1):
            if remaining - q * prices[i] in suffix[i + 1]:
                path.append(q)
                visit(i + 1, remaining - q * prices[i])
                path.pop()

    visit(0, target)
    return out


def paired(change, wealth):
    end = wealth + change
    if not np.isfinite(end).all() or (end <= 0).any():
        return None
    ratio = change / wealth
    values = np.log(end) - np.log(wealth)
    close = np.abs(ratio) < 0.5
    values[close] = np.log1p(ratio[close])
    return float(values.mean())


def select(data, net, cov, settings):
    names = data["names"]
    marks = data["marks"]
    base = data["baseline"]
    caps = data["caps"]
    nav = data["nav"]
    groups = data["groups"]
    budgets = data["budgets"]
    limits = data["limits"]
    fee = data["fee"]
    passed = {}
    group_counts = {}
    cols_by_tag = {}
    for tag in TAGS:
        cols = sorted(groups[tag], key=lambda i: names[i])
        cols_by_tag[tag] = cols
        target = int(budgets[tag] * 100)
        if len(cols) > settings["max_group_names"]:
            return {"status": "group_name_limit"}
        if target > settings["max_group_target_cents"]:
            return {"status": "group_target_limit"}
        all_vectors = vectors(
            [int(marks[i] * 100) for i in cols],
            [caps[i] for i in cols],
            target,
            settings["max_group_vectors"],
        )
        arr = np.asarray(all_vectors, dtype=np.int64)
        assert arr.ndim == 2
        returns = net[:, cols]
        control = np.array([float(base[i] * marks[i] / nav) for i in cols])
        wealth = 1 + returns @ control
        assert np.isfinite(wealth).all() and (wealth > 0).all()
        good = []
        for start in range(0, len(arr), 256):
            part = arr[start : start + 256]
            changes = np.array(
                [
                    [
                        float(Fraction(int(q - base[i]) * marks[i]) / Fraction(nav))
                        for i, q in zip(cols, row, strict=True)
                    ]
                    for row in part
                ]
            )
            delta = changes @ returns.T
            for j, row in enumerate(part):
                gap = paired(delta[j], wealth)
                # Repeat in original order and standard matrix-vector arithmetic at the scalar boundary
                if gap is not None and abs(gap) <= settings["scalar_boundary"]:
                    gap = paired(returns @ changes[j], wealth)
                if gap is not None and gap >= 0:
                    good.append(tuple(int(q) for q in row))
        passed[tag] = np.array(good, dtype=np.int64)
        group_counts[tag] = {
            "enumerated": len(all_vectors),
            "design_pass": len(good),
            "design_failed": len(all_vectors) - len(good),
        }
    a, b = (passed[t] for t in TAGS)
    ai, bi = (cols_by_tag[t] for t in TAGS)
    total = len(a) * len(b)
    if total > settings["max_pairs"]:
        return {"status": "pair_limit", "groups": group_counts, "total_pairs": total}

    def weights(arr, cols):
        return np.array(
            [
                [
                    float(D(int(q)) * marks[i] / budgets["all"])
                    for i, q in zip(cols, row, strict=True)
                ]
                for row in arr
            ]
        )

    wa, wb = weights(a, ai), weights(b, bi)
    basew = np.array(
        [float(D(q) * m / budgets["all"]) for q, m in zip(base, marks, strict=True)]
    )
    bvar = float(basew @ cov @ basew)
    va = np.einsum("ij,ij->i", wa @ cov[np.ix_(ai, ai)], wa)
    vb = np.einsum("ij,ij->i", wb @ cov[np.ix_(bi, bi)], wb)
    cross = cov[np.ix_(ai, bi)] + cov[np.ix_(bi, ai)].T
    # Compute the control using the same decomposed expression as the frozen numerical contract
    ia = next(i for i, row in enumerate(a) if tuple(row) == tuple(base[k] for k in ai))
    ib = next(i for i, row in enumerate(b) if tuple(row) == tuple(base[k] for k in bi))
    bvar = float(va[ia] + vb[ib] + (wa[ia] @ cross) @ wb[ib])
    ranked = []
    for i in range(len(a)):
        variances = va[i] + vb + (wa[i] @ cross) @ wb.T
        for j in np.flatnonzero(
            np.isfinite(variances) & (variances < bvar - settings["min_variance_drop"])
        ):
            ranked.append((float(variances[j]), i, int(j)))
    ranked.sort()
    if not ranked:
        return {
            "status": "no_lower_variance_pair",
            "groups": group_counts,
            "total_pairs": total,
            "below_baseline": 0,
        }
    checked = 0
    rejected = {}
    checked_pairs = []
    for variance, i, j in ranked[: settings["max_ranked_checks"]]:
        lots = list(base)
        for k, q in zip(ai, a[i], strict=True):
            lots[k] = int(q)
        for k, q in zip(bi, b[j], strict=True):
            lots[k] = int(q)
        gaps = {}
        for tag in (*TAGS, "all"):
            cols = groups[tag]
            returns = net[:, cols]
            old = np.array([float(base[k] * marks[k] / nav) for k in cols])
            wealth = 1 + returns @ old
            diff = np.array(
                [
                    float(Fraction((lots[k] - base[k]) * marks[k]) / Fraction(nav))
                    for k in cols
                ]
            )
            gaps[tag] = paired(returns @ diff, wealth)
        checked += 1
        pair_row = {"i": i, "j": j, "variance": variance}
        checked_pairs.append(pair_row)
        if any(v is None or not np.isfinite(v) or v < 0 for v in gaps.values()):
            pair_row["reason"] = "design_growth"
            rejected["design_growth"] = rejected.get("design_growth", 0) + 1
            continue
        reserve = sum(
            (D(q) * lim * (1 + fee) for q, lim in zip(lots, limits, strict=True)), D(0)
        )
        if reserve > nav:
            pair_row["reason"] = "cash_reserve"
            rejected["cash_reserve"] = rejected.get("cash_reserve", 0) + 1
            continue
        pair_row["reason"] = "selected"
        return {
            "status": "distinct_package",
            "groups": group_counts,
            "total_pairs": total,
            "below_baseline": len(ranked),
            "checked": checked,
            "selected_lots": lots,
            "rejected": rejected,
            "checked_pairs": checked_pairs,
            "gaps": gaps,
            "variance": variance,
            "baseline_variance": bvar,
            "variance_drop": bvar - variance,
            "threshold_margin": bvar - variance - settings["min_variance_drop"],
            "minimum_growth_gap": min(gaps.values()),
            "cash_margin_usd": str(nav - reserve),
            "reserve": str(reserve),
            "next_variance": ranked[checked][0] if checked < len(ranked) else None,
        }
    return {
        "status": "candidate_check_limit"
        if len(ranked) > settings["max_ranked_checks"]
        else "no_admissible_lower_variance_pair",
        "groups": group_counts,
        "total_pairs": total,
        "below_baseline": len(ranked),
        "checked": checked,
        "rejected": rejected,
    }


def self_test():
    assert vectors([2, 3], [3, 2], 6, 100) == [(0, 2), (3, 0)]
    try:
        vectors([2, 3], [3, 2], 6, 1)
    except RuntimeError as error:
        assert str(error) == "group_vector_limit"
    else:
        raise AssertionError("guard")
    assert paired(np.array([0.0, 0.0]), np.array([1.0, 1.0])) == 0
    assert paired(np.array([-2.0]), np.array([1.0])) is None
    print("synthetic enumeration and guard passed")


def archive_check(args):
    # A pinned result is mandatory: this function is deliberately unreachable in --self-test
    result_raw = (HERE / "result.json").read_bytes()
    assert sha256(result_raw).hexdigest() == args.result_sha256
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "dc20ec5ee9c50ce79649ac4c82b0d9ff472873e541325fdd4a9eb7e4e466881c"
    )
    assert (
        sha256((HERE / "search.py").read_bytes()).hexdigest()
        == "857207e20a242d0329a515943c0bf3dfa741bb51a52296e3e07beb10e920cdcc"
    )
    protocol_raw = (HERE / "protocol.json").read_bytes()
    assert sha256(protocol_raw).hexdigest() == PROTOCOL
    protocol = json.loads(protocol_raw)
    result = json.loads(result_raw)
    assert result["protocol_sha256"] == PROTOCOL
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        policy,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_search import (
        run as frozen,
    )

    feasibility = json.loads((HERE.parent / "feasibility/result.json").read_bytes())
    assert (
        sha256((HERE.parent / "feasibility/result.json").read_bytes()).hexdigest()
        == protocol["inputs_sha256"]["feasibility/result.json"]
    )
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.multiple(
            p19.GATE,
            ORIGIN=__import__("datetime").date.fromisoformat(protocol["signal"]),
            independent_assess=p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        inputs, parameters, scenarios, _retries = frozen.signal_inputs(protocol)
        (
            _gate,
            context,
            _profile,
            _config,
            held,
            prices,
            nav,
            cash,
            fee,
            _band,
            _seed,
            native,
        ) = inputs
        assert scenarios == result["scenarios"] and cash == nav and not held
        names, _history, law, _fullcov, _, design, _ = context
        entries = {
            r["security_id"]: r
            for g in feasibility["groups"].values()
            for r in g["inputs"]
        }
        native_map = {k: (int(q), D(lim)) for k, q, lim in native[1] if q > 0}
        ids = sorted(native_map)
        assert set(ids) == set(entries)
        marks = [prices[k] for k in ids]
        limits = [native_map[k][1] for k in ids]
        original = [native_map[k][0] for k in ids]
        base = [entries[k]["baseline_lots"] for k in ids]
        maximum = max(q * p for q, p in zip(base, marks, strict=True))
        caps = [min(q, int(maximum // p)) for q, p in zip(original, marks, strict=True)]
        assert all(
            entries[k]["mark_cents"] == int(prices[k] * 100)
            and entries[k]["native_lots"] == native_map[k][0]
            and entries[k]["cap_lots"] == caps[i]
            for i, k in enumerate(ids)
        )
        rank = sorted(range(len(ids)), key=lambda i: (marks[i] * original[i], ids[i]))
        half = len(rank) // 2
        groups = {
            TAGS[0]: rank[:half],
            TAGS[1]: rank[half:],
            "all": list(range(len(ids))),
        }
        budgets = {
            tag: sum((base[i] * marks[i] for i in cols), D(0))
            for tag, cols in groups.items()
        }
        cols = [names.index(k) for k in ids]
        subset_law = law[:, cols]
        costs = [
            lim * (1 + fee) - mark for lim, mark in zip(limits, marks, strict=True)
        ]
        net = design[:, -1, :][:, cols] - np.array(
            [float(cost / mark) for cost, mark in zip(costs, marks, strict=True)]
        )
        cov = np.atleast_2d(np.cov(subset_law, rowvar=False, ddof=1))
        data = {
            "names": ids,
            "marks": marks,
            "baseline": base,
            "caps": caps,
            "nav": nav,
            "groups": groups,
            "budgets": budgets,
            "limits": limits,
            "fee": fee,
        }
        try:
            checked = select(data, net, cov, protocol["search"])
        except RuntimeError as error:
            checked = {"status": str(error)}
        expected = result["enumeration"]
        assert checked["status"] == expected["status"], (checked, expected["status"])
        for tag, stat in checked.get("groups", {}).items():
            for k, v in stat.items():
                assert v == expected["groups"][tag][k], (
                    tag,
                    k,
                    v,
                    expected["groups"][tag][k],
                )
        for key in ("total_pairs", "below_baseline", "checked"):
            if key in checked:
                assert checked[key] == expected[key], (key, checked[key], expected[key])
        if "rejected" in checked:
            assert checked["rejected"] == expected["rejected"]
        for row, recorded in zip(
            checked.get("checked_pairs", []),
            expected.get("checked_pairs", []),
            strict=True,
        ):
            assert (row["i"], row["j"], row["reason"]) == (
                recorded["i"],
                recorded["j"],
                recorded["reason"],
            )
            assert abs(row["variance"] - recorded["variance"]) < 1e-12
        if checked["status"] == "distinct_package":
            assert checked["selected_lots"] == expected["selected_lots"]
            assert D(checked["reserve"]) == D(expected["reserved_usd"])
            for tag, gap in checked["gaps"].items():
                assert abs(gap - expected["design_mean_log_gaps"][tag]) < 1e-12
            assert abs(checked["variance"] - expected["variance"]) < 1e-12
            selected = checked["selected_lots"]
            with patch.multiple(
                p19.group,
                group_mixtures=lambda *a: None,
                choose_pairs=lambda *a: (
                    selected,
                    {"status": "oracle_fixed_selection"},
                ),
            ):
                _weights, orders, audit = policy.decide(*inputs, True, parameters)
            assert audit["policy_status"] == result["submitted_group_status"]
            assert [(k, str(q), str(limit)) for k, q, limit in orders] == [
                tuple(row) for row in result["result_orders"]
            ]
            assert audit["submitted_design_states"] == result["result_design_states"]
            assert (
                audit["independent_candidate_before_fallback"]
                == result["result_evaluation_states"]
            )
            checked["shared_gate_risk_reproduced"] = True
        checked["result_sha256"] = args.result_sha256
        checked["scope"] = (
            "conditional P19 first signal; shared frozen input loader and M05 gate, independent enumeration and selection"
        )
    path = HERE / "independent_result.json"
    if args.check:
        assert json.loads(path.read_text()) == checked
        print("independent P21 receipt matches")
    else:
        path.write_text(json.dumps(checked, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(checked, ensure_ascii=False, indent=2))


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
        parser.error("archive evaluation requires explicit frozen result SHA after GO")
    archive_check(args)


if __name__ == "__main__":
    main()
