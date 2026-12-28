"""Reproduce S04 terminal case reconciliation and opening-evidence diagnostics."""

import csv
import hashlib
import json
import platform
from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime, timezone
from decimal import Decimal as D
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as B
from tools.s04_final.execution import OpeningPrice, VenueNextOpen, VenueOpen
from tools.s04_final.terminal import TerminalCashConfirmation, TerminalConversion, TerminalLedger
from tools.s04_next.calendar import Release
from tools.stage_close.s04_check import calendar, moment_price
from tools.stage_close.s04_execution import Session


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s04/final'
S02 = ROOT / 'research/stages/s02/outcomes/terminal_cases.csv'
CAUSAL = ROOT / 'research/stage_close/s04_causal'
CANDIDATES = CAUSAL / 'next_open_diagnostics.parquet'
TRADE_DAYS = ROOT / 'research/stages/s04/next/trade_dates.csv'
EARLY_SESSIONS = ROOT / 'data/long_history/market/sessions.csv'
V1_SESSIONS = ROOT / 'data/release_v1/market_inputs/sessions.csv'
CONTROL = 'FIXTURE.A'


def read_rows(path):
    with path.open(encoding='utf-8', newline='') as file:
        return list(csv.DictReader(file))


def write_rows(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, default=str, indent=2) + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evidence(day, phase, source, *, verified=False):
    status = B.EvidenceStatus.VERIFIED if verified else B.EvidenceStatus.SYNTHETIC
    return B.Evidence(status, source, B.Moment(day, phase))


def quote(day, key, value='100', mic='XNYS'):
    return OpeningPrice(key, day, mic, moment_price(value, day, B.Phase.OPEN,
        executable=True, source='fixed reconciler opening fixture'))


def venue_record(day, key, mic='XNYS', status='quoted_regular_way', source='fixed reconciler venue fixture', *, verified=False):
    return VenueOpen(key, day, mic, status, evidence(day, B.Phase.OPEN, source, verified=verified))


def rejects(exception, callable_):
    try:
        callable_()
    except exception:
        return
    raise AssertionError(f'Expected {exception.__name__}')


def session_slice(sessions, day, earlier, later):
    index = next(i for i, item in enumerate(sessions) if item.day == day)
    return sessions[index - earlier:index + later + 1]


def engine(sessions, market_days, releases, instruments, mics, positions=None, *, selection=None):
    core = TerminalLedger(instruments, cash='100', positions=positions, data_mode=B.DataMode.SYNTHETIC,
                          as_of=B.Moment(sessions[0].day, B.Phase.BEFORE_OPEN), selection_universe=selection)
    return VenueNextOpen(core, sessions, market_days=market_days, releases=releases,
                         active_fraction='0.70', cost_bps='100', listing_mics=mics)


def expected_action(row, event_id, day, scenario, eligible):
    terms = dict(old_id=row['old_id'], effective_date=date.fromisoformat(row['effective']),
                 when=B.Moment(day, B.Phase.BEFORE_OPEN), event_id=event_id,
                 evidence=evidence(day, B.Phase.BEFORE_OPEN, row['document_url'], verified=True))
    if scenario == 'election_unknown':
        return TerminalConversion(**terms, unresolved_election=True)
    if scenario == 'cash_election':
        return TerminalConversion(**terms, cash_per_old_share=D(row['cash_election_rate']))
    return TerminalConversion(**terms, successor_id=row.get('successor_id'), successor_ratio=D(row['ratio']),
                              cash_per_old_share=D(row['cash_rate']),
                              dividend_per_eligible_share=D(row['special_dividend_rate']),
                              dividend_eligible_quantity=eligible)


def read_calendar():
    pre_v1 = []
    for row in read_rows(EARLY_SESSIONS):
        if row['date'] >= '2007-01-01':
            break
        ready = datetime.fromisoformat(row['daily_bar_available_at_utc'])
        pre_v1.append(Session(date.fromisoformat(row['date']), datetime.fromisoformat(row['open_at_utc']), ready, ready))
    combined = pre_v1 + calendar(V1_SESSIONS)
    releases = {}
    for row in read_rows(TRADE_DAYS):
        sale = date.fromisoformat(row['trade_date'])
        first_open = date.fromisoformat(row['candidate_first_open_with_proceeds'])
        settlement = date.fromisoformat(row['candidate_settlement_date'])
        releases[sale] = (settlement, first_open)
    days = [row.day for row in combined]
    indexes = {day: index for index, day in enumerate(days)}
    return combined, days, {day: Release(settlement, first_open, indexes[first_open] - indexes[day])
                            for day, (settlement, first_open) in releases.items()
                            if day in indexes and first_open in indexes}


