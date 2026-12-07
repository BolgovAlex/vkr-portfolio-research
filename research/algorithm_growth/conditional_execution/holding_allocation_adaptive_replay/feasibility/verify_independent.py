"""Independent finite generating-polynomial and cash checks for P20."""

import argparse
import json
from decimal import Decimal as D
from decimal import getcontext
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

getcontext().prec = 40
HERE = Path(__file__).resolve().parent
RUN = "13b2c29b33e5d7c5ac835a8c71104b1dbd82be4cfab46b85818eeacd7b263bd7"
RESULT = "829378ba9ab87e39dca2f238d9f31eb27ebc35dba83285b1aa6ce844a7a9fdaa"


def checked(path, expected):
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == expected
    return raw


def verify():
    checked(HERE / "run.py", RUN)
    result = json.loads(checked(HERE / "result.json", RESULT))
    protocol = json.loads(checked(HERE / "protocol.json", result["protocol_sha256"]))
    base = HERE.parent
    predecessor = json.loads(
        checked(base / "result.json", protocol["p19_result_sha256"])
    )
    p19p, accepted, pairs = p19.load_protocol()
    day = min(pairs)
    tape, settings, models, _rights, config, rule, profile, grid, design, evaluation = (
        p19.inputs(p19p, accepted, pairs)
    )
    prices = {
        k: D(str(v))
        for k, v in tape[2][day]
        .set_index("security_id")
        .close_nominal_candidate_usd.items()
    }
    with threadpool_limits(limits=1):
        context = p19.ANNUAL.year.retry_certified_design(
            models[day], rule, config, design[day], []
        )
        choose = p19.ANNUAL.bounded_orders(
            profile,
            config,
            {evaluation[day]: day},
            D(p19p["policy_settings"]["target_equity_cap"]),
            grid,
        )
        with patch.object(
            p19.GATE,
            "independent_assess",
            p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ):
            native = choose(
                context,
                profile,
                config,
                "equal",
                {},
                prices,
                D(100000),
                D(100000),
                D("0.0003"),
                D(settings["limit_band"]),
                grid,
                evaluation[day],
            )
    original = {k: (int(q), D(lim)) for k, q, lim in native[1]}
    assert len(original) == 53
    saved = predecessor["books"]["group_repeat"]["execution"][str(day)]["orders"]
    baseline = {r["security_id"]: int(r["lots"]) for r in saved}
    assert len(baseline) == 46
    for book in predecessor["books"].values():
        assert book["execution"][str(day)]["orders"] == saved
    maximum = max(prices[k] * q for k, q in baseline.items())
    assert maximum == D(result["maximum_baseline_name_usd"])
    rank = sorted(original, key=lambda k: (prices[k] * original[k][0], k))
    fee = D("1.0003")
    reserve = lambda lots: sum(
        (D(q) * original[k][1] * fee for k, q in lots.items()), D(0)
    )
    baseline_reserve = reserve(baseline)
    assert baseline_reserve == D(result["baseline_reserve_usd"])
    out = {
        "result_sha256": RESULT,
        "run_sha256": RUN,
        "groups": {},
        "scope": "conditional first signal, structural counts and cash only; no risk or growth admission",
    }
    counts = []
    combined = None
    bounds = []
    for tag, group in [("small_capacity", rank[:26]), ("large_capacity", rank[26:])]:
        group = sorted(group)
        report = result["groups"][tag]
        rows = {r["security_id"]: r for r in report["inputs"]}
        assert list(rows) == group and len(rows) == report["names"]
        caps = {}
        target = 0
        for k in group:
            mark = prices[k]
            native_q, limit = original[k]
            q = baseline.get(k, 0)
            cap = min(native_q, int(maximum // mark))
            caps[k] = cap
            cents = int(mark * 100)
            assert mark * 100 == cents and rows[k] == {
                "security_id": k,
                "mark_cents": cents,
                "limit_usd": str(limit),
                "native_lots": native_q,
                "baseline_lots": q,
                "cap_lots": cap,
            }
            target += q * cents
        assert target == report["marked_budget_cents"]
        # Naive sparse multiplication of each bounded polynomial by its next factor
        polynomial = {0: 1}
        for k in group:
            price = int(prices[k] * 100)
            updated = {}
            for total, ways in polynomial.items():
                for q in range(min(caps[k], (target - total) // price) + 1):
                    n = total + q * price
                    updated[n] = updated.get(n, 0) + ways
            polynomial = updated
        count = polynomial.get(target, 0)
        counts.append(count)
        assert str(count) == report["exact_vector_count"]
        alt = report["alternative_lots"]
        assert set(alt) == set(group)
        assert all(0 <= alt[k] <= caps[k] for k in group) and any(
            alt[k] != baseline.get(k, 0) for k in group
        )
        assert sum(alt[k] * int(prices[k] * 100) for k in group) == target
        witness = {**baseline, **alt}
        assert (
            reserve(witness)
            == D(report["alternative_with_other_baseline_reserve_usd"])
            <= D(100000)
        )
        if combined is None:
            combined = witness
        local = []
        plus = [k for k in group if baseline.get(k, 0) < caps[k]]
        minus = [k for k in group if baseline.get(k, 0) > 0]
        for i in (1, 2):
            for a in combinations(plus, i):
                for j in (1, 2):
                    for b in combinations(minus, j):
                        if set(a).isdisjoint(b) and sum(prices[k] for k in a) == sum(
                            prices[k] for k in b
                        ):
                            local.append((a, b))
        assert len(local) == report["local_exchange_count"]
        if local:
            a, b = min(local)
            assert report["first_local_exchange"] == {"add": list(a), "remove": list(b)}
            lw = dict(baseline)
            for k in a:
                lw[k] = lw.get(k, 0) + 1
            for k in b:
                lw[k] -= 1
            assert (
                reserve(lw)
                == D(report["local_with_other_baseline_reserve_usd"])
                <= D(100000)
            )
        else:
            assert report["first_local_exchange"] is None
        exact = max(
            Fraction(original[k][1]) * Fraction(fee) / Fraction(prices[k])
            for k in group
        ) * Fraction(target, 100)
        upper = D(report["cash_reserve_upper_bound_usd"])
        assert Fraction(upper) >= exact and upper - D(exact.numerator) / D(
            exact.denominator
        ) < D("0.000000000001")
        bounds.append(upper)
        out["groups"][tag] = {
            "names": len(group),
            "target_cents": target,
            "vectors": count,
            "local_exchanges": len(local),
            "witness_reserve_usd": str(reserve(witness)),
            "cash_upper_bound_usd": str(upper),
        }
    assert str(counts[0] * counts[1]) == result["combined_vector_count"]
    assert {k: q for k, q in combined.items() if q} == result[
        "combined_witness_positive_lots"
    ]
    assert reserve(combined) == D(result["combined_witness_reserve_usd"]) <= D(100000)
    assert (
        sum(bounds) == D(result["all_vectors_reserve_upper_bound_usd"]) < D(100000)
        and result["all_vectors_cash_proved"]
    )
    out.update(
        {
            "combined_vectors": counts[0] * counts[1],
            "baseline_reserve_usd": str(baseline_reserve),
            "combined_witness_reserve_usd": str(reserve(combined)),
            "all_vectors_cash_upper_usd": str(sum(bounds)),
        }
    )
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = verify()
    path = HERE / "independent_result.json"
    if args.check:
        assert json.loads(path.read_text()) == result
        print("independent P20 receipt matches")
    else:
        path.write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
