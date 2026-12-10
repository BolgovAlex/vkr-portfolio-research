"""Reproduce the exact negative-moment comparison across execution-information partitions."""

import argparse
from fractions import Fraction as F
from itertools import product
import json
from pathlib import Path

from tools.stage_close.s03 import file_info


HERE = Path(__file__).resolve().parent
POWER = 20
BUDGET = F('1.130049641994071')
PROBABILITIES = (F(1, 4),) * 4
RETURNS = (
    (F('0.04'), F('-0.025')),
    (F('-0.02'), F('0.03')),
    (F('-0.025'), F('0.04')),
    (F('0.03'), F('-0.02')),
)
QUANTITIES = (3, 4)
PARTITIONS = {
    'constant_information': ((0, 1, 2, 3),),
    'two_observed_cells': ((0, 1), (2, 3)),
    'full_path_information': ((0,), (1,), (2,), (3,)),
}


def row_moment(row, execution):
    ratio = 1 + sum(change * F(filled, quantity)
                    for change, filled, quantity in zip(RETURNS[row], execution, QUANTITIES, strict=True))
    if ratio <= 0:
        raise ValueError('Необходим положительный капитал на всем прямоугольнике')
    return ratio ** -POWER


def bound_for(partition, candidate_fills):
    results = []
    for cell in partition:
        value, choice = max(
            (sum(PROBABILITIES[row] * row_moment(row, fill) for row in cell), fill)
            for fill in candidate_fills
        )
        results.append({'scenarios': cell, 'worst_allowed_fill': choice, 'weighted_moment': value})
    return sum(row['weighted_moment'] for row in results), results


def calculate():
    vertices = list(product(*((0, limit) for limit in QUANTITIES)))
    all_legal = list(product(*(range(limit + 1) for limit in QUANTITIES)))
    results = {}
    values = []
    for name, partition in PARTITIONS.items():
        seen = sorted(row for cell in partition for row in cell)
        if seen != list(range(len(RETURNS))):
            raise ValueError('Нужно разбиение всех рыночных исходов')
        value, cells = bound_for(partition, vertices)
        exact, _ = bound_for(partition, all_legal)
        if value != exact:
            raise ValueError('Перебор вершин и целой сетки разошелся')
        values.append(value)
        results[name] = {
            'negative_moment': value, 'negative_moment_decimal': float(value),
            'within_step_budget': value <= BUDGET, 'cells': cells,
        }
    if not 1 < values[0] < values[1] < BUDGET < values[2]:
        raise ValueError('Контрольный пример должен разделять классы информации')
    return {
        'inputs': [file_info(path) for path in (HERE / 'METHOD.md', HERE / 'PROTOCOL.md', Path(__file__))],
        'power': POWER, 'budget': float(BUDGET), 'scenario_probabilities': PROBABILITIES,
        'full_order_contributions': RETURNS, 'allowed_units': QUANTITIES,
        'integer_fill_vectors': len(all_legal), 'vertex_vectors': len(vertices), 'partitions': results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Проверка информационных классов разошлась с квитанцией\n')
    else:
        print('Границы трех информационных классов совпали')


if __name__ == '__main__':
    main()
