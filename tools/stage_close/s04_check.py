"""Reproduce S04 case ledger and audit coverage of the frozen V1 bridge."""
import csv
import gzip
import hashlib
import json
import platform
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D, localcontext
from pathlib import Path

from integration import corporate_events_i1 as B
from integration.event_research_i2 import CasePriceAdapter, FractionalResearchLedger
from tools.stage_close.s04_execution import NextOpen, Session


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stage_close/s04'
SESSIONS = 'data/release_v1/market_inputs/sessions.csv'
CASE_PRICES = 'data/iterations/i2_resolution_20261117/nominal_2020_cases.csv'
CASE_EVENTS = 'data/validated_pilot/events.jsonl'
CASE_INSTRUMENTS = 'data/validated_pilot/instruments.csv'
CASE_PROXY = 'data/validated_pilot/prices_candidate.csv'
BRIDGE = 'data/release_v1/execution_bridge/eligible_monthly_keys.parquet'
QUOTES = 'data/release_v1/prices/execution_admitted_daily.parquet'
EVENTS = 'data/release_v1/prices/events.csv.gz'
ADMISSION = 'data/release_v1/prices/admission.csv'
COSTS = 'data/release_v1/prices/cost_inputs.json'
AAPL, PFE, VTRS = 'US0378331005', 'US7170811035', 'US92556V1061'
CASE_CONTRACT = 'research/iterations/i2_resolution_20261117/research_contract.json'
CASE_ANCHORS = 'research/iterations/i2_resolution_20261117/nominal_anchor_checks.json'
CASE_SOURCE_REGISTER = 'research/iterations/i2_data_20261117/source_register.json'
CASE_MANIFEST = 'data/validated_pilot/manifest.json'
RELEASE_MANIFEST = 'data/release_v1/manifest.json'
PRICE_MANIFEST = 'data/release_v1/prices/component_manifest.json'
BRIDGE_MANIFEST = 'data/release_v1/execution_bridge/component_manifest.json'
LONG_CALENDAR = 'data/long_history/market/sessions.csv'
LONG_EXITS = 'data/long_history/prices/member_price_exits.csv'


def csv_rows(path):
    with (ROOT / path).open(encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file))


def calendar(path=SESSIONS):
    sessions = []
    for row in csv_rows(path):
        ready = datetime.fromisoformat(row['daily_bar_available_at_utc'])
        signal = datetime.fromisoformat(row['monthly_signal_at_utc']) if row['monthly_signal_at_utc'] else ready
        sessions.append(Session(date.fromisoformat(row['session_date']), datetime.fromisoformat(row['open_at_utc']),
                                ready, signal))
    return sessions


def assert_equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f'{label}: expected {expected!r}, got {actual!r}')


def moment_price(value, day, phase, *, executable=False, source='test current session', verified=False):
    when = B.Moment(day, phase)
    status = B.EvidenceStatus.VERIFIED if verified else B.EvidenceStatus.SYNTHETIC
    return B.Price(D(value), B.PriceBasis.NOMINAL, B.Evidence(status, source, available_at=when),
                   observed_at=when, executable=executable)


