"""Decompose accepted paired log growth and omit one completed month at a time."""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from math import fsum
from pathlib import Path


HERE = Path(__file__).resolve().parent
PRIOR = {
    'reachable_guard_forecast_weight_interaction': '35dfa156893c11a1e02e62916102f5491238fd31df80baf306c7d39cf4a0b692',
    'reachable_guard_forecast_weight_interaction_2019': '913dcda6a743c00ea9c7996bccd42fc197a9a1ff260d68743776e44a33958531',
}
EFFECTS = ('boosted', 'average', 'interaction')
TOLERANCE = 1e-12


def annual_effects(group, interaction_field):
    return {**group['kelly_minus_equal'], 'interaction': group[interaction_field]}


def monthly_effects(aligned_paths, weights, interaction_field):
    fields = {
        'boosted': 'kelly_minus_equal_boosted',
        'average': 'kelly_minus_equal_average',
        'interaction': interaction_field,
    }
    months = []
    for aligned in zip(*aligned_paths, strict=True):
        boundaries = {(row['start'], row['end']) for row in aligned}
        if len(boundaries) != 1:
            raise ValueError('Пути не совпали по границам месяца')
        start, end = boundaries.pop()
        effects = {
            effect: fsum(weight * row[field] for weight, row in zip(weights, aligned, strict=True))
            for effect, field in fields.items()
        }
        if abs(effects['average'] - effects['boosted'] - effects['interaction']) > TOLERANCE:
            raise ValueError(f'Не сходится разность месячных эффектов {start} - {end}')
        months.append((start, end, effects))
    if len(months) != 12 or any(left[1] != right[0] for left, right in zip(months, months[1:])):
        raise ValueError('Нет полного последовательного года')
    return months


def sign(value):
    return int(value > TOLERANCE) - int(value < -TOLERANCE)


def summarize(months, annual):
    summary = {}
    for effect in EFFECTS:
        total = annual[effect]
        values = {end: effects[effect] for _, end, effects in months}
        if abs(fsum(values.values()) - total) > TOLERANCE:
            raise ValueError(f'Месячные вклады не сходятся с годовым эффектом {effect}')
        omitted = {day: total - value for day, value in values.items()}
        low = min(omitted, key=omitted.__getitem__)
        high = max(omitted, key=omitted.__getitem__)
        direction = sign(total)
        summary[effect] = {
            'annual_bp': total * 10000,
            'remainder_min_bp': omitted[low] * 10000,
            'remainder_min_omitted_month_end': low,
            'remainder_max_bp': omitted[high] * 10000,
            'remainder_max_omitted_month_end': high,
            'opposite_sign_omitted_month_ends': [day for day, value in omitted.items()
                                                 if direction * sign(value) == -1],
            'zero_omitted_month_ends': [day for day, value in omitted.items() if sign(value) == 0],
        }
    return summary


def calculate():
    receipts = []
    for module, digest in PRIOR.items():
        raw = (HERE.parent / module / 'result.json').read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f'Ревизия квитанции изменилась {module}')
        receipts.append(json.loads(raw))
    original, year_2019 = receipts
    if original['status'] != 'complete' or year_2019['state'] != 'complete':
        raise ValueError('Не все годовые сравнения завершены')
    comparison = original['comparison']
    paths = comparison['paths']
    m04_weights = original['setup']['market_weights']
    weights = [float(Fraction(value)) for value in m04_weights.values()]
    if len(weights) != 3 or abs(fsum(weights) - 1) > TOLERANCE:
        raise ValueError('Неверные веса путей М04')
    annual_m04 = annual_effects(comparison['groups']['M04'], 'log_growth_interaction')
    annual_2021 = annual_effects(comparison['groups']['2021'], 'log_growth_interaction')
    annual_2019 = annual_effects(year_2019['comparison'], 'interaction_log_growth')

    field = 'monthly_log_growth_interaction'
    return {
        'inputs_sha256': PRIOR,
        'months_per_group': 12,
        'm04_path_weights': m04_weights,
        'groups': {
            'M04': summarize(monthly_effects([paths[key]['months'] for key in m04_weights], weights, field),
                             annual_m04),
            '2021': summarize(monthly_effects([paths['2021']['months']], [1], field), annual_2021),
            '2019': summarize(monthly_effects([year_2019['comparison']['months']], [1], 'interaction_log_growth'),
                              annual_2019),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if result != (HERE / 'result.json').read_text(encoding='utf-8'):
            raise SystemExit('Чувствительность не совпала с квитанцией')
        print('Совпали 36 исключений месяца и три годовых сравнения')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
