"""Точный радиус потери знака при общих уступках по выпуску и стороне"""

import json
from collections import defaultdict
from fractions import Fraction
from math import ceil, floor


SCOPE = 'PREFIX_R25_R33'
RADII_FIELDS = (
    'fee_bp', 'variant', 'kind', 'target', 'base_micro', 'initial_sign', 'best_at_limits_oriented_micro',
    'continuous_loss_status', 'continuous_loss_radius_cents',
    'continuous_strict_status', 'continuous_strict_infimum_cents',
    'integer_loss_status', 'integer_loss_cents', 'integer_loss_previous_oriented_micro', 'integer_loss_oriented_micro',
    'integer_strict_status', 'integer_strict_cents', 'integer_strict_previous_oriented_micro',
    'integer_strict_oriented_micro', 'scope',
)
WITNESS_FIELDS = (
    'fee_bp', 'variant', 'kind', 'target', 'case', 'radius_cents', 'effect_micro', 'oriented_effect_micro',
    'concessions_and_prices_json', 'scope',
)


def _fraction_text(value):
    exact = Fraction(value)
    return f'{exact.numerator}/{exact.denominator}'


def _oriented_value(start, terms, radius):
    return start - sum(weight * min(radius, cap) for weight, cap in terms.values())


def _first_zero(start, terms):
    """По очереди пройти участки до насыщения каждого предела"""
    saturations = defaultdict(int)
    for weight, cap in terms.values():
        saturations[cap] += weight
    slope = sum(saturations.values())
    left = 0
    remaining = start
    for right in sorted(saturations):
        decrease = (right - left) * slope
        if remaining <= decrease:
            return left + Fraction(remaining, slope)
        remaining -= decrease
        slope -= saturations[right]
        left = right
    return None


def _integer_certificate(label, radius, start, terms, unavailable_status):
    keys = (
        f'integer_{label}_status', f'integer_{label}_cents',
        f'integer_{label}_previous_oriented_micro', f'integer_{label}_oriented_micro',
    )
    if radius is None:
        values = (unavailable_status, '', '', '')
    else:
        previous = _oriented_value(start, terms, radius - 1) if radius > 0 else ''
        values = ('ATTAINED', radius, previous, _oriented_value(start, terms, radius))
    return dict(zip(keys, values, strict=True))


def _witness(key, prices, terms, case, radius, start, sign):
    selected = []
    for security_id, side in sorted(terms):
        trade_key = security_id, side
        concession = min(radius, terms[trade_key][1])
        price = prices[trade_key] + (concession if side == 'BUY' else -concession)
        selected.append([security_id, side, _fraction_text(concession), _fraction_text(price)])
    value = _oriented_value(start, terms, radius)
    return {
        **key, 'case': case, 'radius_cents': _fraction_text(radius),
        'effect_micro': _fraction_text(sign * value), 'oriented_effect_micro': _fraction_text(value),
        'concessions_and_prices_json': json.dumps(selected, ensure_ascii=False, separators=(',', ':')),
    }


def _analyze_profile(key, caps, prices, profile):
    base = profile['base_micro']
    start = abs(base)
    sign = (base > 0) - (base < 0)
    weights = profile['weights']
    missing = weights.keys() - caps.keys()
    if missing:
        raise ValueError(f'Нет предела уступки для {min(missing)}')
    terms = {trade_key: (sign * weight, caps[trade_key]) for trade_key, weight in weights.items()
             if sign * weight > 0 and caps[trade_key] > 0}
    remaining_at_limits = start - sum(weight * cap for weight, cap in terms.values())
    root = _first_zero(start, terms) if start else Fraction(0)
    integer_loss = ceil(root) if root is not None else None
    strict_candidate = None
    integer_strict = None
    strict_status = 'UNREACHABLE' if sign else 'NOT_APPLICABLE'
    if root is not None and remaining_at_limits < 0:
        strict_status = 'INFIMUM'
        next_break = min(cap for _, cap in terms.values() if cap > root)
        strict_candidate = (root + next_break) / 2
        integer_strict = floor(root) + 1

    row = {
        **key, 'base_micro': base, 'initial_sign': sign,
        'best_at_limits_oriented_micro': remaining_at_limits if sign else '',
        'continuous_loss_status': 'ATTAINED' if root is not None else 'UNREACHABLE',
        'continuous_loss_radius_cents': _fraction_text(root) if root is not None else '',
        'continuous_strict_status': strict_status,
        'continuous_strict_infimum_cents': _fraction_text(root) if strict_candidate is not None else '',
        **_integer_certificate('loss', integer_loss, start, terms, 'UNREACHABLE'),
        **_integer_certificate('strict', integer_strict, start, terms, strict_status),
    }
    scenarios = (
        ('CONTINUOUS_LOSS', root), ('CONTINUOUS_STRICT', strict_candidate),
        ('INTEGER_LOSS', integer_loss), ('INTEGER_STRICT', integer_strict),
    )
    witnesses = [_witness(key, prices, terms, case, radius, start, sign)
                 for case, radius in scenarios if radius is not None]
    return row, witnesses


def analyze_radii(caps, prices, profiles_by_fee):
    """Достигнутые границы и точные свидетели для каждой ставки и разности"""
    if caps.keys() != prices.keys() or any(cap < 0 for cap in caps.values()):
        raise ValueError('Не согласованы цены и пределы уступок')
    rows = []
    witnesses = []
    for fee_bp, variants in sorted(profiles_by_fee.items()):
        for variant, profiles in variants.items():
            for target, profile in profiles.items():
                key = {'fee_bp': fee_bp, 'variant': variant, 'kind': profile['kind'], 'target': target, 'scope': SCOPE}
                row, examples = _analyze_profile(key, caps, prices, profile)
                rows.append(row)
                witnesses.extend(examples)
    return {'radii.csv': (RADII_FIELDS, rows), 'radii_witnesses.csv': (WITNESS_FIELDS, witnesses)}
