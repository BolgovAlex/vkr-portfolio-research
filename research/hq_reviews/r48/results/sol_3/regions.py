"""Целочисленные интервалы кассы в миллионных долях USD."""

from bisect import bisect_right
from itertools import combinations, pairwise


def merge_segments(segments):
    merged = []
    for low, high, quantities in segments:
        if merged and merged[-1][1] + 1 == low and merged[-1][2] == quantities:
            low = merged.pop()[0]
        merged.append((low, high, quantities))
    return merged


def remainder_segments(low, high, quantities, units, initial, reserve):
    cuts = {low, high + 1}
    indices = range(len(quantities))
    for i, j in combinations(indices, 2):
        slope = quantities[i] - quantities[j]
        if slope:
            intercept = (initial[i] - initial[j]) * reserve
            first_tie_or_cross = -(-intercept // slope)
            first_after_cross = intercept // slope + 1
            cuts.update(c for c in (first_tie_or_cross, first_after_cross) if low < c <= high)

    base = sum(n * unit for n, unit in zip(initial, units))
    for left, end in pairwise(sorted(cuts)):
        rank = sorted(indices, key=lambda i: (-(left * quantities[i] - initial[i] * reserve), i))
        segments = [(left, end - 1, initial, base)]
        for i in rank:
            next_segments = []
            for start, finish, packet, used in segments:
                threshold = used + units[i]
                if start < threshold:
                    next_segments.append((start, min(finish, threshold - 1), packet, used))
                if finish >= threshold:
                    added = packet[:i] + (packet[i] + 1,) + packet[i + 1:]
                    next_segments.append((max(start, threshold), finish, added, threshold))
            segments = next_segments
        yield from ((start, finish, packet) for start, finish, packet, _ in segments)


def allocation_segments(low, high, orders, rule):
    if low < 0 or high < low or rule not in {"FLOOR", "REMAINDER"}:
        raise ValueError("STOP: границы кассы или правило")
    quantities = tuple(q for _, q, _ in orders)
    units = tuple(10003 * cents for _, _, cents in orders)
    reserve = sum(q * unit for q, unit in zip(quantities, units))
    cuts = {low, high + 1}
    for q in quantities:
        for k in range(low * q // reserve + 1, min(q, high * q // reserve) + 1):
            cuts.add((k * reserve + q - 1) // q)

    segments = []
    for left, end in pairwise(sorted(cuts)):
        if left >= reserve:
            segments.append((left, end - 1, quantities))
        else:
            initial = tuple(left * q // reserve for q in quantities)
            if rule == "FLOOR":
                segments.append((left, end - 1, initial))
            else:
                segments.extend(remainder_segments(left, end - 1, quantities, units, initial, reserve))
    return merge_segments(segments)


def affected_regions(low, high, orders, rule, receipt):
    segments = allocation_segments(low, high + receipt, orders, rule)
    starts = [left for left, _, _ in segments]
    cuts = {low, high + 1}
    cuts.update(start for start in starts if low < start <= high)
    cuts.update(start - receipt for start in starts if low < start - receipt <= high)
    changes = []
    for left, end in pairwise(sorted(cuts)):
        before = segments[bisect_right(starts, left) - 1][2]
        after = segments[bisect_right(starts, left + receipt) - 1][2]
        delta = tuple(a - b for a, b in zip(after, before))
        if any(delta):
            changes.append((left, end - 1, delta))
    return merge_segments(changes)
