"""Measure paired log-growth stability across two separately restarted 2020/2021 books."""

import argparse
import json
from pathlib import Path

import numpy as np

from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
BASE_2020 = MOP / 'nominal_backtest/result.json'
RISK_2020 = MOP / 'nominal_backtest/slippage_sensitivity/result.json'
BASE_2021 = MOP / 'transfer_annual_2021/result.json'
PAIRS = {
    'forecast': ('boosted_standard', 'historical_standard'),
    'orders': ('boosted_risk_10bp', 'boosted_standard'),
}
BLOCKS = (1, 3, 6)
REPEATS = 32768


def nav_lookup(book):
    daily = {row['date']: float(row['nav_usd']) for row in book['daily']}
    if len(daily) != len(book['daily']) or any(not np.isfinite(nav) or nav <= 0 for nav in daily.values()):
        raise ValueError('Некорректные или повторные наблюдения NAV')
    return daily


def paired_months(a, b):
    a_nav, b_nav = nav_lookup(a), nav_lookup(b)
    signals = sorted(a['signals'])
    if (a_nav.keys() != b_nav.keys() or set(signals) != set(b['signals']) or len(signals) != 12
            or signals[0] != min(a_nav) or not set(signals) <= set(a_nav)
            or a_nav[min(a_nav)] != b_nav[min(b_nav)] or a_nav[min(a_nav)] != 100000):
        raise ValueError('Календарь, сигналы или начальный капитал расходятся')
    boundaries = [*signals, max(a_nav)]
    relatives = np.log([a_nav[day] / b_nav[day] for day in boundaries])
    effects = np.diff(relatives)
    scalar = a['summary']['log_growth'] - b['summary']['log_growth']
    if abs(float(effects.sum()) - scalar) > 2e-12:
        raise ValueError('Месячные разности не сложились в годовую')
    return boundaries, effects


def bootstrap_indexes():
    rng = np.random.default_rng(20261210)
    for size in BLOCKS:
        starts = rng.integers(0, 12, (2, REPEATS, 12 // size, 1))
        indexes = (starts + np.arange(size)) % 12
        yield size, indexes.reshape((2, REPEATS, 12))


def summarize(a, b, indices):
    values = np.vstack((a, b))
    annual = values.sum(axis=1)
    remaining_eleven = (annual[:, None] - values) * (12 / 11)
    intervals = {}
    for size, index in indices.items():
        sampled = np.take_along_axis(values[:, None, :], index, axis=2)
        refits = sampled.sum(axis=2).mean(axis=0)
        intervals[str(size)] = np.quantile(refits, [0.025, 0.975]).tolist()
    return {
        'annual_differences': annual.tolist(), 'mean_annual_difference': float(annual.mean()),
        'positive_months': (values > 0).sum(axis=1).tolist(),
        'leave_one_month_out_annualized': [[float(row.min()), float(row.max())] for row in remaining_eleven],
        'bootstrap_95_conditional_for_equal_year_mean': intervals,
    }


def calculate():
    first = load_json(BASE_2020)['branches'] | {'boosted_risk_10bp': load_json(RISK_2020)['branch']}
    second = load_json(BASE_2021)['books']
    if any(second[key]['status'] != 'complete' for pair in PAIRS.values() for key in pair):
        raise ValueError('Для оценки нужны общие полные книги 2021')
    indexes = dict(bootstrap_indexes())
    result = {}
    for key, (after, before) in PAIRS.items():
        days_2020, values_2020 = paired_months(first[after], first[before])
        days_2021, values_2021 = paired_months(second[after], second[before])
        result[key] = summarize(values_2020, values_2021, indexes) | {
            'monthly_pair_log_growth': {'2020': dict(zip(days_2020[1:], values_2020.tolist(), strict=True)),
                                        '2021': dict(zip(days_2021[1:], values_2021.tolist(), strict=True))},
        }
    return {
        'inputs': [file_info(path) for path in (BASE_2020, RISK_2020, BASE_2021,
                                               HERE / 'PROTOCOL.md', Path(__file__))],
        'calendar_year_order': [2020, 2021], 'bootstrap_repeats': REPEATS, 'pairs': result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Проверка устойчивости двух календарей разошлась с квитанцией\n')
    else:
        print('Проверка устойчивости двух календарей совпала')


if __name__ == '__main__':
    main()
