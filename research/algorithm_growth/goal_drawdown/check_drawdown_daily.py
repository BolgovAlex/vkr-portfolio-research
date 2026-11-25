"""Причинная проверка дневного watermark и перехода T+5 на T+3."""

from decimal import Decimal as D
from pathlib import Path
import sys
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
for filenames, directories in (
    ('daily_spy.py', ('early_spy', 'goal_early_spy')),
    ('drawdown_guard.py', ('drawdown', 'goal_drawdown')),
):
    for folder in directories:
        candidate = HERE.parent / folder
        if (candidate / filenames).is_file():
            sys.path.insert(0, str(candidate))
            break
    else:
        raise RuntimeError(f'Не найден {filenames}')

from daily_spy import Tape, calendar_settlement, simulate, stock_order
from drawdown_guard import Guard, guard_daily


def check_daily():
    signals = ('1995-01-31', '1995-02-28', '1995-05-31', '1995-06-30', '1995-07-31')
    dates = ('1995-01-31', '1995-02-01', '1995-02-28',
             '1995-05-31', '1995-06-01', '1995-06-02', '1995-06-05', '1995-06-06', '1995-06-07', '1995-06-08',
             '1995-06-30', '1995-07-03', '1995-07-05', '1995-07-06', '1995-07-07', '1995-07-31')
    tape = Tape({day: {'close_usd': '95' if day == '1995-02-28' else '100',
                       'provider_volume': '10000', 'known_close_at_utc': day + 'T22:00:00+00:00'}
                 for day in dates}, {}, signals, dict.fromkeys(signals, D(100)),
                {day[:7]: D(100) for day in signals}, {})
    config = Guard(D('.20'), D('.85'), D('1.15'), D('.001'), 2)
    game = SimpleNamespace(quantum=10, collateral=1000, levels=7)
    signal_ratios = []

    def plan(signal):
        signal_ratios.append((signal.date, signal.watermark_ratio, signal.nav))
        proposed = D([20000, 20000, 10000, 0][signal.month])
        current = D([0, 20000, 20000, 10000][signal.month])
        return proposed, {'target_real_usd': proposed, 'prior_model_exposure_usd': current}

    book = simulate(tape, guard_daily(plan, game, config, stock_order))
    assert signal_ratios[1] == ('1995-02-28', D('.9898'), D('99980'))
    assert calendar_settlement('1995-06-06') == 5 and calendar_settlement('1995-06-07') == 3
    orders = book['orders']
    assert orders[1]['keep_current_lots'] and orders[1]['status'] == 'no_executable_order'
    assert orders[1]['signal_watermark_ratio'] == D('.9898')
    assert all(not order['guard_overrode'] for order in orders)
    buy, old, new = book['fills']
    assert (buy['shares'], old['shares'], new['shares']) == (200, -100, -100)
    assert (old['date'], old['settlement_date'], old['settlement_sessions']) == ('1995-06-01', '1995-06-08', 5)
    assert (new['date'], new['settlement_date'], new['settlement_sessions']) == ('1995-07-03', '1995-07-07', 3)
    days = {row['date']: row for row in book['days']}
    for earlier, settled in (('1995-06-07', '1995-06-08'), ('1995-07-06', '1995-07-07')):
        assert days[earlier]['sales_receivable'] == D('9990')
        assert days[settled]['sales_receivable'] == 0
        assert days[settled]['cash'] - days[earlier]['cash'] == D('9990')
    assert book['broker_fees_usd'] == 40


if __name__ == '__main__':
    check_daily()
    print('Watermark на сигнале, равенство заявок, удержание и переход T+5/T+3 проверены')