def verify_cases(sessions, days, releases, terms):
    # Independent expectations transcribed as absolute amounts for a 100-share account.
    # Dell's alternate record history has 80 shares at the dividend record time.
    oracle = {
        ('CUSIP.001957505', 'documented_terms'): ('77', '0.94200', None, '130.00', False),
        ('CUSIP.24702R101', 'documented_terms'): ('0', None, '1375.00', '13.00', False),
        ('CUSIP.24702R101', 'filing_and_different_record_quantity'): ('0', None, '1375.00', '10.40', False),
        ('CUSIP.24702R101', 'record_quantity_unknown'): ('0', None, '1375.00', None, True),
        ('CUSIP.19122T109', 'documented_terms'): ('100', None, '1450.00', None, False),
        ('CUSIP.478366107', 'documented_terms'): ('83', '0.5700', '572.9300', None, False),
        ('CUSIP.478366107', 'cash_election'): ('0', None, '3488.00', None, False),
        ('CUSIP.478366107', 'election_unknown'): ('0', None, None, None, True),
        ('CUSIP.847560109', 'documented_terms'): ('98', '0.400', None, None, False),
    }
    accounts, traces = [], []
    for row in terms:
        key = row['old_id']
        child = row.get('successor_id')
        inactive = date.fromisoformat(row['first_inactive_open'])
        recognition = date.fromisoformat(row['recognition_session'])
        period = session_slice(sessions, inactive, 1, 2)
        assert recognition in [session.day for session in period]
        old = B.Instrument(key, row['case'])
        instruments = [old] if child is None else [old, B.Instrument(child, row['successor_symbol'])]
        for (_, scenario), expected in {case: value for case, value in oracle.items() if case[0] == key}.items():
            event_id = row['document_accession'] + ':' + scenario
            replay = engine(period, days, releases, instruments, {key: row['old_mic']}, {key: '100'})
            for session in period:
                day = session.day
                if day > recognition:
                    break
                before = []
                if day == recognition:
                    eligible = {'record_quantity_unknown': None, 'filing_and_different_record_quantity': D(80)}.get(scenario, D(100))
                    action = expected_action(row, event_id, day, scenario, eligible)
                    before.append(action)
                    if day != inactive:
                        rejects(B.UnconfirmedData, lambda: replay.ledger.apply(replace(action,
                                when=B.Moment(inactive, B.Phase.BEFORE_OPEN))))
                closes = {key: moment_price('50', day, B.Phase.CLOSE,
                          source='opening test predecessor close fixture')} if day < inactive else {}
                # Use advanced issuer notice only when it provides an explicit opening suspension.
                # For other dates the archive confirms inactivity retrospectively; there is no dated tradable-open input.
                venue = {}
                if day == inactive and row.get('advance_venue_source'):
                    venue[key] = venue_record(day, key, row['old_mic'], 'opening_suspended', row['advance_venue_source'],
                                              verified=True)
                snapshot = replay.run(day=day, opens={}, closes=closes, venue=venue, before=before)
                if day < inactive and day in releases:
                    replay.submit(lambda *_: [(key, D(-1), 'fixed request before terminal session')], eligible={key})
                if inactive <= day < recognition:
                    assert snapshot['nav'] is None and snapshot['positions'] == {key: D(100)}
                    rejects(B.UnconfirmedData, lambda: replay.submit(lambda *_: [], eligible={key}))

            state = replay.ledger.state
            entry = next(item for item in replay.ledger.journal if item.event_id == event_id)
            whole, fraction, merger_cash, dividend, unknown_cash = (None if v is None else D(v) if isinstance(v, str) else v
                                                                    for v in expected)
            claims = {claim.kind: claim for claim in state.receivables.values()}
            assert state.positions.get(child, D(0)) == whole and key not in state.positions
            assert state.sellable.get(child, D(0)) == 0 and key not in state.sellable
            assert key not in state.marks and state.cash == D(100)
            assert entry.cash_delta == 0 and snapshot['active_cash'] == D(70) and snapshot['reserve'] == D(30)
            assert not [record for record in replay.trace if record['kind'] == 'fill']
            refusals = [record for record in replay.trace if record['kind'] == 'order_refused']
            if period[0].day in releases:
                assert len(refusals) == 1 and refusals[0]['reason'] in {
                    'unconfirmed_open', 'opening_suspended', 'canceled_security'}
            if fraction is None:
                assert 'cash_in_lieu' not in claims
            else:
                claim = claims['cash_in_lieu']
                assert (claim.underlying_id, claim.underlying_quantity, claim.amount) == (child, fraction, None)
            for kind, amount in [('merger_cash', merger_cash), ('special_dividend', dividend)]:
                if amount is not None:
                    assert claims[kind].amount == amount
            assert all(claim.pay_date is None for claim in claims.values())
            if unknown_cash:
                kind = 'unknown_election' if scenario == 'election_unknown' else 'special_dividend'
                assert claims[kind].amount is None
            expected_nav = None if whole or unknown_cash or fraction is not None else D(100) + (merger_cash or 0) + (dividend or 0)
            assert snapshot['nav'] == expected_nav
            rejects(B.DuplicateEvent, lambda: replay.ledger.apply(action))
            assert replay.ledger.state == state
            for claim in claims.values():
                rejects(B.UnknownClaimAmount if claim.amount is None else B.PaymentNotDue,
                        lambda: replay.ledger.apply(B.PayClaim(event_id='premature', claim_id=claim.claim_id,
                            when=B.Moment(recognition, B.Phase.PAYMENT), evidence=action.evidence)))
            holder_fraction_reference = None
            if row.get('retrospective_cash_in_lieu_rate_usd') is not None:
                holder_fraction_reference = fraction * D(row['retrospective_cash_in_lieu_rate_usd'])
                assert holder_fraction_reference == D('17.06800')
            accounts.append({'case': row['case'], 'scenario': scenario, 'old_id': key, 'successor_id': child,
                             'effective': row['effective'], 'first_inactive_open': inactive, 'recognized_in_test': recognition,
                             'old_shares_before': 100, 'old_shares_after': 0, 'successor_whole_locked': whole,
                             'cash_in_lieu_quantity': fraction, 'cash_in_lieu_amount_on_recognition': None,
                             'retrospective_cil_reference_usd': holder_fraction_reference, 'gross_merger_cash_usd': merger_cash,
                             'gross_special_dividend_usd': dividend, 'cash_credited_usd': entry.cash_delta,
                             'buying_power_usd': snapshot['active_cash'], 'closing_gross_nav_usd': snapshot['nav'],
                             'nav_unknown': '|'.join(snapshot['unknown']), 'source_accession': row['document_accession']})
            traces.append({'event': event_id, 'initial_prices_and_holdings': 'fixture', 'journal': [asdict(entry)],
                           'execution': replay.trace})
    assert len(accounts) == len(oracle)
    return accounts, traces


