"""Repeat the paired forecast and package comparisons on 2019, 2020 and 2021."""

import argparse
import json
from pathlib import Path

import numpy as np

from research.mop_dynamic_policy.paired_calendar_robustness.run import (
    BASE_2020, BASE_2021, BLOCKS, PAIRS, REPEATS, RISK_2020, paired_months,
)
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASE_2019 = HERE.parent / 'transfer_annual_2019/result.json'


def calculate():
    first = load_json(BASE_2019)['books']
    middle = load_json(BASE_2020)['branches'] | {'boosted_risk_10bp': load_json(RISK_2020)['branch']}
    last = load_json(BASE_2021)['books']
    years = {2019: first, 2020: middle, 2021: last}
    rng = np.random.default_rng(20261210)
    indexes = {}
    for size in BLOCKS:
        starts = rng.integers(0, 12, (3, REPEATS, 12 // size, 1))
        indexes[size] = ((starts + np.arange(size)) % 12).reshape(3, REPEATS, 12)
    comparisons = {}
    for key, (left, right) in PAIRS.items():
        if any(book[name].get('status', 'complete') != 'complete'
               for book in years.values() for name in (left, right)):
            raise ValueError('Сравнение требует три одинаковых годовых горизонта')
        monthly = {}
        for year, book in years.items():
            boundaries, effects = paired_months(book[left], book[right])
            monthly[year] = dict(zip(boundaries[1:], effects.tolist(), strict=True))
        values = np.array([list(month.values()) for month in monthly.values()])
        annual = values.sum(axis=1)
        intervals = {}
        for size, index in indexes.items():
            samples = np.take_along_axis(values[:, None, :], index, axis=2)
            average = samples.sum(axis=2).mean(axis=0)
            intervals[str(size)] = np.quantile(average, [.025, .975]).tolist()
        comparisons[key] = {
            'annual_pair_log_growth': dict(zip(years, annual.tolist(), strict=True)),
            'mean_annual_pair_log_growth': float(annual.mean()),
            'months_positive': dict(zip(years, (values > 0).sum(axis=1).tolist(), strict=True)),
            'mean_annual_without_year': dict(zip(years, ((annual.sum() - annual) / 2).tolist(), strict=True)),
            'bootstrap_95_conditional_for_equal_year_mean': intervals,
            'monthly_pair_log_growth': monthly,
        }
    return {
        'inputs': [file_info(path) for path in (BASE_2019, BASE_2020, RISK_2020, BASE_2021,
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'months': 36, 'bootstrap_repeats': REPEATS, 'pairs': comparisons,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Парные эффекты трех календарей разошлись с квитанцией\n')
    else:
        print('Парные эффекты трех календарей совпали')


if __name__ == '__main__':
    main()
