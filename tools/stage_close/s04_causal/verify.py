"""Verify removal of future inputs and the separately sourced FDX case."""

from collections import defaultdict
from decimal import Decimal as D
import json
from pathlib import Path

import pandas as pd
from pandas.testing import assert_frame_equal

from integration import corporate_events_i1 as B
from integration.event_research_i2 import FractionalResearchLedger
from tools.stage_close.s04_check import calendar as execution_calendar, moment_price
from tools.stage_close.s04_execution import NextOpen
from tools.stage_close.s04_causal.build import (
    FILES, OHLC, OUT, ROOT, build_signals, digest, inputs, outcome_diagnostics,
)


FDX = 'US31428X1063'
CASE_START, CASE_END = '2021-06-24', '2021-10-01'
TEST_DATES = ('2010-07-30', '2011-11-30', '2014-06-30', '2020-08-31', '2021-06-30', '2021-12-31')


def verify_invariance(calendar, signals, holdings, events, bars, expected):
    counts = {}
    for day in map(pd.Timestamp, TEST_DATES):
        candidates = signals.loc[signals.signal_date.eq(day)]
        names = set(candidates.source_symbol.dropna())
        scoped_bars = bars.loc[bars.source_symbol.isin(names)]
        signal_at = calendar.at[day, 'monthly_signal']
        past_holdings = holdings.loc[holdings.available_at_utc.le(signal_at)].copy()
        past_bars = scoped_bars.loc[scoped_bars.date.le(day)].copy()
        past_events = events.loc[events.event_date.le(day)].copy()
        actual, keys = build_signals(calendar, candidates, past_holdings, past_events, past_bars)
        reference = expected.loc[expected.signal_date.eq(day)].reset_index(drop=True)
        observed = actual.reindex(columns=reference.columns)
        assert_frame_equal(reference.astype(object).where(reference.notna(), None),
                           observed.astype(object).where(observed.notna(), None),
                           check_dtype=False, check_exact=False)
        outcomes = outcome_diagnostics(keys, past_events, past_bars)
        assert not outcomes.filled.any() and outcomes.nominal_open_candidate_usd.isna().all()
        # A provider revising the level of the entire prior FDX series cannot change its nominal mark.
        fdx_bars = scoped_bars.loc[scoped_bars.source_symbol.eq('FDX') & scoped_bars.date.le(day)].copy()
        fdx_bars[OHLC] *= 0.763
        fdx = candidates.loc[candidates.source_symbol.eq('FDX')]
        changed, _ = build_signals(calendar, fdx, past_holdings, past_events, fdx_bars)
        ref_close = reference.loc[reference.source_symbol.eq('FDX'), 'close_nominal_candidate_usd'].iat[0]
        assert changed.close_nominal_candidate_usd.iat[0] == ref_close
        counts[day.date().isoformat()] = len(actual)
    return counts


def verify_fdx_sources(primary, marks, bars, events):
    quotes = bars.loc[bars.source_symbol.eq('FDX')].set_index('date')
    recent_marks = marks.loc[marks.source_symbol.eq('FDX')].set_index('signal_date').sort_index()
    comparisons = []
    for row in primary['bulletins']:
        day = pd.Timestamp(row['session'])
        # For an Open the preceding signal must be used even on month end.
        prior_signal = recent_marks.index.asof(day - pd.Timedelta(days=1))
        scale = recent_marks.at[prior_signal, 'provider_to_nominal_scale']
        discrepancies = {field: round(float(quotes.at[day, field + '_provider'] * scale) - float(row[field]), 7)
                         for field in ('open', 'high', 'low', 'close')}
        comparisons.append({'session': row['session'], 'prior_signal': prior_signal.date().isoformat(),
                            'price_differences_usd': discrepancies,
                            'agrees_within_1c': max(map(abs, discrepancies.values())) <= 0.01})
    assert [row['session'] for row in comparisons if not row['agrees_within_1c']] == ['2020-12-01', '2021-03-05']
    provider_cash = events.loc[events.source_symbol.eq('FDX') & events.event_type.eq('dividends')].set_index('event_date')
    provider_cash.index = provider_cash.index.strftime('%Y-%m-%d')
    exact = []
    conflicts = []
    for cash in primary['dividends']['events']:
        day = cash['ex_date']
        if day not in provider_cash.index:
            conflicts.append(cash)
            continue
        frozen = provider_cash.loc[day]
        assert cash['payable'] == frozen.payment_date
        assert D(cash['usd_per_share']) == D(str(frozen.cash_amount_independent))
        assert cash['declared'] < day <= cash['record'] < cash['payable']
        exact.append(day)
    assert len(exact) == 59 and [row['ex_date'] for row in conflicts] == ['2011-12-11']
    assert sorted(set(provider_cash.index) - set(exact)) == ['2011-12-09']
    return {'quote_cross_checks': comparisons, 'dividends_matching_amount_ex_and_pay_dates': len(exact),
            'disputed_ex_dates': {'issuer_history': conflicts[0], 'provider': '2011-12-09',
                                  'rule_derived_ex_date': '2011-12-09',
                                  'status': 'rule_derived_not_direct_exchange_notice',
                                  'nyse_rule_235': 'https://www.sec.gov/files/rules/sro/nyse/2017/34-81176-ex5.pdf',
                                  'sec_confirmation_of_declaration_record_pay_amount':
                                      'https://www.sec.gov/Archives/edgar/data/1048911/000095012311103276/R5.htm'}}


