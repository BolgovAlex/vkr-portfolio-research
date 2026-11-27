"""Условная продажа 100 ABT по подтвержденной цене через общий счет ВКР."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from audit_trades import HERE, PLAN, file_digest
from tools.data_foundation import s04_close_replay as engine
from tools.data_foundation import s04_joint_2020_r5_verify as verifier


def check_posting(root):
    evidence = json.loads((HERE / 'evidence.json').read_text())
    fixture = PLAN['cash_posting_fixture']
    execution, settlement, spendable = (date.fromisoformat(PLAN[key]) for key in (
        'scheduled_execution', 'settlement', 'first_spendable_open'))
    first = date(2023, 9, 28)
    signal = date.fromisoformat(PLAN['signal'])
    adjacent = date.fromisoformat(PLAN['adjacent_daily_check'])
    days = (first, signal, execution, adjacent, settlement, spendable)
    observed = {day: evidence['days'][str(day)]['fixture_market_print'] for day in (execution, adjacent)}
    key = fixture['security_id']
    assert all(row['security_id'] == key and row['closing_volume'] > 0 for row in observed.values())
    price = D(observed[execution]['price_usd'])
    quantity = D(fixture['shares_if_fully_filled'])
    bps = fixture['commission_bps']
    assert fixture['side'] == 'sell'

    calendar = root / 'research/completion/m06_settlement_extension/trade_dates.csv'
    assert file_digest(calendar) == PLAN['settlement_calendar_sha256']
    release = pd.read_csv(calendar, dtype=str).set_index('trade_date')
    assert release.at[str(execution), 'candidate_settlement_date'] == str(settlement)
    cash_access = {day: date.fromisoformat(release.at[str(day), 'candidate_first_open_with_proceeds'])
                   for day in days}
    assert cash_access[execution] == spendable

    clocks = {day: pd.Timestamp(f'{day} 20:00', tz='UTC') for day in days}
    prices = [D('100'), D('100'), price, D(observed[adjacent]['price_usd']), D('100'), D('100')]
    marks = pd.DataFrame({'nominal_close_candidate_usd': prices, 'quote_status': 'fixture'},
                         index=pd.MultiIndex.from_product([pd.DatetimeIndex(days), [key]],
                                                          names=['date', 'security_id']))
    signals = {day: pd.DataFrame({'signal_date': [pd.Timestamp(day)],
                                  'signal_at_utc': [clocks[day] + pd.Timedelta(hours=3)],
                                  'next_scheduled_session': [pd.Timestamp(next_day)]})
               for day, next_day in ((first, signal), (signal, execution))}
    plan = {'initial_capital_usd': '20000', 'first_session': str(first), 'last_session': str(spendable),
            'last_signal': str(signal), 'commission_bps_per_side': bps}
    orders = {first: ((key, quantity, D('100')),), signal: ((key, -quantity, D(0)),)}

    def fixed_orders(_first, row, *_args, **_kwargs):
        return orders[row.signal_date.iloc[0].date()]

    def fixed_orders_for_verifier(_case, _plan, row, *_args):
        return fixed_orders(None, row)

    def replay(halts, trading):
        inputs = (marks, {}, signals, clocks, cash_access, {}, halts, trading,
                  [engine.ledger.Instrument(key, fixture['ticker'])], ())
        with patch.object(engine, 'order_batch', fixed_orders):
            trace = engine.replay(plan, inputs, start=first, policy='fixture', bps=bps)
        with patch.object(verifier, 'recalculate_orders', fixed_orders_for_verifier):
            checks, daily = verifier.reconcile({}, plan, inputs, trace, {})
        assert D(checks['maximum_nav_error_usd']) == 0
        return trace, checks, daily

    execution_key = (execution, key)
    trading = {(signal, key), execution_key}
    trace, checks, daily = replay(set(), trading)
    fills = trace[2]
    trade_value = price * quantity
    fee = trade_value * D(bps) / 10000
    proceeds = trade_value - fee
    opening_cash = D(plan['initial_capital_usd']) - fills[0][2] * fills[0][3] - fills[0][4]
    assert len(fills) == 2 and fills[1] == (execution, key, -quantity, price, fee)
    assert [(row['unsettled_sales_usd'], row['settled_cash_usd']) for row in daily[2:]] == (
        [(proceeds, opening_cash)] * 3 + [(D(0), opening_cash + proceeds)])

    refusals = {}
    for halted, available, reason in (
        ({execution_key}, trading, 'source_halt_at_close'),
        (set(), trading - {execution_key}, 'no_independent_positive_volume_on_session'),
    ):
        rejected, _, rejected_daily = replay(halted, available)
        assert rejected[2] == fills[:1] and rejected[0]['refusals'] == {reason: 1}
        assert rejected_daily[-1]['position_count'] == 1
        assert all(row['unsettled_sales_usd'] == 0 for row in rejected_daily)
        refusals[reason] = rejected[0]['refusals'][reason]

    return {'evidence_scope': 'synthetic ledger replay with an observed NYSE sale price',
            'security_id': key, 'ticker': fixture['ticker'], 'sell_shares': int(quantity),
            'execution': str(execution), 'price_usd': str(price), 'gross_proceeds_usd': str(trade_value),
            'fee_usd': str(fee), 'net_proceeds_usd': str(proceeds),
            'settlement': str(settlement), 'first_spendable_open': str(spendable),
            'modeled_cash': [{key: str(row[key]) for key in (
                'date', 'unsettled_sales_usd', 'settled_cash_usd', 'nav_usd')} for row in daily[2:]],
            'independent_nav_days': checks['independent_daily_nav_marks'],
            'independent_max_nav_error_usd': str(D(checks['maximum_nav_error_usd']).normalize()),
            'refusal_controls': refusals}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = check_posting(args.root)
    if args.check and result != json.loads((HERE / 'posting.json').read_text()):
        raise SystemExit('Проводка не совпала')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
