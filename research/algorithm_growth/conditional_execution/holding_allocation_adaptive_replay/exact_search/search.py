"""Точный ограниченный поиск целых групповых пакетов для подмены P10."""

from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.feasibility.run import (
    supports,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import (
    run as p10,
)

MAX_VECTORS = 200_000
MAX_PAIRS = 8_000_000
MAX_CHECKS = 4096
MAX_GROUP_TARGET_CENTS = 2_000_000
MAX_GROUP_NAMES = 128
MAX_NODE_VISITS = 2_000_000
MAX_SUPPORT_SHIFTS = 10_000
MAX_CELLS = 524_288
CHUNK = 256
MIN_VARIANCE_IMPROVEMENT = 1e-15


def _cents(value):
    scaled = D(value) * 100
    if scaled != int(scaled) or scaled <= 0:
        raise ValueError("Нужны положительные цены в целых центах")
    return int(scaled)


class NodeLimit(Exception):
    pass


def _vectors(prices, caps, target, suffix, info):
    """DFS по лексикографическому порядку, с отсечением недостижимых сумм."""
    path = [0] * len(prices)

    def walk(i, remaining):
        info["visited_nodes"] += 1
        if info["visited_nodes"] > MAX_NODE_VISITS:
            raise NodeLimit
        if i == len(prices):
            if remaining == 0:
                yield tuple(path)
            return
        for q in range(min(caps[i], remaining // prices[i]) + 1):
            rest = remaining - q * prices[i]
            if (suffix[i + 1] >> rest) & 1:
                path[i] = q
                yield from walk(i + 1, rest)

    yield from walk(0, target)


def _batch_gaps(changes, returns, base_wealth):
    """Та же формула paired logs P10, по строкам кандидатов."""
    with threadpool_limits(limits=1):
        delta = changes @ returns.T
    wealth = base_wealth[None, :] + delta
    good = np.isfinite(wealth).all(axis=1) & (wealth > 0).all(axis=1)
    result = np.full(len(changes), np.nan)
    if np.any(good):
        delta, wealth = delta[good], wealth[good]
        relative = delta / base_wealth
        logs = np.log(wealth) - np.log(base_wealth)
        close = np.abs(relative) < 0.5
        logs[close] = np.log1p(relative[close])
        result[good] = logs.mean(axis=1)
    return result


@threadpool_limits.wrap(limits=1)
def group_mixtures(data, tag, full_covariance, design_net):
    indices = sorted(data.groups[tag], key=lambda i: data.names[i])
    prices = [_cents(data.marks[i]) for i in indices]
    caps = [int(data.lot_caps[i]) for i in indices]
    baseline = [int(data.baseline[i]) for i in indices]
    target_decimal = D(data.budgets[tag]) * 100
    if target_decimal != int(target_decimal) or target_decimal <= 0:
        raise ValueError("Групповой бюджет должен быть положительным числом центов")
    target = int(target_decimal)
    if (
        any(q < 0 or q > cap for q, cap in zip(baseline, caps, strict=True))
        or sum(q * p for q, p in zip(baseline, prices, strict=True)) != target
    ):
        raise ValueError("Контрольный вектор не соответствует бюджету или потолкам")
    support_shifts = sum(
        min(cap, target // price) + 1 for cap, price in zip(caps, prices, strict=True)
    )
    info = {
        "tag": tag,
        "indices": indices,
        "status": "complete",
        "enumerated": 0,
        "visited_nodes": 0,
        "support_shifts": support_shifts,
        "enumeration_complete": False,
        "design_pass": 0,
        "design_failed": 0,
        "vectors": None,
        "gaps": None,
    }
    if len(indices) > MAX_GROUP_NAMES:
        info["status"] = "group_name_limit"
        return info
    if target > MAX_GROUP_TARGET_CENTS:
        info["status"] = "group_target_limit"
        return info
    if support_shifts > MAX_SUPPORT_SHIFTS:
        info["status"] = "group_support_work_limit"
        return info
    suffix = supports(prices, caps, target)
    batch, accepted, accepted_gaps = [], [], []
    cols = data.groups[tag]
    reorder = [indices.index(i) for i in cols]
    original_baseline = [data.baseline[i] for i in cols]
    returns = np.asarray(design_net[:, cols], dtype=float)
    base = np.array(original_baseline, dtype=np.int64)
    wealth = 1 + returns @ np.array(
        [
            float(D(q) * data.marks[i] / data.nav)
            for i, q in zip(cols, original_baseline, strict=True)
        ]
    )
    if not np.isfinite(wealth).all() or (wealth <= 0).any():
        raise ValueError("Некорректное богатство контроля")

    def process():
        if not batch:
            return
        arr = np.asarray(batch, dtype=np.int64)
        ordered = arr[:, reorder]
        changes = np.array(
            [
                [
                    float(F(int(q - old) * data.marks[i]) / F(data.nav))
                    for q, old, i in zip(row, base, cols, strict=True)
                ]
                for row in ordered
            ]
        )
        gaps = _batch_gaps(changes, returns, wealth)
        # На машинной границе применяем саму скалярную формулу P10
        near = np.flatnonzero(np.isfinite(gaps) & (np.abs(gaps) <= 1e-14))
        for j in near:
            if np.array_equal(ordered[j], base):
                gaps[j] = 0.0
            else:
                value = p10.p2_solver._design_delta(changes[j], returns, wealth)
                gaps[j] = np.nan if value is None else value
        good = np.isfinite(gaps) & (gaps >= 0)
        accepted.append(arr[good])
        accepted_gaps.append(gaps[good])
        info["design_pass"] += int(good.sum())
        info["design_failed"] += int(len(arr) - good.sum())
        batch.clear()

    try:
        for vector in _vectors(prices, caps, target, suffix, info):
            info["enumerated"] += 1
            if info["enumerated"] > MAX_VECTORS:
                process()
                info["status"] = "group_vector_limit"
                return info
            batch.append(vector)
            if len(batch) == CHUNK:
                process()
    except NodeLimit:
        process()
        info["status"] = "group_node_limit"
        return info
    process()
    info["enumeration_complete"] = True
    vectors = (
        np.concatenate(accepted)
        if accepted
        else np.empty((0, len(base)), dtype=np.int64)
    )
    if not len(vectors) or not np.any(np.all(vectors == np.array(baseline), axis=1)):
        raise ValueError("Контроль не прошел групповой фильтр")
    info["vectors"] = vectors
    info["gaps"] = np.concatenate(accepted_gaps)
    return info


@threadpool_limits.wrap(limits=1)
def choose_pairs(data, fitted, covariance, design_net, *, cash_limit=None):
    tags = p10.GROUPS
    cash_limit = data.nav if cash_limit is None else D(cash_limit)
    if not 0 <= cash_limit <= data.nav:
        raise ValueError("Расчетная касса должна находиться между нулем и NAV")
    base = list(map(int, data.baseline))
    control_weights = np.array(
        [
            float(D(q) * mark / data.budgets["all"])
            for q, mark in zip(base, data.marks, strict=True)
        ]
    )
    control_variance = float(control_weights @ covariance @ control_weights)
    receipt = {
        "status": None,
        "groups": {
            tag: {
                k: v
                for k, v in fitted[tag].items()
                if k not in ("vectors", "gaps", "indices")
            }
            for tag in tags
        },
        "total_pairs": None,
        "below_baseline": None,
        "checked": 0,
        "rejected": {},
        "selected_lots": base,
        "design_mean_log_gaps": {tag: 0.0 for tag in (*tags, "all")},
        "variance": control_variance,
        "baseline_variance": control_variance,
        "ranked_pairs_sha256_le_f64_i32_i32": None,
        "checked_pairs": [],
        "next_pair_variance": None,
        "next_pair_variance_gap": None,
        "cash_limit_usd": str(cash_limit),
    }

    def fallback(reason):
        receipt["status"] = reason
        return base, receipt

    if any(fitted[tag]["status"] != "complete" for tag in tags):
        return fallback("group_search_truncated")
    a, b = (fitted[tag] for tag in tags)
    n, m = len(a["vectors"]), len(b["vectors"])
    total = n * m
    receipt["total_pairs"] = total
    if total > MAX_PAIRS:
        return fallback("pair_limit")
    dtype = np.dtype([("variance", "<f8"), ("i", "<i4"), ("j", "<i4")])
    ai, bi = a["indices"], b["indices"]
    if sorted(ai + bi) != sorted(data.groups["all"]) or set(ai) & set(bi):
        raise ValueError("Группы не образуют разбиение")

    def weights(vectors, indices):
        out = np.empty(vectors.shape, dtype=float)
        for col, i in enumerate(indices):
            values, inverse = np.unique(vectors[:, col], return_inverse=True)
            table = np.array(
                [float(D(int(q)) * data.marks[i] / data.budgets["all"]) for q in values]
            )
            out[:, col] = table[inverse]
        return out

    wa = weights(a["vectors"], ai)
    wb = weights(b["vectors"], bi)
    ca = covariance[np.ix_(ai, ai)]
    cb = covariance[np.ix_(bi, bi)]
    cross = covariance[np.ix_(ai, bi)] + covariance[np.ix_(bi, ai)].T
    with threadpool_limits(limits=1):
        va = np.einsum("ij,ij->i", wa @ ca, wa)
        vb = np.einsum("ij,ij->i", wb @ cb, wb)
        i0 = int(
            np.flatnonzero(
                np.all(a["vectors"] == np.array([base[i] for i in ai]), axis=1)
            )[0]
        )
        j0 = int(
            np.flatnonzero(
                np.all(b["vectors"] == np.array([base[i] for i in bi]), axis=1)
            )[0]
        )
        rows_per_block = max(1, MAX_CELLS // m)
        start0 = (i0 // rows_per_block) * rows_per_block
        end0 = min(n, start0 + rows_per_block)
        baseline_cross = ((wa[start0:end0] @ cross) @ wb.T)[i0 - start0, j0]
        baseline_variance = float(va[i0] + vb[j0] + baseline_cross)
        pair_data = np.empty(total, dtype=dtype)
        count = 0
        for start in range(0, n, rows_per_block):
            end = min(n, start + rows_per_block)
            values = va[start:end, None] + vb[None, :] + (wa[start:end] @ cross) @ wb.T
            valid = np.isfinite(values) & (
                values < baseline_variance - MIN_VARIANCE_IMPROVEMENT
            )
            rows, cols = np.nonzero(valid)
            amount = len(rows)
            pair_data["variance"][count : count + amount] = values[rows, cols]
            pair_data["i"][count : count + amount] = rows + start
            pair_data["j"][count : count + amount] = cols
            count += amount
    receipt["baseline_variance"] = baseline_variance
    receipt["variance"] = baseline_variance
    receipt["below_baseline"] = count
    if not count:
        return fallback("no_lower_variance_pair")
    pair_data = pair_data[:count]
    # group vectors были перечислены по ID лексикографически
    order = np.lexsort((pair_data["j"], pair_data["i"], pair_data["variance"]))
    digest = sha256()
    for start in range(0, len(order), 65_536):
        digest.update(pair_data[order[start : start + 65_536]].tobytes())
    receipt["ranked_pairs_sha256_le_f64_i32_i32"] = digest.hexdigest()
    designs = {}
    for tag, cols in data.groups.items():
        returns = design_net[:, cols]
        weights = np.array(
            [float(data.baseline[i] * data.marks[i] / data.nav) for i in cols]
        )
        wealth = 1 + returns @ weights
        designs[tag] = cols, returns, wealth
    for rank, offset in enumerate(order[:MAX_CHECKS]):
        item = pair_data[offset]
        lots = [0] * len(base)
        for idx, q in zip(ai, a["vectors"][item["i"]], strict=True):
            lots[idx] = int(q)
        for idx, q in zip(bi, b["vectors"][item["j"]], strict=True):
            lots[idx] = int(q)
        receipt["checked"] += 1
        gaps = p10.design_gaps(lots, data, designs)
        safe_gaps = {
            key: None if value is None or not np.isfinite(value) else float(value)
            for key, value in gaps.items()
        }
        checked = {
            "rank": rank,
            "i": int(item["i"]),
            "j": int(item["j"]),
            "variance": float(item["variance"]),
            "design_gaps": safe_gaps,
            "reason": None,
        }
        receipt["checked_pairs"].append(checked)
        if any(
            value is None or not np.isfinite(value) or value < 0
            for value in gaps.values()
        ):
            checked["reason"] = "design_growth"
            receipt["rejected"]["design_growth"] = (
                receipt["rejected"].get("design_growth", 0) + 1
            )
            continue
        reserve = sum(
            (
                D(q) * limit * (1 + data.fee)
                for q, limit in zip(lots, data.limits, strict=True)
            ),
            D(0),
        )
        if reserve > cash_limit:
            checked["reason"] = "cash_reserve"
            receipt["rejected"]["cash_reserve"] = (
                receipt["rejected"].get("cash_reserve", 0) + 1
            )
            continue
        receipt.update(
            status="distinct_package",
            selected_lots=lots,
            design_mean_log_gaps=gaps,
            variance=float(item["variance"]),
            reserved_usd=str(reserve),
            variance_drop_from_baseline=baseline_variance - float(item["variance"]),
            next_pair_variance=None
            if rank + 1 >= len(order)
            else float(pair_data[order[rank + 1]]["variance"]),
            next_pair_variance_gap=None
            if rank + 1 >= len(order)
            else float(pair_data[order[rank + 1]]["variance"] - item["variance"]),
        )
        checked["reason"] = "selected"
        return lots, receipt
    return fallback(
        "candidate_check_limit"
        if count > MAX_CHECKS
        else "no_admissible_lower_variance_pair"
    )