def verify_fdx_raw(bars):
    sources = pd.read_csv(FILES['source_register']).set_index('source_symbol')
    source = sources.loc['FDX']
    path = ROOT / source.source_file
    if not path.is_file():
        return {'status': 'raw_file_not_restored', 'path': source.source_file}
    assert digest(path) == source.source_sha256
    parsed = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
    assert parsed['meta']['symbol'] == 'FDX' and parsed['meta']['currency'] == 'USD'
    days = pd.to_datetime(parsed['timestamp'], unit='s', utc=True).tz_localize(None).normalize()
    raw = pd.DataFrame(parsed['indicators']['quote'][0], index=days).add_suffix('_provider')
    frozen = bars.loc[bars.source_symbol.eq('FDX')].set_index('date')[OHLC]
    assert_frame_equal(frozen, raw.loc[frozen.index, OHLC], check_exact=True)
    return {'status': 'passed', 'rows': len(frozen), 'path': source.source_file, 'sha256': source.source_sha256}


def replay_fdx(primary, marks, bars, *, missing_open=False):
    sessions = [s for s in execution_calendar() if CASE_START <= s.day.isoformat() <= CASE_END]
    prices = bars.loc[bars.source_symbol.eq('FDX')].set_index('date')
    marks = marks.loc[marks.source_symbol.eq('FDX')].set_index('signal_date').sort_index()
    bulletins = {r['session']: r for r in primary['bulletins'] if CASE_START <= r['session'] <= CASE_END}
    before, payments = defaultdict(list), defaultdict(list)
    for event in primary['dividends']['events']:
        day = event['ex_date']
        if not CASE_START <= day <= CASE_END:
            continue
        declared = B.Moment(event['declared'], B.Phase.CLOSE)
        ex = B.Moment(day, B.Phase.BEFORE_OPEN)
        pay = B.Moment(event['payable'], B.Phase.PAYMENT)
        evidence = B.Evidence(B.EvidenceStatus.VERIFIED, primary['dividends']['url'], available_at=declared)
        before[day].append(B.DividendEntitlement(event_id=day, when=ex, evidence=evidence,
            instrument_id=FDX, amount_per_nominal_share=D(event['usd_per_share']), pay_date=pay.day,
            claim_id=day, ex_date=ex.day))
        payments[event['payable']].append(B.PayClaim(event_id=day + ':pay', claim_id=day, evidence=evidence,
                                                    when=pay))
    core = FractionalResearchLedger([B.Instrument(FDX, 'FDX')], cash='10000', selection_universe=[FDX])
    engine = NextOpen(core, sessions, active_fraction='0.70', cost_bps='10', sale_settlement_sessions=2)
    orders = {'2021-06-24': D(10), '2021-06-30': D(5), '2021-09-01': D(-5 if missing_open else -15)}
    views = {}
    for session in sessions:
        day = session.day.isoformat()
        timestamp = pd.Timestamp(day)
        bulletin = bulletins.get(day)
        if missing_open and day == '2021-06-25':
            bulletin = None
        reconstructed = prices.loc[timestamp]
        prior = marks.iloc[marks.index.searchsorted(timestamp, side='left') - 1]
        current = marks.iloc[marks.index.searchsorted(timestamp, side='right') - 1]
        quotes = {}
        for field, phase, scale in (('open', B.Phase.OPEN, prior.provider_to_nominal_scale),
                                    ('close', B.Phase.CLOSE, current.provider_to_nominal_scale)):
            value = bulletin[field] if bulletin is not None else format(reconstructed[field + '_provider'] * scale, '.2f')
            source = bulletin['url'] if bulletin is not None else 'SPY published prior anchors and provider OHLC'
            quotes[field] = moment_price(value, day, phase, executable=field == 'open' and bulletin is not None,
                                         source=source, verified=bulletin is not None)
        if missing_open and day == '2021-06-25':
            quotes.pop('open')
        # Regular opening is a convention of this case with reported NYSE Open and no known unit-changing event.
        status = {FDX: 'quoted_regular_way'} if bulletin is not None else {}
        views[day] = engine.run(day=session.day, opens={FDX: quotes['open']} if 'open' in quotes else {},
                                closes={FDX: quotes['close']}, status=status,
                                before=before[day], payments=payments[day])
        if day in orders:
            engine.submit(lambda *_: [(FDX, orders[day], 'case_fixed_quantity')], eligible={FDX})
    return views, engine.trace


