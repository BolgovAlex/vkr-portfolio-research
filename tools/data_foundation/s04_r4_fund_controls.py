"""Repeat the nominal Close ledger on the isolated 2020 Treasury allocations."""

from datetime import date
from decimal import localcontext
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import ROOT, file_info, save_json


OUT = ROOT / 'research/stages/s04/evidence_r4/funds'
QUOTES = OUT / 'quotes_2020.csv'
TERMS = OUT / 'distributions.csv'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
START = date(2019, 12, 31)
END = date(2020, 12, 31)
FUNDS = {'SHY': 'CUSIP.464287457', 'IEF': 'CUSIP.464287440'}
FEE_BPS = '3'
D = engine.D


def fund_inputs(ticker, quotes, terms, calendar, releases):
    key = FUNDS[ticker]
    marks = quotes.loc[quotes.symbol.eq(ticker)].set_index('date', verify_integrity=True).sort_index()
    assert marks.index.equals(calendar.index) and len(marks) == 254
    assert marks.security_id.eq(key).all() and marks.close_usd.gt(0).all() and marks.volume_shares.gt(0).all()
    assert marks.source.eq('nasdaq_historical').all() and marks.close_scope.eq('close_last').all()
    day_trade = {(day.date(), key) for day in marks.index}
    marks = marks.assign(nominal_close_candidate_usd=marks.close_usd).set_index('security_id', append=True)
    payouts = terms.loc[terms.symbol.eq(ticker)]
    assert len(payouts) == 12 and payouts.security_id.eq(key).all() and not payouts.ex_date.duplicated().any()
    assert payouts.ex_date.isin(calendar.index).all() and payouts.nominal_amount.gt(0).all()
    assert payouts.pay_date.ge(payouts.record_date).all() and payouts.record_date.ge(payouts.ex_date).all()
    assert payouts.pay_date.le(pd.Timestamp(END)).all() and payouts.broker_credit_date.isna().all()
    actions = {}
    for row in payouts.itertuples(index=False):
        actions[row.ex_date.date()] = {key: SimpleNamespace(
            security_id=key, cash_failure=False, basis_failure=False, split_ratio=1,
            cash_usd=row.nominal_amount, payable_on=row.pay_date, event_evidence=row.source_url,
        )}
    decisions = {}
    for day in calendar.loc[:'2020-11-30'].query('is_month_end').index:
        following = calendar.index[calendar.index.get_loc(day) + 1]
        decisions[day.date()] = pd.DataFrame({
            'next_scheduled_session': [following], 'security_id': [key],
            'signal_at_utc': [calendar.at[day, 'signal_at_utc']],
            'close_nominal_candidate_usd': [marks.at[(day, key), 'nominal_close_candidate_usd']],
        })
    assert len(decisions) == 12
    clocks = {day.date(): stamp for day, stamp in calendar.close_at_utc.items()}
    return (marks, actions, decisions, clocks, releases, {}, set(), day_trade,
            [engine.ledger.Instrument(key, key)], ())


def verify(trace, inputs):
    result, orders, fills, daily = trace
    marks, actions, *_ = inputs
    cash, units, pending = D('100000'), D(0), {}
    total_payout, total_fee, max_error = D(0), D(0), D(0)
    trades = {row[0]: row for row in fills}
    assert len(trades) == len(fills) and result['daily_marks'] == len(daily) == 254
    assert result['unknown'] is None
    released = 0
    for day, reported, _, _ in daily:
        if units and day in actions:
            event = next(iter(actions[day].values()))
            pending[day] = (event.payable_on.date(), units * D(str(event.cash_usd)))
        price = D(str(marks.loc[pd.Timestamp(day)].iloc[0].nominal_close_candidate_usd))
        if day in trades:
            _, _, delta, trade_price, fee = trades[day]
            assert price == trade_price and fee == abs(delta * price) * D(FEE_BPS) / 10000
            units += delta
            cash -= delta * price + fee
            total_fee += fee
        for key in [key for key, (pay, _) in pending.items() if pay <= day]:
            _, amount = pending.pop(key)
            cash += amount
            total_payout += amount
            released += 1
        nav = cash + units * price + sum(amount for _, amount in pending.values())
        max_error = max(max_error, abs(nav - reported))
    assert max_error < D('0.00000001') and not pending
    assert total_fee == D(result['total_fees_usd'])
    return {'ex_date_records': len(actions), 'paid_claims_for_held_units': released,
            'modeled_cash_distributions_usd': str(total_payout), 'fees_usd': str(total_fee),
            'terminal_nav_usd': str(nav), 'independent_nav_marks': len(daily),
            'maximum_nav_error_usd': str(max_error), 'decision_batches': len(orders)}


