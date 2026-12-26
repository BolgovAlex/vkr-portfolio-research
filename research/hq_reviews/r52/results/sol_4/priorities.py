"""Гарантии по префиксам уже зафиксированных очередей"""

import json

from .certificates import counterexample, margin, minimum_keys, value_at
from .inputs import SCOPE


NEG_INF = 'NEG_INF'
NO_STRICT_SIGN = 'NO_STRICT_SIGN'
PRIORITY_FIELDS = ('mode', 'queue', 'claim', 'initial_sign', 'status', 'first_sufficient_prices',
                   'minimum_prices', 'excess_requests', 'last_price_key', 'last_symbol', 'scope')
PREFIX_FIELDS = ('mode', 'queue', 'prefix_prices', 'last_price_key', 'scope')
WITNESS_FIELDS = ('mode', 'queue', 'status', 'claim', 'minimum_prices', 'first_sufficient_prices',
                  'excess_requests', 'preceding_prefix_prices', 'confirming_key', 'confirming_symbol',
                  'fixed_price_keys', 'preceding_margin_micro', 'witness_value_micro',
                  'witness_oriented_micro', 'price_vector_json', 'scope')


def _prefix_margins(prices, claims, order, mode, mode_status):
    first_sufficient = {}
    prefixes = []
    fixed = set()

    for size in range(len(order) + 1):
        last_key = order[size - 1] if size else ''
        if size:
            fixed.add(last_key)
        row = dict(prefix_prices=size, last_price_key=last_key)
        for claim_id, claim in claims.items():
            field = f'{claim_id}_margin_micro'
            if mode_status != 'OK':
                row[field] = mode_status
                continue
            if claim['sign'] == 0:
                row[field] = NO_STRICT_SIGN
                continue
            lower = margin(claim, prices, mode, fixed)
            row[field] = NEG_INF if lower is None else lower
            if lower is not None and lower > 0:
                first_sufficient.setdefault(claim_id, size)
        prefixes.append(row)

    return prefixes, first_sufficient


def _summaries(prices, claims, order, mode_status, minima, first_sufficient):
    summaries = []
    for claim_id, claim in claims.items():
        row = dict(claim=claim_id, initial_sign=claim['sign'], status=mode_status,
                   first_sufficient_prices='', minimum_prices='', excess_requests='',
                   last_price_key='', last_symbol='')
        if mode_status == 'OK' and claim['sign'] == 0:
            row['status'] = NO_STRICT_SIGN
        elif mode_status == 'OK':
            first = first_sufficient.get(claim_id)
            minimum = minima.get(claim_id)
            if first is None or minimum is None or first < minimum:
                raise ValueError(f'Некорректная сверка очереди и минимума для {claim_id}')
            key = order[first - 1] if first else ''
            row.update(status='GUARANTEED', first_sufficient_prices=first, minimum_prices=minimum,
                       excess_requests=first - minimum, last_price_key=key,
                       last_symbol=prices[key]['symbol'] if key else '')
        summaries.append(row)
    return summaries


def _largest_loss_witness(prices, claims, order, mode, mode_status, prefixes, summaries):
    row: dict[str, int | str] = dict.fromkeys(WITNESS_FIELDS, '')
    if mode_status != 'OK':
        return {**row, 'status': mode_status}

    proved = [item for item in summaries if item['status'] == 'GUARANTEED']
    if not proved:
        return {**row, 'status': NO_STRICT_SIGN}
    with_predecessor = [item for item in proved if item['first_sufficient_prices'] > 0]
    if not with_predecessor:
        return {**row, 'status': 'NO_PRECEDING_PREFIX'}

    best = min(with_predecessor, key=lambda item: (-item['excess_requests'], item['claim']))
    claim_id = best['claim']
    claim = claims[claim_id]
    preceding = best['first_sufficient_prices'] - 1
    fixed = set(order[:preceding])
    vector = counterexample(claim, prices, mode, fixed)
    actual = value_at(claim, vector)
    oriented = claim['sign'] * actual
    if oriented > 0:
        raise ValueError(f'Вектор сохраняет строгий знак для {claim_id}')
    row.update(status='WITNESS', claim=claim_id, minimum_prices=best['minimum_prices'],
               first_sufficient_prices=best['first_sufficient_prices'], excess_requests=best['excess_requests'],
               preceding_prefix_prices=preceding, confirming_key=best['last_price_key'],
               confirming_symbol=best['last_symbol'], fixed_price_keys=' '.join(sorted(fixed)),
               preceding_margin_micro=prefixes[preceding][f'{claim_id}_margin_micro'],
               witness_value_micro=actual, witness_oriented_micro=oriented,
               price_vector_json=json.dumps(vector, sort_keys=True, separators=(',', ':')))
    return row


def analyze_priorities(prices, claims, queues, modes):
    """Вернуть сводку затрат, все границы префиксов и худшие примеры"""

    for name, order in queues.items():
        if len(order) != len(prices) or set(order) != prices.keys():
            raise ValueError(f'Очередь {name} должна содержать все ключи цены ровно по одному разу')

    priorities = []
    all_prefixes = []
    witnesses = []
    for mode, mode_status in modes.items():
        minima = {}
        if mode_status == 'OK':
            for claim_id, claim in claims.items():
                if claim['sign'] != 0:
                    keys = minimum_keys(claim, prices, mode)
                    if keys is not None:
                        minima[claim_id] = len(keys)
        for queue, order in queues.items():
            context = dict(mode=mode, queue=queue, scope=SCOPE)
            prefixes, first_sufficient = _prefix_margins(prices, claims, order, mode, mode_status)
            summaries = _summaries(prices, claims, order, mode_status, minima, first_sufficient)
            witness = _largest_loss_witness(prices, claims, order, mode, mode_status, prefixes, summaries)
            priorities.extend({**context, **row} for row in summaries)
            all_prefixes.extend({**context, **row} for row in prefixes)
            witnesses.append({**witness, **context})

    return {
        'priorities.csv': (PRIORITY_FIELDS, priorities),
        'priority_prefixes.csv': (PREFIX_FIELDS + tuple(f'{claim_id}_margin_micro' for claim_id in claims), all_prefixes),
        'priority_witnesses.csv': (WITNESS_FIELDS, witnesses),
    }