def case_actions():
    event_sources = {
        'apple': 'https://investor.apple.com/dividend-history/default.aspx',
        'pfe_dividends': 'https://investors.pfizer.com/Investors/stock-dividend/dividend-split-history/default.aspx',
        'occ_ratio': 'https://infomemo.theocc.com/infomemos?number=47861',
    }
    before, payments = defaultdict(list), defaultdict(list)
    events = [json.loads(line) for line in (ROOT / CASE_EVENTS).read_text(encoding='utf-8').splitlines()]
    for event in events:
        kind, key = event['type'], event['id']
        day = event.get('ex_date') or event.get('trading_effective_date') or event['rights_detach_date']
        when = B.Moment(day, B.Phase.BEFORE_OPEN, len(before[day]))
        if kind == 'spinoff':
            evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'Internal reconciliation only: ' + event_sources[event['source']])
            before[day].append(B.SpinOff(event_id=key, when=when, evidence=evidence,
                parent_id=PFE, child_id=VTRS, ratio=D(event['ratio_exact']), ex_date=day, delivered=False,
                legal_distribution_date=event['legal_distribution_date']))
            delivery = event['exact_decision_available_from_conservative']
            before[delivery].append(B.ReleaseShares(event_id='viatris_research_delivery',
                when=B.Moment(delivery, B.Phase.BEFORE_OPEN, len(before[delivery])),
                evidence=B.Evidence(B.EvidenceStatus.SYNTHETIC, 'I2 research delivery convention'),
                instrument_id=VTRS, quantity=D('12.40788849')))
            continue
        evidence = B.Evidence(B.EvidenceStatus.VERIFIED, event_sources[event['source']], available_at=when)
        if kind == 'split':
            before[day].append(B.Split(event_id=key, when=when, evidence=evidence, instrument_id=AAPL,
                                       ratio=D(event['ratio']), trading_effective_date=day))
            continue
        pay_day = event['payable_date']
        before[day].append(B.DividendEntitlement(event_id=key, when=when, evidence=evidence,
            instrument_id=event['instrument_id'], amount_per_nominal_share=D(event['amount_nominal_usd']),
            pay_date=pay_day, claim_id=key, ex_date=day))
        payments[pay_day].append(B.PayClaim(event_id=key + ':pay', claim_id=key, evidence=evidence,
            when=B.Moment(pay_day, B.Phase.PAYMENT, len(payments[pay_day]))))
    return before, payments, events