def main():
    quotes = pd.read_csv(QUOTES, parse_dates=['date'])
    terms = pd.read_csv(TERMS, parse_dates=['ex_date', 'record_date', 'pay_date']).query('ex_date >= "2020-01-01"')
    assert set(quotes.symbol) == set(terms.symbol) == set(FUNDS)
    calendar = pd.read_csv(CALENDAR, parse_dates=['date'],
                           usecols=['date', 'close_at_utc', 'is_month_end', 'signal_at_utc'])
    calendar = calendar.set_index('date').loc[str(START):str(END)]
    for name in ('close_at_utc', 'signal_at_utc'):
        calendar[name] = pd.to_datetime(calendar[name], utc=True, format='mixed')
    settlement = pd.read_csv(engine.RELEASES, usecols=['trade_date', 'candidate_first_open_with_proceeds'])
    releases = dict(zip(pd.to_datetime(settlement.trade_date).dt.date,
                        pd.to_datetime(settlement.candidate_first_open_with_proceeds).dt.date, strict=True))
    plan = {'last_session': str(END), 'last_signal': '2020-11-30', 'initial_capital_usd': '100000',
            'controls': {'fund_only': 1}, 'limit_band': '0.05', 'risky_weight': '0.10'}
    results, rows = {}, []
    sensitivity = None
    with localcontext() as ctx:
        ctx.prec = 40
        for ticker in FUNDS:
            inputs = fund_inputs(ticker, quotes, terms, calendar, releases)
            settings = dict(start=START, policy='fund_only', bps=FEE_BPS)
            result = engine.replay(plan, inputs, **settings)
            results[ticker] = {'ledger': result[0], 'check': verify(result, inputs)}
            first = result[2][0]
            changed = engine.replay(plan, inputs, **settings, mutation=(first[0], first[1]))
            assert result[1][0] == changed[1][0] and first not in changed[2]
            conflicts = quotes.loc[quotes.symbol.eq(ticker) & quotes.quote_status.eq('conditional_mark_conflict')]
            if not conflicts.empty:
                assert ticker == 'IEF' and len(conflicts) == 1
                row = conflicts.iloc[0]
                marks = inputs[0]
                marks.at[(row.date, row.security_id), 'nominal_close_candidate_usd'] = row.yahoo_close_usd
                alternate = engine.replay(plan, inputs, **settings)
                marks.at[(row.date, row.security_id), 'nominal_close_candidate_usd'] = row.close_usd
                assert result[1:3] == alternate[1:3]
                difference = [(before[0], before[1] - after[1])
                              for before, after in zip(result[3], alternate[3], strict=True)
                              if before != after]
                assert len(difference) == 1 and difference[0][0] == row.date.date()
                assert result[3][-1] == alternate[3][-1]
                sensitivity = {'symbol': ticker, 'date': str(difference[0][0]),
                               'change_to_only_daily_nav_usd': str(difference[0][1]),
                               'terminal_nav_change_usd': '0.00', 'orders_and_fills_unchanged': True}
            rows.extend((ticker, day, str(nav), count, pending) for day, nav, count, pending in result[3])
    assert sensitivity is not None
    output = OUT / 'control_account_2020.csv'
    pd.DataFrame(rows, columns=['symbol', 'date', 'nav_usd', 'positions', 'receivables']).to_csv(output, index=False)
    save_json(OUT / 'control_replay_2020.json', {
        'start': str(START), 'end': str(END), 'plan': plan, 'fee_bps_per_side': FEE_BPS,
        'evidence_scope': 'Nasdaq Close/Last and volume; issuer payable-date cash simulation',
        'strict_execution_certified': False, 'investor_taxes_and_cash_interest_modeled': False,
        'price_mutation_left_first_orders_unchanged': True, 'runs': results, 'close_conflict_sensitivity': sensitivity,
        'inputs': [file_info(path) for path in (QUOTES, TERMS, engine.RELEASES, CALENDAR)],
        'code': [file_info(Path(__file__)), file_info(Path(engine.__file__))], 'output': file_info(output),
    })
    print({ticker: value['check'] for ticker, value in results.items()})


if __name__ == '__main__':
    main()
