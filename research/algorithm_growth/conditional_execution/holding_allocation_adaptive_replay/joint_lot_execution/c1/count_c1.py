"""Подсчет кратностей целых лотов замороженного сигнала A3 до проверки кассы."""

import argparse
import hashlib
import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from fractions import Fraction
from itertools import accumulate
from pathlib import Path

FROZEN_HASHES = {
    "attempt.json": "b6354878aeaf59ca31bec825d2a25f5bd9362aebd1de59c191530c6edc7a3564",
    "first-decision.json": "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44",
    "common-book.json": "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631",
    "second-decision.json": "158cb9b142292835204b2d9105b8e8c3909f178d2b91a59875b648a4c0367b07",
    "result.json": "f249f3a00d8612706447cd10ca287dbe1388372ab27b2ce2277a1539766edc90",
}
ATTEMPT_ID = "7fbcc770201440928cfe00177004f913"
A2_COMMIT = "5b81cbbc4220a63685f2fdf659204b7782dbafa3"
SIGNAL_DAY = "2021-07-30"
SPLIT_CENTS = 73_668


def group_counts(items, bounds):
    """Кратности номиналов одной группы в замкнутом коридоре."""
    lower, upper = bounds
    counts = {0: 1}
    for price, cap in items:
        next_counts = defaultdict(int)
        # Все цены положительны, поэтому сумма выше верхней границы не вернется в коридор
        for subtotal, multiplicity in counts.items():
            fitting = min(cap, (upper - subtotal) // price)
            for lots in range(fitting + 1):
                next_counts[subtotal + lots * price] += multiplicity
        counts = next_counts
    return {
        subtotal: multiplicity
        for subtotal, multiplicity in counts.items()
        if lower <= subtotal <= upper
    }


def count_vectors(groups, group_bounds, total_bounds, split):
    """Сложить произведения кратностей для трех частей общего коридора."""
    first, second = (
        group_counts(items, bounds)
        for items, bounds in zip(groups, group_bounds, strict=True)
    )
    second_sums = sorted(second)
    prefix = list(accumulate((second[s] for s in second_sums), initial=0))
    lower, upper = total_bounds
    intervals = (
        (lower, min(upper, split - 1)),
        (max(lower, split), min(upper, split)),
        (max(lower, split + 1), upper),
    )
    counts = []
    for lo, hi in intervals:
        count = 0
        if lo <= hi:
            for subtotal, multiplicity in first.items():
                start = bisect_left(second_sums, lo - subtotal)
                end = bisect_right(second_sums, hi - subtotal)
                count += multiplicity * (prefix[end] - prefix[start])
        counts.append(count)
    return tuple(counts), (len(first), len(second))


def load_frozen(path):
    raw = {}
    for name, expected in FROZEN_HASHES.items():
        raw[name] = (path / name).read_bytes()
        if hashlib.sha256(raw[name]).hexdigest() != expected:
            raise ValueError(f"{name}: SHA-256 исходной попытки")

    attempt = json.loads(raw["attempt.json"])
    result = json.loads(raw["result.json"])
    decision = json.loads(raw["second-decision.json"])
    checks = {
        "attempt.id": (attempt["id"], ATTEMPT_ID),
        "attempt.code.commit": (attempt["code"]["commit"], A2_COMMIT),
        "result.status": (result["status"], "blocked_selection"),
        "result.blocker": (result["blocker"], "node_limit"),
        "second.signal.day": (decision["signal"]["day"], SIGNAL_DAY),
    }
    for key, (actual, expected) in checks.items():
        if actual != expected:
            raise ValueError(f"{key}: расхождение с заморозкой A3")
    return decision


def load_native(path):
    raw = path.read_bytes()
    rows = json.loads(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("native: нужен непустой массив пар [ID, лоты]")
    native = {}
    previous = ""
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("native: неверный формат пары [ID, лоты]")
        key, lots = row
        if not isinstance(key, str) or not previous < key:
            raise ValueError("native: ID должны строго возрастать")
        if type(lots) is not int or lots <= 0:
            raise ValueError("native: лоты должны быть положительными целыми")
        native[key] = lots
        previous = key
    return native, hashlib.sha256(raw).hexdigest()


def exact_positive(value, label):
    if value.denominator != 1 or value <= 0:
        raise ValueError(f"{label}: нужно положительное целое")
    return int(value)


def geometry(native, marks, reference):
    if not reference or not reference.keys() <= native.keys():
        raise ValueError("S: покупки должны входить в native")
    ranked = sorted(native, key=lambda key: (native[key] * marks[key], key))
    split = len(ranked) // 2
    ceiling = max(lots * marks[key] for key, lots in reference.items())
    groups = ([], [])
    budgets = [0, 0]
    for index, key in enumerate(ranked):
        group = int(index >= split)
        price = marks[key]
        cap = min(native[key], ceiling // price)
        lots = reference.get(key, 0)
        if lots > cap:
            raise ValueError("S: количество выше поименного потолка")
        groups[group].append((price, cap))
        budgets[group] += lots * price
    return groups, budgets


def count_frozen(frozen, native_path):
    decision = load_frozen(frozen)
    native, native_sha256 = load_native(native_path)
    prices = decision["signal"]["prices"]
    if not native.keys() <= prices.keys():
        raise ValueError("native: отсутствуют сигнальные цены")
    marks = {
        key: exact_positive(100 * Fraction(prices[key]), "Цена в центах")
        for key in native
    }
    reference = {}
    for key, quantity, _ in decision["reference"]["orders"]:
        lots = Fraction(quantity)
        if lots > 0:
            reference[key] = exact_positive(lots, "Лоты S")

    groups, budgets = geometry(native, marks, reference)
    target = sum(budgets)
    allowance = target * 2 // 100
    partial = decision["selection"]
    support_shifts = sum(
        min(cap, target // price) + 1 for items in groups for price, cap in items
    )
    for key, value in {
        "group_budget_cents": budgets,
        "target_cents": target,
        "allowance_cents": allowance,
        "support_shifts": support_shifts,
    }.items():
        if value != partial[key]:
            raise ValueError(f"selection.{key}: расхождение с заморозкой A3")

    group_bounds = [(budget - allowance, budget + allowance) for budget in budgets]
    total_bounds = (target - allowance, target)
    parts, support_sizes = count_vectors(
        groups, group_bounds, total_bounds, SPLIT_CENTS
    )
    below, equal, above = parts
    if not below <= partial["enumerated_vectors"] <= below + equal:
        raise ValueError("selection.enumerated_vectors: счет A3 вне границ при отсечке")
    return {
        "N": sum(parts),
        "below": below,
        "equal": equal,
        "above": above,
        "attempt_id": ATTEMPT_ID,
        "signal_day": SIGNAL_DAY,
        "native_sha256": native_sha256,
        "native_names": len(native),
        "zero_in_S": len(native) - len(reference),
        "group_names": [len(items) for items in groups],
        "group_budget_cents": budgets,
        "group_support_sizes": support_sizes,
        "target_cents": target,
        "allowance_cents": allowance,
        "total_bounds_cents": total_bounds,
        "split_cents": SPLIT_CENTS,
        "support_shifts": support_shifts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = count_frozen(args.frozen, args.native)
    except (OSError, ValueError) as err:
        parser.error(str(err))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
