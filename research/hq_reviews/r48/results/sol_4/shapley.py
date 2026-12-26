"""Точные вклады Шепли по маскам архивной цены и лимита"""

from fractions import Fraction
from math import comb

from .inputs import MICRO, PAYOUTS, SCOPE

# Первые четыре столбца отвечают за индикаторы, последние четыре за величины
GAME_COLUMNS = {
    'H': (0, 4),
    'B': (1, 5),
    'M': (2, 6),
    'ALL_FAIL': (3, None),
    'MAX_SHORTFALL': (None, 7),
}
SHAPLEY_FIELDS = ('payout', 'condition', 'bit', 'security_id', 'indicator_shapley', 'indicator_rank',
                  'shortfall_shapley_usd', 'shortfall_rank', 'indicator_pivots_by_size', 'scope')
SIZE_FIELDS = ('predecessor_size', 'coalitions_per_issue', 'scope')
CHANGE_FIELDS = ('condition', 'bit', 'security_id', 'plan_indicator_rank', 'delay_all_indicator_rank',
                 'indicator_rank_change', 'plan_shortfall_rank', 'delay_all_shortfall_rank',
                 'shortfall_rank_change', 'scope')


def _game_values(costs, room):
    values = []
    for costs_at_mask in costs:
        shortfalls = tuple(max(0, added - remaining)
                           for added, remaining in zip(costs_at_mask, room, strict=True))
        indicators = tuple(int(shortfall > 0) for shortfall in shortfalls)
        values.append((*indicators, int(all(indicators)), *shortfalls, max(shortfalls)))
    return values


def _marginals(values, bit, issue_count):
    by_size = [[0] * len(values[0]) for _ in range(issue_count)]
    for mask, before in enumerate(values):
        if mask & bit:
            continue
        after = values[mask | bit]
        subtotals = by_size[mask.bit_count()]
        for game, (prior, following) in enumerate(zip(before, after, strict=True)):
            subtotals[game] += following - prior
    return tuple(zip(*by_size, strict=True))


def _decompose(values, coalitions_by_size):
    count = len(coalitions_by_size)
    weights = tuple(Fraction(1, count * coalitions) for coalitions in coalitions_by_size)
    marginals = tuple(_marginals(values, 1 << issue, count) for issue in range(count))
    scores = tuple(tuple(sum((delta * weight for delta, weight in zip(by_size, weights, strict=True)), Fraction())
                         for by_size in issue)
                   for issue in marginals)
    for game, (initial, terminal) in enumerate(zip(values[0], values[-1], strict=True)):
        if sum(issue[game] for issue in scores) != terminal - initial:
            raise ArithmeticError('Сумма вкладов Шепли расходится с изменением игры')
    return scores, marginals


def _ratio(value):
    return f'{value.numerator}/{value.denominator}'


def _payout_rows(payout, ids, costs, room, coalitions_by_size):
    scores, marginals = _decompose(_game_values(costs, room), coalitions_by_size)
    ranks_by_game = []
    rankings = []
    for game in range(len(scores[0])):
        order = tuple(sorted(range(len(ids)), key=lambda issue: (-scores[issue][game], ids[issue])))
        rankings.append(order)
        ranks_by_game.append({issue: rank for rank, issue in enumerate(order, 1)})

    rows = []
    for condition, (indicator, amount) in GAME_COLUMNS.items():
        for issue, security_id in enumerate(ids):
            score = scores[issue]
            rows.append(dict(
                payout=payout, condition=condition, bit=issue, security_id=security_id,
                indicator_shapley=_ratio(score[indicator]) if indicator is not None else '',
                indicator_rank=ranks_by_game[indicator][issue] if indicator is not None else '',
                shortfall_shapley_usd=_ratio(score[amount] / MICRO) if amount is not None else '',
                shortfall_rank=ranks_by_game[amount][issue] if amount is not None else '',
                indicator_pivots_by_size='|'.join(map(str, marginals[issue][indicator]))
                if indicator is not None else '',
                scope=SCOPE,
            ))
    return rows, {'ALL_FAIL': rankings[3], 'MAX_SHORTFALL': rankings[7]}


def _rank_changes(plan_rows, delay_rows):
    changes = []
    for plan, delay in zip(plan_rows, delay_rows, strict=True):
        change = {key: plan[key] for key in ('condition', 'bit', 'security_id', 'scope')}
        for metric in ('indicator', 'shortfall'):
            plan_rank = plan[f'{metric}_rank']
            delay_rank = delay[f'{metric}_rank']
            change[f'plan_{metric}_rank'] = plan_rank
            change[f'delay_all_{metric}_rank'] = delay_rank
            change[f'{metric}_rank_change'] = delay_rank - plan_rank if plan_rank != '' else ''
        changes.append(change)
    return changes


def analyze_shapley(ids, costs, headrooms):
    """Вернуть компактные таблицы и два общих рейтинга защиты для каждого режима"""

    count = len(ids)
    if not count or len(set(ids)) != count or len(costs) != 1 << count or costs[0] != (0, 0, 0):
        raise ValueError('Неверные выпуски или покрытие масок для Шепли')
    if set(headrooms) != set(PAYOUTS):
        raise ValueError('Для Шепли нужны PLAN и DELAY_ALL')

    coalitions_by_size = tuple(comb(count - 1, size) for size in range(count))
    rows = {}
    rankings = {}
    for payout in PAYOUTS:
        rows[payout], rankings[payout] = _payout_rows(payout, ids, costs, headrooms[payout], coalitions_by_size)
    sizes = [dict(predecessor_size=k, coalitions_per_issue=coalitions, scope=SCOPE)
             for k, coalitions in enumerate(coalitions_by_size)]
    tables = {
        'shapley.csv': (SHAPLEY_FIELDS, [*rows['PLAN'], *rows['DELAY_ALL']]),
        'shapley_sizes.csv': (SIZE_FIELDS, sizes),
        'shapley_rank_changes.csv': (CHANGE_FIELDS, _rank_changes(rows['PLAN'], rows['DELAY_ALL'])),
    }
    return tables, rankings
