"""Проверка отсечки CPI, удержания, FIFO и расчетов на искусственной книге."""

import csv
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
for candidate in (HERE, HERE.parent, HERE.parent / 'early_spy'):
    if (candidate / 'early_experiment.py').is_file():
        sys.path.insert(0, str(candidate))
        break
else:
    raise RuntimeError('Рядом должен быть early_experiment.py')

from early_experiment import load_period, simulate


def write_csv(path, data):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


def check_book():
    quotations = {
        '2010-12-31': 100, '2011-01-03': 100, '2011-01-14': 100, '2011-01-31': 110,
        '2011-02-01': 107, '2011-02-02': 107, '2011-02-03': 107, '2011-02-04': 107,
        '2011-02-28': 105, '2011-12-30': 104,
    }
    months = {'2010-12-31': '2010-11', '2011-01-31': '2010-12',
              '2011-02-28': '2011-01', '2011-12-30': '2011-11'}
    with TemporaryDirectory(prefix='vkr_early_spy_check_') as temporary:
        root = Path(temporary)
        write_csv(root / 'prices.csv', [
            {'date': day, 'close_usd': price, 'provider_volume': 100000, 'known_close_at_utc': day + 'T22:00:00+00:00'}
            for day, price in quotations.items()
        ])
        write_csv(root / 'dividends.csv', [
            {'cusip': '78462F103', 'ex_date': '2011-01-14', 'pay_date': '2011-02-02', 'gross_dividend_per_share': '1'},
        ])
        source = [
            {'as_of': day, 'observation_month': month, 'index': '100',
             'vintage_date': (date.fromisoformat(day) - timedelta(days=1)).isoformat()}
            for day, month in months.items()
        ]
        write_csv(root / 'cpi_as_of.csv', source)
        early = load_period(root, min(quotations), max(quotations), False)
        assert not early.actual_cpi and 'cpi_actual.csv' not in early.receipts

        def choose(signal):
            return (D(10000) if signal.month == 0 else D(0)), {}

        baseline = simulate(early, choose, evaluate_real=False)
        assert baseline['terminal_real_usd'] is None and baseline['goal_met'] is None
        later = replace(early, actual_cpi={day[:7]: D(100) for day in months})
        result = simulate(later, choose)
        assert baseline['days'] == result['days']
        buy, sell = result['fills']
        assert (buy['date'], buy['shares'], buy['fee']) == ('2011-01-03', D(100), D(10))
        assert (sell['date'], sell['shares'], sell['fee'], sell['fifo_gain']) == ('2011-02-01', D(-100), D('10.70'), D('679.30'))
        assert (sell['settlement_date'], sell['settlement_sessions']) == ('2011-02-04', 3)
        days = {item['date']: item for item in result['days']}
        assert days['2011-01-14']['dividend_receivable'] == D(85)
        assert days['2011-02-03']['cash'] == D(91075)
        assert days['2011-02-03']['sales_receivable'] == D('10689.30')
        assert days['2011-02-04']['cash'] == D('101764.30')
        assert result['received_dividends'][0]['tax'] == D(15)
        assert result['taxes'][-1]['capital_gain_tax'] == D('88.309')
        assert result['terminal_real_usd'] == D('103675.991')

        source[0]['vintage_date'] = source[0]['as_of']
        write_csv(root / 'cpi_as_of.csv', source)
        try:
            load_period(root, min(quotations), max(quotations), False)
        except AssertionError:
            pass
        else:
            raise AssertionError('Принят выпуск CPI с датой сигнала')


if __name__ == '__main__':
    check_book()
    print('Отсечка CPI, FIFO, комиссия, право на дивиденд и T+3 проверены')