def verify_gate(sessions, days, releases):
    sale = date(2018, 12, 3)
    span = session_slice(sessions, sale, 1, 3)
    instrument = B.Instrument(CONTROL, CONTROL)
    at_open = quote(sale, CONTROL)
    regular = venue_record(sale, CONTROL)
    late = replace(regular, evidence=evidence(sale, B.Phase.CLOSE, 'fixture late status'))
    cases = {
        'verified_open_and_venue': (at_open, regular, None),
        'missing_venue': (at_open, None, 'unconfirmed_open'),
        'missing_open': (None, regular, 'unconfirmed_open'),
        'venue_wrong_mic': (at_open, replace(regular, mic='XNAS'), 'unconfirmed_open'),
        'venue_late': (at_open, late, 'unconfirmed_open'),
        'venue_wrong_security_id': (at_open, replace(regular, instrument_id='SAME_TICKER_OTHER_ID'), 'unconfirmed_open'),
        'opening_price_wrong_security_id': (replace(at_open, instrument_id='SAME_TICKER_OTHER_ID'), regular, 'unconfirmed_open'),
        'opening_price_wrong_mic': (replace(at_open, mic='XNAS'), regular, 'unconfirmed_open'),
        'adjusted_open': (replace(at_open, quote=replace(at_open.quote, basis=B.PriceBasis.ADJUSTED)), regular, 'unconfirmed_open'),
        'stale_open': (quote(span[0].day, CONTROL), regular, 'unconfirmed_open'),
        'indicative_open': (replace(at_open, quote=replace(at_open.quote, executable=False)), regular, 'unconfirmed_open'),
        'opening_suspended': (at_open, replace(regular, status='opening_suspended'), 'opening_suspended'),
    }
    submitted, traces = [], []
    for name, (opening, status, why) in cases.items():
        replay = engine(span, days, releases, [instrument], {CONTROL: 'XNYS'}, {CONTROL: '1'})
        views = {}
        for session in span:
            day = session.day
            views[day] = replay.run(day=day, opens={CONTROL: opening} if day == sale and opening else {},
                                   venue={CONTROL: status} if day == sale and status else {},
                                   closes={CONTROL: moment_price('100', day, B.Phase.CLOSE)})
            if day == span[0].day:
                submitted.append(replay.submit(lambda *_: [(CONTROL, D(-1), 'fixed sale')], eligible={CONTROL}))
        attempts = [event for event in replay.trace if event['kind'] in {'fill', 'order_refused'}]
        assert len(attempts) == 1
        attempt = attempts[0]
        if why is not None:
            assert (attempt['kind'], attempt['reason']) == ('order_refused', why)
            assert views[sale]['positions'] == {CONTROL: D(1)}
        else:
            assert (attempt['kind'], attempt['nominal_price'], attempt['fee']) == ('fill', D(100), D(1))
            assert (attempt['settlement_date'], attempt['first_open_with_proceeds']) == (date(2018, 12, 5), date(2018, 12, 6))
            assert views[sale]['active_cash'] == D(70) and views[sale]['occupied_sale_proceeds'] == D(99)
            assert views[date(2018, 12, 6)]['active_cash'] == D(169)
        traces.append({'name': name, 'result': attempt, 'replay': replay.trace})
    assert all(order == submitted[0] for order in submitted)
    historical = TerminalLedger([instrument], cash='100', data_mode=B.DataMode.HISTORICAL,
                                as_of=B.Moment(sale, B.Phase.BEFORE_OPEN))
    replay = VenueNextOpen(historical, [span[1]], market_days=days, releases=releases,
                          active_fraction='0.70', cost_bps='100', listing_mics={CONTROL: 'XNYS'})
    replay.run(day=sale, opens={CONTROL: at_open}, venue={CONTROL: regular}, closes={})
    assert not replay.ledger.state.marks and not replay.ledger.journal
    return traces


