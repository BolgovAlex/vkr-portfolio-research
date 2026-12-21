#!/usr/bin/env python3
"""Проверка сохраненного результата и разрешенного короткого примера"""

import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq


def rows(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def exact(data, fields):
    return Counter(tuple(Decimal(r[f]) if f == 'amount_usd' else r[f] for f in fields) for r in data)


def verify(root, out):
    inputs = rows(out / 'input_versions.csv')
    assert len(inputs) == 26 and all(r['status'] == 'MATCH' and r['expected_sha256'] == r['actual_sha256'] == sha(root / r['path']) for r in inputs)
    manifest = rows(out / 'output_hashes.csv')
    assert len(manifest) == 17 and all(r['sha256'] == sha(out / r['file']) for r in manifest)
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    assert summary['source_revision'] == '3d83fad28951a0663bb081c5f4fd672ae82658b3'
    assert summary['source_status'] == 'STOP'

    candidates = rows(root / 'research/hq_reviews/r26/inputs/candidates.csv')
    terms = rows(out / 'terms.csv')
    key = lambda r: (r['signal'], r['date'], r['security_id'])
    source = {key(r): r for r in candidates}
    assert len(source) == len(candidates) == len(terms) == 13
    assert {key(r) for r in terms} == set(source)
    assert Counter(r['date_status'] for r in terms) == {'SOURCE_REPORTED_EXPLICIT': 10, 'UNKNOWN_INFERRED': 2, 'UNKNOWN_CONFLICT': 1}
    for r in terms:
        c = source[key(r)]
        assert Decimal(r['amount_usd']) == Decimal(c['amount_usd']) and r['scheduled_date'] == c['scheduled_date']
        assert r['source'] == c['source'] and r['unit'] == 'USD_PER_SHARE_AT_EX'
        assert r['amount_status'] == r['scheduled_status'] == 'SOURCE_REPORTED_CANDIDATE'
        assert r['original_status'] == 'STOP' and r['original_cash_failure'] == 'True'
        assert r['book_admission'] == 'STOP_PENDING_ADMISSION'
        assert r['account_credit'] == r['cash_available'] == 'UNKNOWN'
        assert r['source_sha256'] == sha(root / r['source_path'])
    t = next(r for r in terms if r['security_id'] == 'CUSIP.00206R102' and r['date'] == '2020-10-08')
    assert (t['date_status'], t['alternative_date'], t['amount_usd'], t['scheduled_date']) == ('UNKNOWN_CONFLICT', '2020-10-09', '0.52', '2020-11-02')
    assert t['d20_evidence'] == 'OTHER_VENUE_SAME_ISIN'
    assert all(r['date_status'] == 'UNKNOWN_INFERRED' for r in terms if r['symbol'] == 'T' and r['date'] != '2020-10-08')
    keys = set(source)
    corrections = pq.read_table(root / 'research/s04_close_acceptance/dividend_corrections.parquet', filters=[
        ('signal_date', '>=', datetime(2019, 12, 31)), ('signal_date', '<=', datetime(2020, 11, 30)),
        ('date', '>', datetime(2019, 12, 31)), ('date', '<=', datetime(2020, 12, 30)),
        ('security_id', 'in', sorted({r['security_id'] for r in terms})),
    ]).to_pylist()
    corrections = {(r['signal_date'].date().isoformat(), r['date'].date().isoformat(), r['security_id']): r
                   for r in corrections if (r['signal_date'].date().isoformat(), r['date'].date().isoformat(), r['security_id']) in keys}
    assert len(corrections) == 5
    direct = {}
    for kind, path in [('continuity', 'research/s04_cash_continuity/cash_overlay.csv'),
                       ('r3', 'research/s04_evidence_r3/cash/cash_overlay.csv')]:
        for r in rows(root / path):
            if '2020-01-01' <= r['date'] <= '2020-12-30' and any(r['date'] == x['date'] and r['security_id'] == x['security_id'] and x['source'] == kind for x in terms):
                direct[(kind, r['date'], r['security_id'])] = r
    assert len(direct) == 8
    for r in terms:
        if r['source'] == 'correction':
            raw = corrections[key(r)]
            assert raw['source_symbol'] == r['symbol'] and raw['basis_failure'] is False and raw['cash_failure'] is False
            assert Decimal(str(raw['cash_usd'])) == Decimal(r['amount_usd'])
            assert raw['payable_on'].date().isoformat() == r['scheduled_date']
            assert raw['cash_source_grade'] == r['source_grade']
        else:
            raw = direct[(r['source'], r['date'], r['security_id'])]
            assert raw['symbol'] == r['symbol'] and Decimal(raw['amount_usd']) == Decimal(r['amount_usd'])
            assert raw['pay_date'] == r['scheduled_date'] and raw['evidence_grade'] == r['source_grade']
            assert raw['source_url'] == r['source_evidence']
    previous = rows(root / 'research/s04_close_acceptance/dividend_terms.csv')
    for r in (r for r in terms if r['previous_date']):
        matched = [x for x in previous if '2020-01-01' <= x['event_date'] <= '2020-12-30'
                   and x['source_symbol'] == r['symbol'] and x['event_date'] == r['previous_date']
                   and x['pay_date'] == r['scheduled_date'] and Decimal(x['amount_or_ratio']) == Decimal(r['amount_usd'])]
        assert len(matched) == 1 and matched[0]['evidence_scope'] == r['previous_evidence']
    assert all('inferred' in r['previous_evidence'].lower() for r in terms if r['symbol'] == 'T')

    pilot = root / 'research/hq_reviews/r25/pilot/nominal'
    event_fields = 'model date security_id type origin amount_usd'.split()
    open_fields = 'model security_id origin scheduled_date amount_usd'.split()
    for scope in ('prefix', 'full'):
        assert exact(rows(out / f'{scope}_events.csv'), event_fields) == exact(rows(pilot / scope / 'events.csv'), event_fields)
        assert exact(rows(out / f'{scope}_open_rights.csv'), open_fields) == exact(rows(pilot / scope / 'open_rights.csv'), open_fields)
    checks = rows(out / 'short_checks.csv')
    assert len(checks) == 4 and all(r['status'] == 'MATCH' for r in checks)
    full = rows(out / 'full_events.csv')
    assert Counter(r['type'] for r in full) == {'dividend_entitlement': 15, 'dividend_payment': 9}
    assert Counter(r['type'] for r in full if Decimal(r['amount_usd']) == 0) == {'dividend_entitlement': 7, 'dividend_payment': 4}
    assert sum(Decimal(r['amount_usd']) == 0 for r in rows(out / 'full_open_rights.csv')) == 3

    holdings = [r for r in rows(pilot / 'prefix/holdings.csv') if r['signal'] == '2019-12-31']
    initial = {(r['model'], r['security_id']): int(r['held_shares']) for r in holdings}
    fills = rows(pilot / 'prefix/fills.csv')
    pretrade = rows(out / 'pretrade_inputs.csv')
    assert len(pretrade) == 15 and len(initial) == 48 and all(x == 0 for x in initial.values())
    for r in pretrade:
        k = (r['model'], r['security_id'])
        prior = sum(int(f['archived_fill']) for f in fills if (f['model'], f['security_id']) == k and f['execution'] < r['date'])
        assert int(r['quantity_before']) == initial[k] + prior and r['lot_ref'] == 'UNKNOWN'
        assert r['evidence_ref'] == 'R25_PREFIX_HOLDINGS_AND_FILLS_SHA256_IN_INPUT_VERSIONS'
        if r['date'] == '2020-01-02':
            assert int(r['quantity_before']) == 0
    for scope, open_count in (('prefix', 9), ('full', 6)):
        state = json.loads((out / f'{scope}_state.json').read_text(encoding='utf-8'))
        assert state['rights_complete'] is True and state['inventory_evidence_ref'] != 'UNKNOWN'
        assert state['calendar_sha256'] == 'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4'
        assert len(state['rights']) == 15 and sum(r['status'] == 'OPEN' for r in state['rights']) == open_count
        assert all(r['actual_credit'] == r['cash_available'] == 'UNKNOWN' for r in state['rights'])
        assert all(all(lot['lot_ref'] == 'UNKNOWN' for lot in r['lots']) for r in state['rights'])

    calendar = {r['sale_date']: r for r in rows(out / 't_calendar.csv')}
    assert (calendar['2020-10-07']['settlement_date'], calendar['2020-10-08']['settlement_date']) == ('2020-10-09', '2020-10-13')
    assert (calendar['2020-10-07']['relation'], calendar['2020-10-08']['relation']) == ('ON_OR_BEFORE', 'AFTER')
    assert all(r['trading_2020_10_12'] == '1' and r['settlement_2020_10_12'] == '0' and r['date_usa'] == 'UNKNOWN' for r in calendar.values())
    t_rows = rows(out / 't_sensitivity.csv')
    assert len(t_rows) == 12 and all(r['actual_cash_available'] == 'UNKNOWN' for r in t_rows)
    t_map = {(r['scenario'], r['assumed_ex'], r['date']): r for r in t_rows}
    assert len(t_map) == 12
    for name in ('ONE_SOLD_AFTER_08', 'ONE_HELD_BOTH'):
        assert Decimal(t_map[(name, '2020-10-08', '2020-10-08')]['conditional_nav_component']) == Decimal('0.52')
        assert Decimal(t_map[(name, '2020-10-09', '2020-10-08')]['conditional_nav_component']) == 0
    assert Decimal(t_map[('ONE_SOLD_AFTER_08', '2020-10-08', '2020-10-09')]['outstanding_right']) == Decimal('0.52')
    assert Decimal(t_map[('ONE_SOLD_AFTER_08', '2020-10-09', '2020-10-09')]['outstanding_right']) == 0
    assert Decimal(t_map[('ONE_SOLD_AFTER_08', '2020-10-08', '2020-11-02')]['conditional_payment']) == Decimal('0.52')
    assert Decimal(t_map[('ONE_SOLD_AFTER_08', '2020-10-09', '2020-11-02')]['conditional_payment']) == 0
    assert all(Decimal(t_map[('ONE_HELD_BOTH', ex, '2020-10-09')]['conditional_nav_component']) == Decimal('0.52') for ex in ('2020-10-08', '2020-10-09'))
    assert all(Decimal(t_map[('ONE_HELD_BOTH', ex, '2020-11-02')]['conditional_payment']) == Decimal('0.52') for ex in ('2020-10-08', '2020-10-09'))

    pfe = rows(out / 'pfe_cases.csv')
    assert len(pfe) == 8 and all(r['status'] == 'PASS' and r['source_event_status'] == 'STOP' and r['actual_position'] == 'UNKNOWN' for r in pfe)
    assert next(r for r in pfe if r['case'] == 'conditional_paid_right')['observed'] == 'SKIP_CONDITIONAL_ON_PROOF'
    repeats = rows(out / 'repeat_cases.csv')
    assert len(repeats) == 5 and all((r['copies'], r['emitted'], r['conflict'], r['status']) == ('2', '1', 'STOP', 'PASS') for r in repeats)
    future = rows(out / 'future_right.csv')
    assert len(future) == 1 and (future[0]['origin'], future[0]['scheduled_date'], future[0]['right_status'], future[0]['boundary']) == ('2020-12-30', '2021-01-14', 'OPEN', 'STOP')
    assert future[0]['later_observation'] == 'NOT_READ' and future[0]['actual_cash_available'] == 'UNKNOWN'
    assert Counter(r['status'] for r in rows(out / 'issues.csv')) == {'STOP': 14, 'UNKNOWN': 17}
    print('PASS: 26 хешей, 13 условий, архив 15/9/6, T, PFE, повторы и позднее право')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: test_output.py ROOT_DIR OUTPUT_DIR')
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
