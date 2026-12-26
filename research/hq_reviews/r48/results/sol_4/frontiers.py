"""Границы дефицита при общей верхней надбавке в целых центах"""

from functools import lru_cache
from typing import NamedTuple

from .inputs import MODELS, SCOPE, Shock, Vector, require


CONDITIONS = (*MODELS, 'AT_LEAST_1', 'AT_LEAST_2', 'ALL_3')
FRONTIER_FIELDS = ('payout', 'condition', 'changed_count', 'k_cents', 'mask', 'security_ids',
                   'h_balance_micro', 'b_balance_micro', 'm_balance_micro', 'margin_micro',
                   'previous_k_cents', 'previous_best_margin_micro', 'previous_best_mask', 'scope')


class Margin(NamedTuple):
    micro: int
    mask: int


def selected_bits(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length() - 1
        mask ^= bit


def sum_selected(increments, indices) -> Vector:
    h = b = m = 0
    for i in indices:
        dh, db, dm = increments[i]
        h += dh
        b += db
        m += dm
    return h, b, m


def capped_cost(shocks, mask, k_cents):
    require(0 <= mask < 1 << len(shocks) and k_cents >= 0, 'invalid shock mask or cap',
            {'mask': mask, 'k_cents': k_cents})
    increments = tuple(shock.increments(k_cents) for shock in shocks)
    return sum_selected(increments, selected_bits(mask))


def endpoint_costs(shocks):
    """Точные надбавки для каждой маски, бит означает цену у лимита"""
    increments = [shock.increments(shock.gap_cents) for shock in shocks]
    costs: list[Vector] = [(0, 0, 0)]
    for h, b, m in increments:
        costs.extend([(h + a, b + c, m + d) for a, c, d in costs])
    return costs


def balances(headroom, premium) -> Vector:
    return headroom[0] - premium[0], headroom[1] - premium[1], headroom[2] - premium[2]


def best_margins(increments, coalitions, headrooms):
    """Максимальные превышения запаса по всем условиям при одном k и размере"""
    maxima: dict[tuple[str, str], Margin] = {}
    for mask, indices in coalitions:
        ch, cb, cm = sum_selected(increments, indices)
        for payout, (hh, hb, hm) in headrooms.items():
            dh, db, dm = ch - hh, cb - hb, cm - hm
            smallest, middle, largest = sorted((dh, db, dm))
            margins = dh, db, dm, largest, middle, smallest
            for condition, margin in zip(CONDITIONS, margins, strict=True):
                key = (payout, condition)
                current = maxima.get(key)
                if current is None or margin > current.micro:
                    maxima[key] = Margin(margin, mask)
    return maxima


def first_positive(score, upper):
    """Первый целый шаг со строгим дефицитом при монотонном score"""
    if score(upper) <= 0:
        return None
    low, high = 0, upper
    while low < high:
        middle = (low + high) // 2
        if score(middle) > 0:
            high = middle
        else:
            low = middle + 1
    return low


def frontier_row(shocks, headroom, payout, condition, changed, k, best, previous):
    h, b, m = balances(headroom, capped_cost(shocks, best.mask, k))
    return dict(payout=payout, condition=condition, changed_count=changed, k_cents=k, mask=best.mask,
                security_ids='|'.join(shocks[i].security_id for i in selected_bits(best.mask)),
                h_balance_micro=h, b_balance_micro=b, m_balance_micro=m, margin_micro=best.micro,
                previous_k_cents=k - 1 if previous is not None else 'NOT_APPLICABLE',
                previous_best_margin_micro=previous.micro if previous is not None else 'NOT_APPLICABLE',
                previous_best_mask=previous.mask if previous is not None else 'NOT_APPLICABLE', scope=SCOPE)


def analyze_frontiers(shocks: tuple[Shock, ...], headrooms: dict[str, Vector]):
    max_gap = max(shock.gap_cents for shock in shocks)
    by_count = [[] for _ in range(len(shocks) + 1)]
    for mask in range(1 << len(shocks)):
        by_count[mask.bit_count()].append((mask, tuple(selected_bits(mask))))

    keys = [(payout, condition) for payout in headrooms for condition in CONDITIONS]
    results = {key: [] for key in keys}
    best_k = dict.fromkeys(keys, max_gap + 1)
    for count, coalitions in enumerate(by_count):
        @lru_cache(maxsize=None)
        def at_cap(k_cents):
            increments = tuple(shock.increments(k_cents) for shock in shocks)
            return best_margins(increments, coalitions, headrooms)

        for payout, condition in keys:
            key = payout, condition
            if best_k[key] == 0:
                continue
            # Если возможен только тот же k или больший, пару уже доминирует меньший бюджет
            upper = best_k[key] - 1
            if count == 0:
                upper = 0
            k = first_positive(lambda cap: at_cap(cap)[key].micro, upper)
            if k is None:
                continue
            best = at_cap(k)[key]
            previous = at_cap(k - 1)[key] if k else None
            results[key].append(frontier_row(shocks, headrooms[payout], payout, condition, count, k, best, previous))
            best_k[key] = k
        at_cap.cache_clear()
    return [row for key in keys for row in results[key]]