def verify_receipt(sessions, days, releases, row):
    day = date.fromisoformat(row['recognition_session'])
    span = session_slice(sessions, day, 0, 3)
    key = row['old_id']
    replay = engine(span, days, releases, [B.Instrument(key, row['case']), B.Instrument(CONTROL, CONTROL)],
                    {key: row['old_mic'], CONTROL: 'XNYS'}, {key: '100'}, selection={CONTROL})
    # Sessions[0] starts immediately before the booking sequence.
    action = expected_action(row, 'dell_fixed_receipt_control', day, 'documented_terms', D(100))
    action = replace(action, when=replace(action.when, sequence=1))
    claim = action.event_id + ':merger_cash'
    views = []
    for index, session in enumerate(span):
        market_day = session.day
        before = [action] if index == 0 else []
        payments = []
        if index == 2:
            source = evidence(market_day, B.Phase.BEFORE_OPEN, 'fixed account receipt fixture')
            receipt = TerminalCashConfirmation(event_id='fixed_credit', when=source.available_at, evidence=source,
                claim_id=claim, credit_date=market_day, credited_amount=D('1375.00'))
            rejects(B.TimeOrderError, lambda: replay.ledger.apply(replace(receipt, credit_date=span[-1].day)))
            before.append(receipt)
            payments.append(B.PayClaim(event_id='fixed_payment', when=B.Moment(market_day, B.Phase.PAYMENT),
                                      evidence=source, claim_id=claim))
        closes = {CONTROL: moment_price('100', market_day, B.Phase.CLOSE)}
        views.append(replay.run(day=market_day, venue={CONTROL: venue_record(market_day, CONTROL)},
            opens={CONTROL: quote(market_day, CONTROL)}, closes=closes, before=before, payments=payments))
        if index < 3:
            replay.submit(lambda *_: [(CONTROL, D(1), 'fixed buy requires available cash')], eligible={CONTROL})
    refusals = [row for row in replay.trace if row['kind'] == 'order_refused']
    assert [row['reason'] for row in refusals] == ['insufficient_available_cash'] * 2
    assert [row['day'] for row in refusals] == [span[1].day, span[2].day]
    assert [row['day'] for row in replay.trace if row['kind'] == 'fill'] == [span[3].day]
    assert [view['nav'] for view in views] == [D(1488)] * 3 + [D(1487)]
    assert [view['active_cash'] for view in views] == [D(70), D(70), D('1032.5'), D('931.5')]
    assert [view['reserve'] for view in views] == [D(30), D(30), D('442.5'), D('442.5')]
    assert views[-1]['receivables'] == {action.event_id + ':special_dividend': D(13)}
    return replay.trace


