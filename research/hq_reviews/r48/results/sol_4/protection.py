"""Защита цены выпуска от надбавки в трех альтернативных книгах"""

from collections.abc import Mapping, Sequence
from typing import NamedTuple

from .inputs import SCOPE, Vector

RANKINGS = ('ALL_FAIL', 'MAX_SHORTFALL')
OUTCOME_FIELDS = (
    'payout', 'protected_count', 'protected_mask', 'protected_ids', 'shock_mask',
    'h_balance_micro', 'b_balance_micro', 'm_balance_micro', 'max_shortfall_micro',
    'fully_covered',
)
PROTECTION_FIELDS = (*OUTCOME_FIELDS, 'minimax_ties', 'scope')
COMPARISON_FIELDS = (*OUTCOME_FIELDS, 'ranking', 'excess_shortfall_micro', 'scope')

BookAmounts = Vector
Row = dict[str, int | str]
Table = tuple[tuple[str, ...], list[Row]]


class BestProtection(NamedTuple):
    mask: int
    shortfall: int
    ties: int


def _balances(protected_mask: int, full_mask: int, costs: Sequence[BookAmounts],
              headroom: BookAmounts) -> BookAmounts:
    h, b, m = costs[full_mask ^ protected_mask]
    return headroom[0] - h, headroom[1] - b, headroom[2] - m


def _shortfall(balances: BookAmounts) -> int:
    return max(0, -min(balances))


def _minimax(costs: Sequence[BookAmounts], headroom: BookAmounts,
             full_mask: int) -> dict[int, BestProtection]:
    best = {}
    for protected_mask in range(full_mask + 1):
        count = protected_mask.bit_count()
        shortfall = _shortfall(_balances(protected_mask, full_mask, costs, headroom))
        prior = best.get(count)
        if prior is None or shortfall < prior.shortfall:
            best[count] = BestProtection(protected_mask, shortfall, 1)
        elif shortfall == prior.shortfall:
            best[count] = BestProtection(prior.mask, shortfall, prior.ties + 1)
    return best


def _prefix_masks(order: Sequence[int], issue_count: int) -> list[int]:
    if sorted(order) != list(range(issue_count)):
        raise ValueError('Ранжирование Шепли должно содержать каждый индекс выпуска один раз')
    masks = [0]
    for index in order:
        masks.append(masks[-1] | (1 << index))
    return masks


def _row(payout: str, protected_mask: int, ids: Sequence[str], full_mask: int,
         balances: BookAmounts) -> Row:
    h, b, m = balances
    shortfall = _shortfall(balances)
    return {
        'payout': payout,
        'protected_count': protected_mask.bit_count(),
        'protected_mask': protected_mask,
        'protected_ids': '|'.join(sid for i, sid in enumerate(ids) if protected_mask & (1 << i)),
        'shock_mask': full_mask ^ protected_mask,
        'h_balance_micro': h,
        'b_balance_micro': b,
        'm_balance_micro': m,
        'max_shortfall_micro': shortfall,
        'fully_covered': int(shortfall == 0),
        'scope': SCOPE,
    }


def analyze_protection(
    ids: Sequence[str],
    costs: Sequence[BookAmounts],
    headrooms: Mapping[str, BookAmounts],
    rankings: Mapping[str, Mapping[str, Sequence[int]]],
) -> dict[str, Table]:
    """Сравнить минимаксные наборы и префиксы Шепли при том же размере защиты

    Все суммы в миллионных долях USD. Бит защиты возвращает выпуск к
    архивной цене. При равном дефиците свидетелем служит меньшая маска
    защиты. Если полное покрытие недостижимо, ряд строится до всех выпусков
    """
    if len(costs) != 1 << len(ids) or len(set(ids)) != len(ids):
        raise ValueError('Маски надбавок должны покрывать все подмножества уникальных выпусков')

    full_mask = len(costs) - 1
    frontier_rows: list[Row] = []
    shapley_rows: list[Row] = []
    for payout, headroom in headrooms.items():
        best_by_count = _minimax(costs, headroom, full_mask)
        prefixes = {game: _prefix_masks(rankings[payout][game], len(ids)) for game in RANKINGS}
        first_cover = min((n for n, best in best_by_count.items() if best.shortfall == 0), default=len(ids))
        for count in range(len(ids) + 1):
            best = best_by_count[count]
            if count <= first_cover:
                balances = _balances(best.mask, full_mask, costs, headroom)
                frontier_rows.append({**_row(payout, best.mask, ids, full_mask, balances), 'minimax_ties': best.ties})
            largest_rank_shortfall = 0
            for game, masks in prefixes.items():
                protected_mask = masks[count]
                balances = _balances(protected_mask, full_mask, costs, headroom)
                gap = _shortfall(balances)
                largest_rank_shortfall = max(largest_rank_shortfall, gap)
                shapley_rows.append({
                    **_row(payout, protected_mask, ids, full_mask, balances),
                    'ranking': game,
                    'excess_shortfall_micro': gap - best.shortfall,
                })
            if largest_rank_shortfall == 0:
                break
    return {
        'protection.csv': (PROTECTION_FIELDS, frontier_rows),
        'protection_shapley.csv': (COMPARISON_FIELDS, shapley_rows),
    }
