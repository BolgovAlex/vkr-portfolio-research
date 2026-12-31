"""Покрытие и раскрываемые парные разности на общей поддержке"""

from collections import Counter
from dataclasses import dataclass

from r138.results.sol_4.api import V, ZERO, Package, prepare, round_package
from r138.results.sol_4.example import fixed

MIN_SUPPORT = 5


@dataclass(frozen=True)
class Case:
    ready: bool
    missing: dict[str, int]
    naive: Package | None
    safe: Package | None


def assess(u):
    data = prepare(u)
    missing = data.missing()
    if any(missing.values()):
        return Case(u["ready"], missing, None, None)
    naive, safe = round_package(data, "naive"), round_package(data, "safe")
    if naive.before != safe.before or naive.opening != safe.opening:
        raise ValueError("NOMINAL_DIFFERENT_START")
    return Case(u["ready"], missing, naive, safe)


def passes(package):
    return package.funded and package.capped


def counts(cases):
    present = [c for c in cases if c.naive is not None]
    unknown = [c for c in cases if c.naive is None]
    result = {
        "signals": len(cases), "ready": sum(c.ready for c in cases), "not_ready": sum(not c.ready for c in cases),
        "price_complete": len(present), "price_unknown": len(unknown),
        "ready_price_complete": sum(c.ready for c in present), "ready_price_unknown": sum(c.ready for c in unknown),
    }
    outcomes = Counter(old_only=0, target_only=0, both=0)
    for case in unknown:
        old = case.missing["old_only"] or case.missing["both"]
        target = case.missing["target_only"] or case.missing["both"]
        outcomes["both" if old and target else "old_only" if old else "target_only"] += 1
    for name in outcomes:
        result[f"missing_{name}_cases"] = outcomes[name]
        result[f"missing_{name}_lines"] = sum(c.missing[name] for c in unknown)
    for name in ("naive", "safe"):
        packages = [getattr(c, name) for c in present]
        result[f"{name}_pass"] = sum(passes(p) for p in packages)
        result[f"{name}_funding_fail"] = sum(not p.funded for p in packages)
        result[f"{name}_total_cap_fail"] = sum(not p.total_capped for p in packages)
        result[f"{name}_issue_cap_fail"] = sum(not p.issue_capped for p in packages)
        result[f"{name}_linked_order_dates"] = sum(any(p.delta) for p in packages)
        result[f"{name}_without_linked_orders"] = sum(not any(p.delta) for p in packages)
        result[f"{name}_forced_aggregate_only_dates"] = sum(not any(p.delta) and p.forced_sale_mark > 0 for p in packages)
    result["both_pass"] = sum(passes(c.naive) and passes(c.safe) for c in present)
    result["safe_only_pass"] = sum(passes(c.safe) and not passes(c.naive) for c in present)
    result["naive_only_pass"] = sum(passes(c.naive) and not passes(c.safe) for c in present)
    result["either_linked_order_dates"] = sum(any(c.naive.delta) or any(c.safe.delta) for c in present)
    result["different_targets"] = sum(c.naive.target != c.safe.target for c in present)
    return result


def affine_complement(points):
    """Проверить малые дополнения для линейных комбинаций покупок и продаж"""
    n = len(points)
    for x, y in dict.fromkeys(points[:MIN_SUPPORT]):
        same = 0
        directions = Counter()
        for u, v in points:
            dx, dy = u - x, v - y
            if dx == dy == 0:
                same += 1
            else:
                directions[dy / dx if dx else None] += 1
        if 0 < n - same < MIN_SUPPORT:
            return True
        if any(0 < n - same - parallel < MIN_SUPPORT for parallel in directions.values()):
            return True
    return False


def differences(cases, *, late=False):
    pairs = [c for c in cases if c.naive is not None]
    changes = [
        (c.safe.buy_mark - c.naive.buy_mark, c.safe.linked_sale_mark - c.naive.linked_sale_mark)
        for c in pairs
    ]
    restrict = not late and affine_complement(changes)
    released = 0
    result = {}
    groups = (
        ("stock_pp", [c.safe.stock - c.naive.stock for c in pairs], 100),
        ("turnover_pp", [c.safe.turnover - c.naive.turnover for c in pairs], 100),
        ("cost_bp", [c.safe.costs - c.naive.costs for c in pairs], 10_000),
    )
    for name, values, units in groups:
        size = len(values)
        support = sum(x != 0 for x in values)
        common = max(Counter(values).values(), default=0)
        enough = support >= MIN_SUPPORT and size - common >= MIN_SUPPORT
        group = {
            "nonzero_dates": support,
            "positive_dates": sum(x > 0 for x in values),
            "negative_dates": sum(x < 0 for x in values),
            "zero_dates": size - support,
        }
        total = sum(values, ZERO)
        if late:
            group["sign"] = "UNKNOWN" if not size or 0 < support < MIN_SUPPORT else (
                "POSITIVE" if total > 0 else "NEGATIVE" if total < 0 else "ZERO"
            )
        else:
            publish = enough and (not restrict or released == 0)
            group["mean"] = fixed(total * units / (V * size)) if publish else None
            released += int(publish)
        result[name] = group
    return result