def verify_fdx_case(primary, marks, bars):
    views, trace = replay_fdx(primary, marks, bars)
    fills = [row for row in trace if row['kind'] == 'fill']
    golden = [('2021-06-25', D(10), D('292.74')), ('2021-07-01', D(5), D('299.95')),
              ('2021-09-02', D(-15), D('266.31'))]
    assert [(row['day'].isoformat(), row['quantity'], row['nominal_price']) for row in fills] == golden
    for actual, (_, lots, quote) in zip(fills, golden):
        assert actual['fee'] == abs(lots) * quote / D(1000)
    assert views['2021-06-25']['receivables'] == {'2021-06-25': D(0)}
    assert views['2021-07-12']['receivables'] == {}
    assert views['2021-09-02']['positions'] == {}
    assert views['2021-09-02']['receivables'] == {'2021-09-02': D('11.25')}
    assert views['2021-09-02']['occupied_sale_proceeds'] == D(15) * D('266.31') * D('0.999')
    assert views['2021-09-03']['occupied_sale_proceeds'] == views['2021-09-02']['occupied_sale_proceeds']
    assert views['2021-09-07']['occupied_sale_proceeds'] == 0
    assert views['2021-10-01']['receivables'] == {}
    payment = D(15) * D('0.75')
    assert views['2021-10-01']['reserve'] == D(3000) + payment * D('0.30')
    for day, mark, lots, cash_flow, received, entitlement in (
            ('2021-06-25', D('291.95'), D(10), -D(10) * D('292.74') * D('1.001'), D(0), D(0)),
            ('2021-07-01', D('299.12'), D(15), -D('4427.15') * D('1.001'), D(0), D(0)),
            ('2021-09-02', D(0), D(0), -D('4427.15') * D('1.001') + D('3994.65') * D('0.999'), D(0), payment),
            ('2021-10-01', D(0), D(0), -D('4427.15') * D('1.001') + D('3994.65') * D('0.999'), payment, D(0))):
        assert views[day]['nav'] == D(10000) + mark * lots + cash_flow + received + entitlement
    _, changed = replay_fdx(primary, marks, bars, missing_open=True)
    first_order = lambda events: next(row for row in events if row['kind'] == 'order_submitted')
    assert first_order(trace) == first_order(changed)
    assert any(row['kind'] == 'order_refused' and row['reason'] == 'unconfirmed_open'
               and row['day'].isoformat() == '2021-06-25' for row in changed)
    return {
        'sessions': len(views), 'sourced_open_fills_in_control': len(fills), 'independent_nav_check_days': 4,
        'no_entitlement_for_purchase_on_ex_date': True, 'entitlement_retained_on_sale_on_ex_date': True,
        'sale_date': '2021-09-02', 'settled_on_second_settlement_session': '2021-09-07',
        'removing_future_open_preserved_submission_and_refused_trade': True,
        'assumption': 'A positive NYSE Open in the BVL report represents regular opening in the case only.',
    }


def main():
    calendar, signals, holdings, events, bars = inputs()
    expected_path = OUT / 'nominal_signal_marks.parquet'
    expected = pd.read_parquet(expected_path)
    primary_path = OUT / 'fdx_primary_sources.json'
    primary = json.loads(primary_path.read_text(encoding='utf-8'))
    sources = verify_fdx_sources(primary, expected, bars, events)
    result = {
        'future_inputs_deleted_by_date': verify_invariance(calendar, signals, holdings, events, bars, expected),
        'fdx_raw_provider_fields': verify_fdx_raw(bars),
        'fdx_source_verification': sources,
        'fdx_case': verify_fdx_case(primary, expected, bars),
        'version_hashes': {path.relative_to(ROOT).as_posix(): digest(path) for path in (
            Path(__file__), primary_path, expected_path, FILES['events'], FILES['bars'],
            ROOT / 'tools/stage_close/s04_execution.py', ROOT / 'integration/event_research_i2.py',
            ROOT / 'integration/corporate_events_i1.py'
        )},
        'status': 'passed',
    }
    (OUT / 'verification.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result['fdx_case'], indent=2))


if __name__ == '__main__':
    main()