def audit_population():
    assert sha(CANDIDATES) == read_json(CAUSAL / 'build_result.json')['outputs'][CANDIDATES.name]
    frame = pd.read_parquet(CANDIDATES, columns=['signal_date', 'security_id', 'outcome_status', 'filled'])
    assert frame.signal_date.max() <= pd.Timestamp('2021-12-31')
    assert not frame.duplicated(['signal_date', 'security_id']).any() and not frame.filled.any()
    result = []
    for day, rows in frame.groupby('signal_date'):
        counts = Counter(rows.outcome_status)
        result.append({'signal_date': day.date(), 'candidates': len(rows),
            'conditional_open_without_independent_status': counts['open_candidate_only_no_independent_status_or_fill'],
            'open_missing_or_invalid': counts['open_missing_or_invalid'],
            'event_needing_review': counts['event_at_execution_requires_separate_review'],
            'next_session_outside_snapshot': counts['next_session_outside_snapshot'],
            'strict_evidence_admitted': 0})
        assert sum(list(result[-1].values())[2:]) == len(rows)
    return result


def main():
    started = datetime.now(timezone.utc).isoformat()
    source = {row['security_id']: row for row in read_rows(S02)}
    terms = read_json(OUT / 'case_terms.json')
    assert {case['old_id'] for case in terms} == source.keys()
    for case in terms:
        case.update(source[case['old_id']])
        assert case['effective'] == case['effective_date']
    sessions, days, releases = read_calendar()
    accounts, traces = verify_cases(sessions, days, releases, terms)
    gate = verify_gate(sessions, days, releases)
    receipt = verify_receipt(sessions, days, releases, terms[1])
    population = audit_population()
    write_rows(OUT / 'case_reconciliation.csv', accounts)
    write_rows(OUT / 'opening_coverage.csv', population)
    write_json(OUT / 'ledger_checks.json', {'terminal': traces, 'opening_gate': gate, 'receipt_fixture': receipt})
    run = read_json(ROOT / 'research/contracts/experiment_template.json')
    run.update(run_id='s04_terminal_rights_v1', status='passed_restricted_control_checks',
        question_id='S04.1/S04.2/S04.3', protocol_id='s04_terminal_rights_and_venue_gate_v1', stage='development',
        reason_for_run='Reconcile published merger rights and test whether opening and cash evidence gate accounting',
        data_period=['2005-11-18', '2021-12-31'], started_at=started, ended_at=datetime.now(timezone.utc).isoformat(),
        environment={'python': platform.python_version(), 'pandas': pd.__version__},
        configuration=read_json(OUT / 'protocol.json'),
        metrics={'verified_primary_events': len(terms), 'reconciled_account_paths': len(accounts),
                 'actual_account_payment_dates_confirmed': 0, 'actual_successor_delivery_dates_confirmed': 0,
                 'opening_gate_control_paths': len(gate), 'opening_gate_fixture_fills': 1,
                 'opening_gate_fixture_refusals': len(gate) - 1, 'receipt_fixture_sessions': 4,
                 'gross_case_nav_available_paths': sum(row['closing_gross_nav_usd'] is not None for row in accounts),
                 'monthly_signal_dates': len(population), **{key: sum(row[key] for row in population) for key in population[0]
                                                               if key != 'signal_date'}},
        review={'reviewer': None, 'checks': ['independent absolute quantity and cash oracles',
            'future opening substitutions preserve previous order', 'exact Decimal settlement and purchasing power',
            'future source and premature payment reject without postings'],
            'evidence': ['case_reconciliation.csv', 'opening_coverage.csv', 'ledger_checks.json'],
            'unresolved': ['broad venue and first opening prices', 'historical broker confirmations',
                           'full terminal outcomes and independent primary cash calendar']})
    inputs = [S02, CANDIDATES, CAUSAL / 'build_result.json', TRADE_DAYS, EARLY_SESSIONS, V1_SESSIONS,
              OUT / 'case_terms.json', OUT / 'protocol.json', ROOT / 'research/contracts/experiment_template.json']
    code = [Path(__file__), Path(__file__).with_name('terminal.py'), Path(__file__).with_name('execution.py'),
            ROOT / 'tools/s04_next/calendar.py', ROOT / 'tools/stage_close/s04_check.py',
            ROOT / 'tools/stage_close/s04_execution.py', ROOT / 'integration/corporate_events_i1.py']
    run['input_hashes'] = {path.relative_to(ROOT).as_posix(): sha(path) for path in inputs}
    run['code_version_or_hash'] = {path.relative_to(ROOT).as_posix(): sha(path) for path in code}
    run['outputs'] = {name: sha(OUT / name) for name in ('case_reconciliation.csv', 'opening_coverage.csv', 'ledger_checks.json')}
    write_json(OUT / 'result.json', run)
    print(json.dumps(run['metrics'], indent=2))


if __name__ == '__main__':
    main()