def choose_case(day):
    def policy(view, close_prices):
        if day == '2020-07-06':
            # Floor once using the previous-close budget and an explicit lot cap.
            a = min(D(100), D(40000) // close_prices[AAPL])
            p = min(D(100), D(4000) // close_prices[PFE])
            return [(AAPL, a, 'initial_purchase'), (PFE, p, 'initial_purchase')]
        if day == '2020-08-28':
            return [(AAPL, D(-20), 'old_units_order')]
        if day == '2020-08-31':
            return [(AAPL, -view['positions'][AAPL] / D(8), 'rebalance_after_split')]
        if day == '2020-11-16':
            return [(PFE, D(-5), 'test_blackout_at_execution')]
        if day == '2020-11-23':
            return [(VTRS, -view['sellable'][VTRS], 'test_valuation_proxy_not_tradeable')]
        if day == '2020-12-10':
            return [(key, -view['positions'][key], 'terminal_parent_exit') for key in (AAPL, PFE)]
        return []
    return policy


def replay_case(sessions, *, mutate_future=False, stop_after='2020-12-15', liquidate=True):
    adapter = CasePriceAdapter(ROOT / CASE_PRICES)
    proxy = {row['date']: row for row in csv_rows(CASE_PROXY) if row['ticker'] == 'VTRS'}
    instruments = [B.Instrument(row['instrument_id'], row['symbol']) for row in csv_rows(CASE_INSTRUMENTS)]
    contract = json.loads((ROOT / CASE_CONTRACT).read_text(encoding='utf-8'))
    costs = json.loads((ROOT / COSTS).read_text(encoding='utf-8'))['scenarios']
    base = next(cost for cost in costs if cost['id'] == 'base')
    bps = base['commission_bps_per_traded_notional'] + base['slippage_bps_per_traded_notional']
    before, payments, events = case_actions()
    core = FractionalResearchLedger(instruments, cash='80000', selection_universe=[AAPL, PFE])
    engine = NextOpen(core, sessions, active_fraction='0.70', cost_bps=bps, sale_settlement_sessions=2)
    results = {}
    for session in sessions:
        day = session.day.isoformat()
        opens = {AAPL: adapter.price('AAPL', day), PFE: adapter.price('PFE', day)}
        closes = {AAPL: adapter.price('AAPL', day, 'close'), PFE: adapter.price('PFE', day, 'close')}
        if day in proxy and day >= '2020-11-17':
            proxy_source = 'Nasdaq VTRS valuation proxy; no execution admission'
            opens[VTRS] = moment_price(proxy[day]['open'], day, B.Phase.OPEN, source=proxy_source, verified=True)
            closes[VTRS] = moment_price(proxy[day]['close'], day, B.Phase.CLOSE, source=proxy_source, verified=True)
        if mutate_future and day == '2020-07-07':
            opens[AAPL] = replace(opens[AAPL], value=D('1000'))
            closes.pop(PFE)
        status = {AAPL: 'quoted_regular_way', PFE: 'quoted_regular_way', VTRS: 'valuation_only'}
        blackout = day in contract['research_policy_inputs_blocked_dates']
        results[day] = engine.run(day=session.day, opens=opens, closes=closes, status=status,
                                  before=before[day], payments=payments[day], blackout=blackout)
        if day in {'2020-07-06', '2020-08-28', '2020-08-31', '2020-11-16', '2020-11-23'} or (
            liquidate and day == '2020-12-10'
        ):
            engine.submit(choose_case(day), eligible={AAPL, PFE})
        if blackout:
            try:
                engine.submit(lambda *_: [], eligible={AAPL, PFE})
            except B.UnconfirmedData:
                pass
            else:
                raise AssertionError('Policy unexpectedly visible during the explicit blackout')
        if day == stop_after:
            break
    return engine, results, events


def golden_case(sessions):
    """Independent direct arithmetic. No engine, policy, case-event or accounting calls."""
    quotes = {(r['ticker'], r['date']): r for r in csv_rows(CASE_PRICES)}
    child_prices = {r['date']: D(r['close']) for r in csv_rows(CASE_PROXY) if r['ticker'] == 'VTRS'}
    trades = {
        '2020-07-07': [('AAPL', D(100)), ('PFE', D(100))],
        '2020-09-01': [('AAPL', D(-50))],
        '2020-12-11': [('AAPL', D(-350)), ('PFE', D(-100))],
    }
    dividends = {
        '2020-07-30': ('pfe_cash_aug2020', 'PFE', D('0.38'), '2020-09-01'),
        '2020-08-07': ('aapl_cash_aug2020', 'AAPL', D('0.82'), '2020-08-13'),
        '2020-11-05': ('pfe_cash_nov2020', 'PFE', D('0.38'), '2020-12-01'),
        '2020-11-06': ('aapl_cash_nov2020', 'AAPL', D('0.205'), '2020-11-12'),
    }
    ids = {'AAPL': AAPL, 'PFE': PFE, 'VTRS': VTRS}
    settled, reserve = D('80000'), D('24000')
    q = dict.fromkeys(ids, D(0))
    due, claims, fills, records = [], {}, [], {}
    for i, session in enumerate(sessions):
        day = session.day.isoformat()
        settled += sum((amount for clear, amount in due if clear == i), D(0))
        due = [(clear, amount) for clear, amount in due if clear > i]
        if day == '2020-08-31':
            q['AAPL'] = 4 * q['AAPL']
        if day == '2020-11-17':
            q['VTRS'] = q['PFE'] * D('0.1240788849')
        if day in dividends:
            claim, symbol, amount, payment = dividends[day]
            claims[claim] = (q[symbol] * amount, payment)
        for symbol, signed_shares in trades.get(day, ()):
            price = D(quotes[symbol, day]['open'])
            notional = abs(signed_shares) * price
            fee = notional * D('0.001')
            q[symbol] += signed_shares
            if signed_shares > 0:
                settled -= notional + fee
            else:
                due.append((i + 2, notional - fee))
            fills.append((day, ids[symbol], signed_shares, price, fee))
        paid = sum((amount for amount, payable in claims.values() if payable == day), D(0))
        settled += paid
        reserve += paid * D('0.30')
        claims = {key: item for key, item in claims.items() if item[1] != day}
        sale_claims = sum((amount for _, amount in due), D(0))
        stock = q['AAPL'] * D(quotes['AAPL', day]['close']) + q['PFE'] * D(quotes['PFE', day]['close'])
        if q['VTRS']:
            stock += q['VTRS'] * child_prices[day]
        records[day] = {
            'active_cash': settled - reserve, 'reserve': reserve, 'settled_cash': settled,
            'occupied_sale_proceeds': sale_claims, 'receivables': {k: amount for k, (amount, _) in claims.items()},
            'positions': {ids[k]: v for k, v in q.items() if v},
            'sellable': {ids[k]: v for k, v in q.items() if v and (k != 'VTRS' or day >= '2020-11-20')},
            'nav': stock + settled + sale_claims + sum(amount for amount, _ in claims.values()), 'unknown': [],
        }
    return records, fills


def verify_case(sessions):
    engine, actual, events = replay_case(sessions)
    expected, expected_fills = golden_case(sessions)
    fields = 0
    for day, record in expected.items():
        for name, expected_value in record.items():
            assert_equal(actual[day][name], expected_value, f'{day} {name}')
            fields += 1
    fills = [(r['day'].isoformat(), r['instrument_id'], r['quantity'], r['nominal_price'], r['fee'])
             for r in engine.trace if r['kind'] == 'fill']
    assert_equal(fills, expected_fills, 'All fills, actual execution quantities and transaction costs')
    ref = [(r['day'].isoformat(), r['reason']) for r in engine.trace if r['kind'] == 'order_refused']
    assert_equal(ref, [('2020-08-31', 'split_order_cancelled'), ('2020-11-17', 'policy_blackout'),
                       ('2020-11-24', 'valuation_only')], 'Actual dated order refusals')
    assert_equal(actual['2020-11-17']['positions'][PFE], D(100), 'No actual split of Pfizer shares')
    assert_equal(actual['2020-11-17']['positions'][VTRS], D('12.40788849'), 'Exact VTRS rights, no cash in lieu')
    assert_equal(actual['2020-11-17']['sellable'].get(VTRS, D(0)), D(0), 'VTRS rights locked at detachment')
    assert_equal(actual['2020-11-20']['sellable'][VTRS], D('12.40788849'), 'Delivery convention')
    changed, _, _ = replay_case(sessions, mutate_future=True, stop_after='2020-07-07')
    removed, _, _ = replay_case(sessions, stop_after='2020-07-06')
    first_orders = lambda e: [r for r in e.trace if r['kind'] == 'order_submitted' and
                              r['signal_day'].isoformat() == '2020-07-06']
    assert_equal(first_orders(changed), first_orders(engine), 'Changed future cannot alter a submitted order')
    assert_equal(first_orders(removed), first_orders(engine), 'Unseen future cannot alter a submitted order')
    assert_equal([r['reason'] for r in changed.trace if r['kind'] == 'order_refused'],
                 ['insufficient_available_cash'], 'Future opening gap rejects fixed quantity without resizing')
    _, unliquidated, _ = replay_case(sessions, liquidate=False)
    final_day = sessions[-1].day.isoformat()
    exit_cash = sum(-q * price - fee for day, _, q, price, fee in expected_fills if day == '2020-12-11')
    prices = {row['ticker']: D(row['close']) for row in csv_rows(CASE_PRICES) if row['date'] == final_day}
    expected_unliquidated = expected[final_day]['nav'] - exit_cash + D(350) * prices['AAPL'] + D(100) * prices['PFE']
    assert_equal(unliquidated[final_day]['nav'], expected_unliquidated, 'Unliquidated terminal NAV')
    cross_checks = []
    for event in events:
        day = event.get('ex_date') or event.get('trading_effective_date') or event['rights_detach_date']
        check = {'id': event['id'], 'day': day, 'source_key': event['source']}
        if event['type'] == 'cash_dividend':
            pay = event['payable_date']
            check.update(entitlement=actual[day]['receivables'][event['id']], pay_day=pay,
                         clearing_amount=next(r['received'] for r in engine.trace if r.get('id') == event['id'] + ':pay'))
            assert_equal(check['entitlement'], check['clearing_amount'], event['id'])
            assert_equal(event['id'] in actual[pay]['receivables'], False, event['id'] + ' cleared')
        if event['type'] == 'split':
            check.update(ratio=event['ratio'], old_quantity=D(100), new_quantity=actual[day]['positions'][AAPL])
        if event['type'] == 'spinoff':
            check.update(parent_quantity=actual[day]['positions'][PFE], child_quantity=actual[day]['positions'][VTRS],
                         exact_date=event['exact_publication_date'], delivery_day='2020-11-20')
        cross_checks.append(check)
    assert_equal(len(cross_checks), 6, 'All six admitted case events')
    return {'sessions': len(sessions), 'compared_daily_fields': fields, 'fills': len(fills),
            'refusals': ref, 'gross_traded_notional_usd': sum(abs(q) * p for _, _, q, p, _ in fills),
            'costs_usd': sum(f for _, _, _, _, f in fills), 'events': cross_checks,
            'terminal': actual[final_day], 'unliquidated_terminal': unliquidated[final_day],
            'future_order_invariance': ['removed', 'changed']}, engine.trace, expected


def verify_declared_coverage(sessions):
    import pandas as pd
    from numpy import isfinite

    daily = pd.read_parquet(ROOT / QUOTES, columns=['date', 'security_id', 'execution_cohort_id',
                            'execution_admitted', 'execution_feature_eligible_253', 'open_nominal', 'close_nominal'])
    bridge = pd.read_parquet(ROOT / BRIDGE)
    assert_equal(len(daily), 940076, 'Daily evidence count')
    assert_equal(len(bridge), 30011, 'Bridge key count')
    assert_equal(int(daily['execution_cohort_id'].nunique()), 433, 'Cohorts')
    assert_equal(int(bridge['security_id'].nunique()), 413, 'Bridge identities')
    assert_equal(bool(daily['execution_admitted'].all()), True, 'Daily execution whitelist only')
    assert_equal(bool((isfinite(daily.open_nominal) & (daily.open_nominal > 0) &
                       isfinite(daily.close_nominal) & (daily.close_nominal > 0)).all()), True, 'Nominal OHLC')
    assert_equal(bool(daily.duplicated(['date', 'security_id']).any()), False, 'Daily unique identities')
    assert_equal(bool(bridge.duplicated(['signal_date', 'security_id']).any()), False, 'Monthly unique identities')
    assert_equal(bool(bridge['execution_monthly_eligible_asof'].all()), True, 'Bridge whitelist only')
    dates = [session.day.isoformat() for session in sessions]
    ordinal = {day: i for i, day in enumerate(dates)}
    daily['ordinal'] = daily['date'].map(ordinal)
    groups = daily.groupby('execution_cohort_id')['ordinal'].agg(['min', 'max', 'size'])
    assert_equal(bool((groups['max'] - groups['min'] + 1 == groups['size']).all()), True, 'Continuous cohorts')
    assert_equal(int(groups['size'].min()) >= 253, True, 'In-cohort warmup minimum')
    prior = daily.rename(columns={'date': 'signal_date'})
    merged = bridge.merge(prior, validate='one_to_one', how='left', suffixes=('', '_daily'), on=['security_id', 'signal_date'])
    assert_equal(bool((merged['execution_cohort_id'] == merged['execution_cohort_id_daily']).all()), True, 'Exact cohort match')
    assert_equal(bool(merged['execution_feature_eligible_253_daily'].all()), True, 'Exact signal warmup match')
    expected_next = dict(zip(dates, dates[1:]))
    expected_next[dates[-1]] = '2022-01-03'  # Extended XNYS release verifies separately below.
    assert_equal(bool((merged['signal_date'].map(expected_next) == merged['next_actual_execution_session']).all()),
                 True, 'Exact scheduled next opening')
    long_dates = [row['date'] for row in csv_rows(LONG_CALENDAR)]
    assert_equal(long_dates[long_dates.index(dates[-1]) + 1], expected_next[dates[-1]], '2021 year boundary')
    upcoming = daily.rename(columns={'date': 'next_actual_execution_session'})
    future = bridge.merge(upcoming, validate='one_to_one', how='left', suffixes=('', '_next'),
                          on=['security_id', 'next_actual_execution_session'])
    observed = future['execution_cohort_id'] == future['execution_cohort_id_next']
    with gzip.open(ROOT / EVENTS, 'rt', encoding='utf-8', newline='') as pending:
        events = pd.read_csv(pending, low_memory=False)
    by_event = events[events['metadata_scope'].eq('pre2022')].merge(
        daily[['security_id', 'date']], how='inner', left_on=['security_id', 'event_date'], right_on=['security_id', 'date'])
    cash = by_event['event_type'].eq('dividends')
    assert_equal(bool(by_event.loc[cash, 'cash_match'].eq(True).all()), True, 'Nominal dividends on admitted ex dates')
    admission = {row['source_symbol']: row for row in csv_rows(ADMISSION)}
    fdx = admission['FDX']
    assert_equal((fdx['execution_admitted'], fdx['last_execution_blocker']), ('False', '2026-06-01'),
                 'Reproduce forward-dependent eligibility counterexample')
    exits = csv_rows(LONG_EXITS)
    missing_exit = sum(row['valid_close_row'] != 'True' for row in exits)
    assert_equal((len(exits), missing_exit), (610, 88), 'Long horizon index exits with missing last-member close')
    return {'daily_rows': len(daily), 'cohorts': len(groups), 'minimum_cohort_rows': int(groups['size'].min()),
            'monthly_keys': len(bridge), 'monthly_securities': int(bridge.security_id.nunique()),
            'signal_date_range': [str(bridge.signal_date.min()), str(bridge.signal_date.max())],
            'key_counts_by_signal_minmax': [int(bridge.groupby('signal_date').size().min()),
                                            int(bridge.groupby('signal_date').size().max())],
            'next_open_quote_in_same_admitted_cohort': int(observed.sum()),
            'next_open_quote_missing_or_outside_cohort': int((~observed).sum()),
            'events_on_released_ex_dates': {str(k): int(v) for k, v in by_event.event_type.value_counts().items()},
            'long_history_index_exit_rows': len(exits), 'missing_last_member_close': missing_exit,
            'asof_counterexample': {'security': 'FDX', 'released_price_window_end': '2021-12-31',
                                   'blocker': fdx['last_execution_blocker'], 'analytical_rows': int(fdx['rows']),
                                   'execution_rows': int(float(fdx['execution_rows'])), 'cash_events_matched': 60}}


def input_hashes():
    hashes = {}

    def sha(path):
        if path not in hashes:
            hashes[path] = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
        return hashes[path]

    def verify(receipt):
        assert_equal(sha(receipt.get('manifest', receipt.get('path'))), receipt['sha256'], receipt)

    def metadata(path):
        sha(path)
        return json.loads((ROOT / path).read_text(encoding='utf-8'))

    components = metadata(RELEASE_MANIFEST)['components']
    for key in ('market_inputs', 'execution_bridge', 'prices'):
        verify(components[key])
    for receipt in metadata(PRICE_MANIFEST)['files'].values():
        if receipt['path'] in {ADMISSION, COSTS, EVENTS, QUOTES}:
            verify(receipt)
    bridge_meta = metadata(BRIDGE_MANIFEST)
    for receipt in bridge_meta['inputs'] + bridge_meta['outputs']:
        if receipt['path'] in {SESSIONS, BRIDGE}:
            verify(receipt)
    for receipt in metadata(CASE_MANIFEST)['files']:
        if receipt['path'] in {CASE_EVENTS, CASE_INSTRUMENTS, CASE_PROXY}:
            verify(receipt)
    for path in (CASE_CONTRACT, CASE_ANCHORS, CASE_SOURCE_REGISTER, CASE_PRICES, LONG_CALENDAR, LONG_EXITS,
                 'integration/corporate_events_i1.py', 'integration/event_research_i2.py',
                 'tools/stage_close/s04_execution.py', 'tools/stage_close/s04_check.py',
                 'tools/stage_close/s04_edge_cases.py'):
        sha(path)
    return hashes


def main():
    import pandas
    import pyarrow

    hashes = input_hashes()
    with localcontext() as context:
        context.prec = 50
        sessions = calendar()
        case_sessions = [s for s in sessions if '2020-07-01' <= s.day.isoformat() <= '2020-12-15']
        case, trace, expected = verify_case(case_sessions)
        coverage = verify_declared_coverage(sessions)
        from tools.stage_close.s04_edge_cases import verify_edge_cases
        edge_cases = verify_edge_cases(case_sessions)
    payload = {'stage': 'S04', 'stage_closed': False, 'case_status': 'passed',
               'broad_coverage_status': 'retrospective_audit_only', 'case': case,
               'edge_checks': edge_cases, 'coverage': coverage, 'sha256': hashes,
               'environment': {'python': platform.python_version(), 'pandas': pandas.__version__,
                               'pyarrow': pyarrow.__version__}, 'seed': None, 'model_fits': 0}
    for name, data in [('result.json', payload), ('trace.json', trace), ('golden_daily.json', expected)]:
        (OUT / name).write_text(json.dumps(data, default=str, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'case_fields': case['compared_daily_fields'], 'real_events': len(case['events']),
                      'fills': case['fills'], 'synthetic_cases': len(edge_cases),
                      'coverage': coverage}, ensure_ascii=False))


if __name__ == '__main__':
    main()
