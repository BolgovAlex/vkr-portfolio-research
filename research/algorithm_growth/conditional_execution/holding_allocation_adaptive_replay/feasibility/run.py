"""Точное пространство целых групповых пакетов первого сигнала P19."""

import json
from collections import defaultdict
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    policy,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "a2847ddb41c6cb4feece6c4e373cbf1cf21a33648d28dd2df841d19471f6efcc"


def checked(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Хэш не совпал: {path}")
    return raw


def cents(value):
    n = D(value) * 100
    if n != int(n) or n <= 0:
        raise ValueError("Цена не является положительным числом центов")
    return int(n)


def counts(prices, caps, target):
    """Точное число всех векторов: ограниченная свертка с плавающим окном."""
    previous = [0] * (target + 1)
    previous[0] = 1
    for price, cap in zip(prices, caps, strict=True):
        current = [0] * (target + 1)
        for residue in range(min(price, target + 1)):
            window = 0
            for amount in range(residue, target + 1, price):
                window += previous[amount]
                old = amount - (cap + 1) * price
                if old >= 0:
                    window -= previous[old]
                current[amount] = window
        previous = current
    return previous[target]


def supports(prices, caps, target):
    """Суффиксные множества достижимых сумм для восстановления свидетеля."""
    suffix = [0] * (len(prices) + 1)
    suffix[-1] = 1
    mask = (1 << (target + 1)) - 1
    for i in range(len(prices) - 1, -1, -1):
        s = suffix[i + 1]
        value = 0
        for q in range(min(caps[i], target // prices[i]) + 1):
            value |= s << (q * prices[i])
        suffix[i] = value & mask
    return suffix


def minimal_suffix(prices, caps, suffix, start, remaining):
    result = []
    for i in range(start, len(prices)):
        selected = next(
            (
                q
                for q in range(min(caps[i], remaining // prices[i]) + 1)
                if (suffix[i + 1] >> (remaining - q * prices[i])) & 1
            ),
            None,
        )
        if selected is None:
            return None
        result.append(selected)
        remaining -= selected * prices[i]
    return result if remaining == 0 else None


def witness(prices, caps, target, baseline):
    suffix = supports(prices, caps, target)
    first = minimal_suffix(prices, caps, suffix, 0, target)
    if first is None:
        raise ValueError("Исходный пакет не достижим")
    if first != baseline:
        return first
    # Лексикографически следующий вектор после baseline
    prefix = [0]
    for q, price in zip(baseline, prices, strict=True):
        prefix.append(prefix[-1] + q * price)
    for i in range(len(prices) - 1, -1, -1):
        for q in range(baseline[i] + 1, caps[i] + 1):
            remaining = target - prefix[i] - q * prices[i]
            if remaining >= 0 and (suffix[i + 1] >> remaining) & 1:
                return (
                    baseline[:i]
                    + [q]
                    + minimal_suffix(prices, caps, suffix, i + 1, remaining)
                )
    return None


def local_exchanges(prices, caps, baseline):
    additions = [i for i, q in enumerate(baseline) if q < caps[i]]
    removals = [i for i, q in enumerate(baseline) if q > 0]
    by_sum = defaultdict(list)
    for n in (1, 2):
        for indices in combinations(additions, n):
            by_sum[sum(prices[i] for i in indices)].append(indices)
    count, first = 0, None
    for n in (1, 2):
        for minus in combinations(removals, n):
            for plus in by_sum.get(sum(prices[i] for i in minus), ()):
                if set(plus).isdisjoint(minus):
                    count += 1
                    candidate = (plus, minus)
                    if first is None or candidate < first:
                        first = candidate
    return count, first


def run():
    protocol = json.loads(checked(HERE / "protocol.json", PROTOCOL_SHA256))
    base = HERE.parent
    for name, key in [
        ("protocol.json", "p19_protocol_sha256"),
        ("run.py", "p19_runner_sha256"),
        ("policy.py", "p19_policy_sha256"),
        ("result.json", "p19_result_sha256"),
    ]:
        checked(base / name, protocol[key])
    archived = json.loads((base / "result.json").read_bytes())
    p19_protocol, accepted, pairs = p19.load_protocol()
    first = min(pairs)
    assert str(first) == protocol["signal"]
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        (
            tape,
            settings,
            models,
            _rights,
            config,
            rule,
            profile,
            grid,
            design_seeds,
            evaluation,
        ) = p19.inputs(p19_protocol, accepted, pairs)
        assert (
            design_seeds[first] == protocol["design_seed"]
            and evaluation[first] == protocol["independent_seed"]
        )
        retries = []
        context = p19.ANNUAL.year.retry_certified_design(
            models[first], rule, config, design_seeds[first], retries
        )
        scenario = p19.verify_draws(
            design_seeds[first], evaluation[first], context, config
        )
        assert scenario == archived["scenarios"][str(first)]
        names, _, _, _, _, _, _ = context
        prices = {
            key: D(str(value))
            for key, value in tape[2][first]
            .set_index("security_id")
            .close_nominal_candidate_usd.items()
        }
        nav, cash = (
            D(protocol["starting_nav_usd"]),
            D(protocol["starting_settled_cash_usd"]),
        )
        fee, band = D(protocol["fee_bps"]) / 10000, D(settings["limit_band"])
        choose = p19.ANNUAL.bounded_orders(
            profile,
            config,
            {evaluation[first]: first},
            D(p19_protocol["policy_settings"]["target_equity_cap"]),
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
                nav,
                cash,
                fee,
                band,
                grid,
                evaluation[first],
            )
            _weights, baseline_orders, _audit = policy.decide(
                p19.GATE,
                context,
                profile,
                config,
                {},
                prices,
                nav,
                cash,
                fee,
                band,
                evaluation[first],
                native,
                False,
                p19_protocol["policy_settings"],
            )
        assert len(native[1]) == protocol["native_order_count"] and all(
            q > 0 for _, q, _ in native[1]
        )
        assert len(baseline_orders) == protocol["p19_baseline_order_count"]
        assert sum(q * prices[k] for k, q, _ in baseline_orders) == D(
            protocol["p19_baseline_marked_usd"]
        )
        for book in archived["books"].values():
            expected = [
                (r["security_id"], D(r["lots"]), D(r["limit_usd"]))
                for r in book["execution"][str(first)]["orders"]
            ]
            assert baseline_orders == expected
        original = sorted(native[1], key=lambda row: row[0])
        ids = [key for key, _, _ in original]
        assert len(ids) == len(set(ids)) and all(k in names for k in ids)
        baseline_map = {key: int(q) for key, q, _ in baseline_orders}
        baseline = [baseline_map.get(key, 0) for key in ids]
        marks = [prices[key] for key in ids]
        prices_cents = list(map(cents, marks))
        limits = [D(limit) for _, _, limit in original]
        original_lots = [int(q) for _, q, _ in original]
        maximum = max(q * mark for q, mark in zip(baseline, marks, strict=True))
        caps = [
            min(q, int(maximum // mark))
            for q, mark in zip(original_lots, marks, strict=True)
        ]
        assert all(0 <= q <= cap for q, cap in zip(baseline, caps, strict=True))
        rank = sorted(
            range(len(ids)), key=lambda i: (marks[i] * original_lots[i], ids[i])
        )
        half = len(rank) // 2
        groups = {"small_capacity": rank[:half], "large_capacity": rank[half:]}
        reports = {}
        for tag, indices in groups.items():
            indices = sorted(indices, key=lambda i: ids[i])
            group_ids = [ids[i] for i in indices]
            group_prices = [prices_cents[i] for i in indices]
            group_caps = [caps[i] for i in indices]
            group_baseline = [baseline[i] for i in indices]
            target = sum(
                q * price for q, price in zip(group_baseline, group_prices, strict=True)
            )
            assert target > 0
            count = counts(group_prices, group_caps, target)
            alternative = witness(group_prices, group_caps, target, group_baseline)
            assert count >= 1 and (count > 1) == (alternative is not None)
            if alternative is not None:
                assert (
                    alternative != group_baseline
                    and sum(
                        q * price
                        for q, price in zip(alternative, group_prices, strict=True)
                    )
                    == target
                )
                assert all(
                    0 <= q <= cap
                    for q, cap in zip(alternative, group_caps, strict=True)
                )
            local_count, local = local_exchanges(
                group_prices, group_caps, group_baseline
            )
            local_reserve = None
            if local is not None:
                local_lots = baseline.copy()
                for j in local[0]:
                    local_lots[indices[j]] += 1
                for j in local[1]:
                    local_lots[indices[j]] -= 1
                assert sum(local_lots[i] * prices_cents[i] for i in indices) == target
                assert all(
                    0 <= q <= cap for q, cap in zip(local_lots, caps, strict=True)
                )
                local_reserve = sum(
                    (
                        D(q) * limit * (1 + fee)
                        for q, limit in zip(local_lots, limits, strict=True)
                    ),
                    D(0),
                )
                assert local_reserve <= cash
            group_witness_reserve = None
            if alternative is not None:
                changed = dict(zip(indices, alternative, strict=True))
                group_witness_reserve = sum(
                    (
                        D(changed.get(i, q)) * limits[i] * (1 + fee)
                        for i, q in enumerate(baseline)
                    ),
                    D(0),
                )
                assert group_witness_reserve <= cash
            exact_bound = max(
                Fraction(limits[i]) * Fraction(1 + fee) / Fraction(marks[i])
                for i in indices
            ) * Fraction(target, 100)
            scaled = exact_bound * 10**12
            group_cash_bound = D(-(-scaled.numerator // scaled.denominator)) / D(10**12)
            reports[tag] = {
                "names": len(indices),
                "marked_budget_cents": target,
                "exact_vector_count": str(count),
                "cash_reserve_upper_bound_usd": str(group_cash_bound),
                "alternative_with_other_baseline_reserve_usd": None
                if group_witness_reserve is None
                else str(group_witness_reserve),
                "local_with_other_baseline_reserve_usd": None
                if local_reserve is None
                else str(local_reserve),
                "inputs": [
                    {
                        "security_id": ids[i],
                        "mark_cents": prices_cents[i],
                        "limit_usd": str(limits[i]),
                        "native_lots": original_lots[i],
                        "baseline_lots": baseline[i],
                        "cap_lots": caps[i],
                    }
                    for i in indices
                ],
                "alternative_lots": dict(zip(group_ids, alternative, strict=True))
                if alternative is not None
                else None,
                "local_exchange_count": local_count,
                "first_local_exchange": None
                if local is None
                else {
                    "add": [group_ids[i] for i in local[0]],
                    "remove": [group_ids[i] for i in local[1]],
                },
            }
        alternative_all = baseline.copy()
        for tag, indices in groups.items():
            alt = reports[tag]["alternative_lots"]
            if alt:
                for i in indices:
                    alternative_all[i] = alt[ids[i]]
                break
        reserve = sum(
            (
                D(q) * limit * (1 + fee)
                for q, limit in zip(alternative_all, limits, strict=True)
            ),
            D(0),
        )
        baseline_reserve = sum(
            (
                D(q) * limit * (1 + fee)
                for q, limit in zip(baseline, limits, strict=True)
            ),
            D(0),
        )
        upper = sum(
            (D(reports[tag]["cash_reserve_upper_bound_usd"]) for tag in groups), D(0)
        )
        assert (
            baseline_reserve <= cash
            and reserve <= cash
            and reserve <= upper
            and baseline_reserve <= upper
        )
        return {
            "protocol_sha256": PROTOCOL_SHA256,
            "signal": str(first),
            "scenario": scenario,
            "native_orders": len(original),
            "baseline_orders": len(baseline_orders),
            "baseline_marked_usd": protocol["p19_baseline_marked_usd"],
            "maximum_baseline_name_usd": str(maximum),
            "baseline_reserve_usd": str(baseline_reserve),
            "groups": reports,
            "combined_vector_count": str(
                int(reports["small_capacity"]["exact_vector_count"])
                * int(reports["large_capacity"]["exact_vector_count"])
            ),
            "combined_witness_distinct": alternative_all != baseline,
            "combined_witness_positive_lots": {
                key: q for key, q in zip(ids, alternative_all, strict=True) if q
            },
            "combined_witness_reserve_usd": str(reserve),
            "cash_usd": str(cash),
            "combined_witness_cash_passes": reserve <= cash,
            "all_vectors_reserve_upper_bound_usd": str(upper),
            "all_vectors_cash_proved": upper <= cash,
            "scope": protocol["scope"],
        }


def main():
    path = HERE / "result.json"
    path.write_text(json.dumps(run(), ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
