#!/usr/bin/env python3
"""Проверка сохраненного результата на закрепленных входах"""

import copy
import csv
import hashlib
import json
import os
import sys
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
OUTPUT = Path(os.environ.get('R27_OUTPUT', HERE / 'output')).resolve()
sys.path.insert(0, str(HERE))
import dependency
import window


def rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def event_key(row):
    return tuple(row[key] for key in ('model', 'date', 'security_id', 'type', 'origin'))


def event_counter(data):
    return Counter((*event_key(row), Decimal(row['amount_usd'])) for row in data)


def open_counter(data):
    return Counter((row['model'], row['security_id'], row['origin'], row['scheduled_date'],
                    Decimal(row['amount_usd'])) for row in data)


class PublishedOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = window.Catalog(ROOT)

    def test_hashes_and_fixed_input_anchors(self):
        versions = rows(OUTPUT / 'input_versions.csv')
        self.assertEqual(len({r['path'] for r in versions}), len(versions))
        pins = {r['path']: r['sha256'] for r in versions}
        self.assertEqual(pins['research/hq_reviews/r27/inputs/handoff.sha256'],
                         '599684859b22049b76c40d5d22c0c2a9520230b4b3cb46f68cdc4acc08bc81a3')
        self.assertEqual(pins['research/hq_reviews/r26/results/terra_b/ledger.py'],
                         '25f40430fc030a193ff0fb2c765f96b2c5c966cf4abb51fe75d2549725a823ea')
        self.assertEqual(pins['research/s04_next/daily_calendar.csv'],
                         'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4')
        for path, expected in pins.items():
            with self.subTest(path=path):
                local = Path(path)
                self.assertFalse(local.is_absolute() or '..' in local.parts)
                self.assertEqual(digest((ROOT / local).read_bytes()), expected)
        outputs = rows(OUTPUT / 'output_hashes.csv')
        self.assertEqual(len({r['file'] for r in outputs}), len(outputs))
        all_files = {p.name for p in OUTPUT.iterdir() if p.is_file()}
        self.assertEqual({r['file'] for r in outputs}, all_files - {'output_hashes.csv'})
        for row in outputs:
            with self.subTest(file=row['file']):
                self.assertEqual(Path(row['file']).name, row['file'])
                self.assertEqual(digest((OUTPUT / row['file']).read_bytes()), row['sha256'])

    def test_archive_events_open_rights_and_terms(self):
        source = rows(ROOT / 'research/hq_reviews/r21/market/2019-12-31/events.csv')
        source += rows(ROOT / 'research/hq_reviews/r21/market/2020-01-31/events.csv')
        source_by_key = {(r['date'], r['security_id']): r for r in source}
        self.assertEqual(len(source_by_key), len(source))
        expectations = {'prefix': (21, 9, 6, 3, 4), 'full': (24, 6, 9, 4, 3)}
        for scope, (n_events, n_open, n_pay, n_zero_pay, n_zero_open) in expectations.items():
            with self.subTest(scope=scope):
                out_events = rows(OUTPUT / f'archive_{scope}_events.csv')
                out_open = rows(OUTPUT / f'archive_{scope}_open_rights.csv')
                out_terms = rows(OUTPUT / f'archive_{scope}_event_terms.csv')
                ref = ROOT / f'research/hq_reviews/r25/pilot/nominal/{scope}'
                self.assertEqual(event_counter(out_events), event_counter(rows(ref / 'events.csv')))
                self.assertEqual(open_counter(out_open), open_counter(rows(ref / 'open_rights.csv')))
                self.assertEqual((len(out_events), len(out_open), len(out_terms)),
                                 (n_events, n_open, n_events))
                self.assertEqual(len({event_key(r) for r in out_events}), n_events)
                self.assertEqual(len({event_key(r) for r in out_terms}), n_events)
                self.assertEqual({event_key(r) for r in out_events}, {event_key(r) for r in out_terms})
                self.assertEqual(Counter(r['type'] for r in out_events),
                                 {'dividend_entitlement': 15, 'dividend_payment': n_pay})
                zeros = Counter(r['type'] for r in out_events if Decimal(r['amount_usd']) == 0)
                self.assertEqual(zeros, {'dividend_entitlement': 7, 'dividend_payment': n_zero_pay})
                self.assertEqual(sum(Decimal(r['amount_usd']) == 0 for r in out_open), n_zero_open)
                for term in out_terms:
                    fixed = source_by_key[(term['origin'], term['security_id'])]
                    self.assertEqual(term['planned'], fixed['scheduled_date'])
                    self.assertEqual(Decimal(term['per_share']), Decimal(fixed['per_share_usd']))
                self.assertTrue(all(Decimal(r['amount_usd']) >= 0 for r in out_events + out_open))

    def test_checkpoint_continuity_and_real_status(self):
        statuses = rows(OUTPUT / 'archive_status.csv')
        self.assertEqual({(r['scope'], r['model']) for r in statuses},
                         {(scope, model) for scope in ('prefix', 'full') for model in ('B', 'H', 'M')})
        self.assertEqual(len(statuses), 6)
        for row in statuses:
            self.assertEqual((row['status'], row['source_completeness'], row['actual_cash']),
                             ('CONDITIONAL', 'UNKNOWN_REAL_WORLD_COMPLETENESS', 'UNKNOWN'))
        records = rows(OUTPUT / 'checkpoint_hashes.csv')
        self.assertEqual(len(records), 6)
        self.assertEqual({r['file'] for r in records},
                         {f'{scope}_{model}_checkpoint.json' for scope in ('prefix', 'full') for model in ('B', 'H', 'M')})
        for row in records:
            with self.subTest(file=row['file']):
                scope = row['file'].split('_', 1)[0]
                payload = (OUTPUT / row['file']).read_bytes()
                self.assertEqual(digest(payload), row['sha256'])
                doc = window.restore_checkpoint(self.catalog, row['model'], payload, row['sha256'])
                self.assertEqual(doc['asof'], {'prefix': '2020-01-31', 'full': '2020-02-03'}[scope])
                self.assertEqual(row['asof'], doc['asof'])
                self.assertEqual(doc['scope'], 'ARCHIVE')
                state = doc['ledger_state']
                self.assertTrue(doc['queue_complete'] and state['rights_complete'])
                self.assertTrue(all(r['model'] == row['model'] for r in state['rights']))
                live = [r for r in state['rights'] if r['status'] == 'OPEN']
                out = [r for r in rows(OUTPUT / f'archive_{scope}_open_rights.csv') if r['model'] == row['model']]
                self.assertEqual(open_counter(live), open_counter(out))
                paid = [r for r in state['rights'] if r['status'] == 'PAID_CONDITIONAL']
                self.assertEqual(len(paid), {'prefix': 2, 'full': 3}[scope])
                events = rows(OUTPUT / f'archive_{scope}_events.csv')
                for right in paid:
                    matches = [r for r in events if r['model'] == row['model'] and r['type'] == 'dividend_payment'
                               and r['security_id'] == right['security_id'] and r['origin'] == right['origin']]
                    self.assertEqual(len(matches), 1)
                    self.assertEqual(matches[0]['date'], right['paid_date'])
                    self.assertEqual(Decimal(matches[0]['amount_usd']), Decimal(right['amount_usd']))

    def test_all_cash_flags_are_stopped_before_quantity(self):
        checks = rows(ROOT / 'research/hq_reviews/r27/inputs/cash_checks.csv')
        terms = rows(ROOT / 'research/hq_reviews/r26/results/terra_b/output/terms.csv')
        source = rows(ROOT / 'research/hq_reviews/r25/results/terra_b/final/events.csv')
        gates = rows(OUTPUT / 'gates.csv')
        key = lambda r: (r['signal'], r['date'], r['security_id'])
        self.assertEqual((len(gates), len({key(r) for r in gates}), len(checks)), (13, 13, 26))
        self.assertEqual(Counter(r['possible_stock'] for r in gates), {'0': 10, '1': 3})
        self.assertEqual({key(r) for r in gates}, {key(r) for r in checks})
        self.assertEqual({key(r) for r in gates}, {key(r) for r in terms})
        for gate in gates:
            with self.subTest(key=key(gate)):
                c = [r for r in checks if key(r) == key(gate)]
                t = [r for r in terms if key(r) == key(gate)]
                raw = [r for r in source if key(r) == key(gate) and r['event_type'] == 'dividends']
                self.assertEqual((len(c), len(t), len(raw)), (2, 1, 1))
                self.assertEqual({r['isolated_quantity'] for r in c}, {'0', '1'})
                self.assertTrue(all(r['gate'] == 'STOP' and r['possible_stock'] == gate['possible_stock'] for r in c))
                self.assertEqual((raw[0]['cash_failure'], raw[0]['usability']), ('True', 'STOP'))
                self.assertEqual((gate['baseline_q0'], gate['baseline_q1'], gate['before_quantity']), ('STOP', 'STOP', 'YES'))
                self.assertEqual((gate['synthetic_zero'], gate['synthetic_positive'], gate['synthetic_unknown'], gate['incomplete_queue']),
                                 ('NO_NEW_RIGHT_CONDITIONAL', 'STOP', 'STOP', 'STOP'))
                self.assertEqual((gate['source_status'], gate['book_admission'], gate['actual_cash']),
                                 ('STOP', 'STOP_PENDING_ADMISSION', 'UNKNOWN'))
                for field in ('symbol', 'date_status', 'alternative_date', 'scheduled_date', 'unit'):
                    self.assertEqual(gate[field], t[0][field])
                self.assertEqual(Decimal(gate['amount_usd']), Decimal(t[0]['amount_usd']))
                self.assertEqual(t[0]['original_status'], 'STOP')
                self.assertTrue(gate['zero_requirements'] and gate['old_rights_policy'])
        unknown_dates = [r for r in gates if r['date_status'].startswith('UNKNOWN')]
        self.assertEqual({r['date'] for r in unknown_dates}, {'2020-04-08', '2020-07-09', '2020-10-08'})
        october = next(r for r in gates if r['date'] == '2020-10-08')
        self.assertEqual((october['date_status'], october['alternative_date']), ('UNKNOWN_CONFLICT', '2020-10-09'))

    def test_old_cash_right_is_not_erased_by_zero_position(self):
        data = rows(OUTPUT / 'old_right_case.csv')
        self.assertEqual(len(data), 1)
        row = data[0]
        self.assertEqual((row['scenario'], row['date'], row['new_entitlement']),
                         ('SYNTHETIC_ZERO_WITH_OLD_POSITIVE', '2020-03-13', 'NO_NEW_RIGHT_CONDITIONAL'))
        self.assertEqual((row['old_origin'], Decimal(row['old_amount']), row['old_payment']),
                         ('2020-03-02', Decimal('0.5'), 'AFTER_TRADE_PHASE'))
        self.assertEqual((row['checkpoint_unchanged'], row['source_status'], row['actual_cash']), ('YES', 'STOP', 'UNKNOWN'))

    def test_pfe_synthetic_audit_and_rejected_alternatives(self):
        cases = rows(OUTPUT / 'pfe_cases.csv')
        expected = {'BASELINE_REAL_SOURCE': 'STOP', 'COMPLETE_SYNTHETIC_ZERO_CASH': 'MODEL_ZERO_CASH_ONLY_CONDITIONAL',
                    'UNKNOWN_LINK': 'STOP', 'INCOMPLETE_LINKS': 'STOP', 'INCOMPLETE_BASES': 'STOP',
                    'INCOMPLETE_RIGHTS': 'STOP', 'NONCASH_POSSIBLE': 'STOP', 'UNKNOWN_QUANTITY': 'STOP',
                    'OTHER_AFFECTED_POSITIVE': 'STOP', 'ZERO_AMOUNT_NONCASH_TYPE': 'STOP',
                    'MISSING_OLD_RIGHT': 'STOP', 'POSITIVE_OLD_RIGHT': 'STOP'}
        self.assertEqual(len(cases), len(expected))
        self.assertEqual({r['case']: r['observed'] for r in cases}, expected)
        self.assertTrue(all(r['expected'] == expected[r['case']] and r['source_status'] == 'STOP'
                            and r['actual_position'] == 'UNKNOWN' for r in cases))
        context = rows(OUTPUT / 'pfe_context.csv')
        self.assertEqual(len(context), 1)
        c = context[0]
        self.assertEqual((c['origin'], c['date'], c['scheduled_date'], Decimal(c['cash_per_share_usd'])),
                         ('2020-11-05', '2020-11-17', '2020-12-01', Decimal('0.38')))
        self.assertEqual((c['source_status'], c['proof_scope'], c['actual_position'], c['actual_rights']),
                         ('STOP', 'SYNTHETIC_ONLY', 'UNKNOWN', 'UNKNOWN'))
        source = rows(ROOT / 'research/hq_reviews/r25/results/terra_b/final/events.csv')
        cash = [r for r in source if (r['date'], r['security_id'], r['event_type']) == (c['origin'], c['security_id'], 'dividends')]
        basis = [r for r in source if (r['date'], r['security_id'], r['event_type']) == (c['date'], c['security_id'], 'splits')]
        self.assertEqual((len(cash), len(basis)), (1, 1))
        self.assertEqual((cash[0]['cash_source_grade'], cash[0]['scheduled_date'], Decimal(cash[0]['cash_per_share_usd'])),
                         (c['source_grade'], c['scheduled_date'], Decimal(c['cash_per_share_usd'])))
        self.assertEqual((basis[0]['basis_failure'], basis[0]['usability']), ('True', 'STOP'))
        hashes = rows(OUTPUT / 'pfe_proof_hashes.csv')
        self.assertEqual(len(hashes), 3)
        files = {r['file']: r['sha256'] for r in hashes}
        self.assertEqual(set(files), {'pfe_zero_checkpoint.json', 'pfe_zero_positions.json', 'pfe_zero_proof.json'})
        self.assertTrue(all(r['scope'] == 'SYNTHETIC_ONLY' for r in hashes))
        payloads = {name: (OUTPUT / name).read_bytes() for name in files}
        for name, payload in payloads.items():
            self.assertEqual(digest(payload), files[name])
        cp = json.loads(payloads['pfe_zero_checkpoint.json'])
        pos = json.loads(payloads['pfe_zero_positions.json'])
        proof = json.loads(payloads['pfe_zero_proof.json'])
        self.assertEqual((cp['scope'], pos['scope'], proof['scope']), ('SYNTHETIC', 'SYNTHETIC', 'SYNTHETIC'))
        self.assertEqual((len(cp['ledger_state']['rights']), cp['ledger_state']['rights'][0]['status'],
                          Decimal(cp['ledger_state']['rights'][0]['amount_usd'])), (1, 'OPEN', Decimal(0)))
        self.assertEqual((proof['queue_sha256'], proof['positions_sha256']),
                         (files['pfe_zero_checkpoint.json'], files['pfe_zero_positions.json']))
        decision = dependency.pfe_dependency(self.catalog, 'H', c['date'],
                  payloads['pfe_zero_checkpoint.json'], files['pfe_zero_checkpoint.json'],
                  payloads['pfe_zero_positions.json'], files['pfe_zero_positions.json'],
                  payloads['pfe_zero_proof.json'], files['pfe_zero_proof.json'])
        self.assertEqual((decision['decision'], decision['preserved_open'], decision['related_zero_cash']),
                         ('MODEL_ZERO_CASH_ONLY_CONDITIONAL', 1, 1))
        self.assertEqual((decision['source_status'], decision['actual_rights'], decision['cash_available']),
                         ('STOP', 'UNKNOWN', 'UNKNOWN'))
        self.assertEqual(decision['checkpoint_sha256'], files['pfe_zero_checkpoint.json'])

        def rejected(change):
            cp2, pos2, proof2 = copy.deepcopy(cp), copy.deepcopy(pos), copy.deepcopy(proof)
            change(cp2, pos2, proof2)
            raw_cp, raw_pos = window.encode(cp2), window.encode(pos2)
            proof2['queue_sha256'], proof2['positions_sha256'] = digest(raw_cp), digest(raw_pos)
            raw_proof = window.encode(proof2)
            with self.assertRaises(window.Stop):
                dependency.pfe_dependency(self.catalog, 'H', c['date'], raw_cp, digest(raw_cp), raw_pos, digest(raw_pos),
                                          raw_proof, digest(raw_proof))
        rejected(lambda cp2, pos2, p: p.update(links_complete=False))
        rejected(lambda cp2, pos2, p: p.update(basis_complete=False))
        rejected(lambda cp2, pos2, p: p.update(rights_complete=False))
        rejected(lambda cp2, pos2, p: p.update(noncash_absent=False))
        rejected(lambda cp2, pos2, p: p['links'].__setitem__(c['security_id'], 'UNKNOWN'))
        rejected(lambda cp2, pos2, p: pos2['positions'][c['security_id']].update(quantity=None))
        rejected(lambda cp2, pos2, p: p.update(claims={}))
        claim = next(iter(proof['claims']))
        rejected(lambda cp2, pos2, p: p['claims'].__setitem__(claim, 'NONCASH'))
        other = next(sid for sid in proof['links'] if sid != c['security_id'])
        def affected(cp2, pos2, p):
            p['links'][other] = 'RELATED'
            pos2['positions'][other]['quantity'] = 1
        rejected(affected)
        def positive_old(cp2, pos2, p):
            old = cp2['ledger_state']['rights'][0]
            old['quantity_before'], old['amount_usd'] = 1, '0.38'
            old['lots'][0]['quantity'], old['lots'][0]['amount_usd'] = 1, '0.38'
        rejected(positive_old)
        rejected(lambda cp2, pos2, p: cp2.update(queue_complete=False))

    def test_t_dates_mrk_and_isolated_windows(self):
        comparison = rows(OUTPUT / 't_comparison.csv')
        reference = rows(ROOT / 'research/hq_reviews/r27/inputs/october.csv')
        by_key = {(r['scenario'], r['date']): r for r in reference}
        self.assertEqual(len(comparison), 6)
        self.assertEqual({(r['scenario'], r['date']) for r in comparison}, set(by_key))
        for row in comparison:
            ref = by_key[(row['scenario'], row['date'])]
            self.assertEqual((row['q_before_08'], row['q_before_09']),
                             ('1', '1') if row['scenario'] == 'ONE_HELD_BOTH' else ('1', '0'))
            for field in ('delta_right_usd', 'delta_paid_usd', 'delta_component_usd'):
                self.assertEqual(Decimal(row[field]), Decimal(ref[field]))
            self.assertEqual((row['source_status'], row['date_usa'], row['actual_cash'], row['scope']),
                             ('STOP', 'UNKNOWN', 'UNKNOWN', 'SYNTHETIC'))
        mrk = rows(OUTPUT / 'mrk_case.csv')
        self.assertEqual(len(mrk), 1)
        self.assertEqual((mrk[0]['scenario'], mrk[0]['date'], Decimal(mrk[0]['amount_usd']), mrk[0]['scheduled_date']),
                         ('SYNTHETIC_ONE_SHARE', '2020-12-14', Decimal('0.65'), '2021-01-08'))
        self.assertEqual((mrk[0]['right_status'], mrk[0]['source_status'], mrk[0]['next_year_observation'], mrk[0]['actual_cash']),
                         ('OPEN', 'STOP', 'NOT_READ', 'UNKNOWN'))
        windows = rows(ROOT / 'research/hq_reviews/r25/inputs/windows.csv')
        self.assertEqual(len(windows), 12)
        expected = {r['signal']: r['execution'] for r in sorted(windows, key=lambda x: x['signal'])[2:]}
        isolated = rows(OUTPUT / 'isolated_windows.csv')
        self.assertEqual(len(isolated), 10)
        self.assertEqual({r['signal']: r['first_session'] for r in isolated}, expected)
        for row in isolated:
            self.assertEqual((row['model'], row['cash_input_usd'], row['positions'], row['queue'], row['zero_events'], row['status'], row['scope']),
                             ('H', '100000', 'ZERO_COMPLETE_SYNTHETIC', 'EMPTY_COMPLETE_SYNTHETIC', '2', 'PASS', 'INDEPENDENT_SYNTHETIC'))

    def test_issue_inventory_retains_stop_and_unknown(self):
        issues = rows(OUTPUT / 'issues.csv')
        self.assertEqual(Counter(r['status'] for r in issues), {'STOP': 14, 'UNKNOWN': 17})
        self.assertTrue(all(r['action'] and r['reason'] and r['unblock'] for r in issues))
        stops = [r for r in issues if r['status'] == 'STOP']
        gates = rows(OUTPUT / 'gates.csv')
        key = lambda r: (r['signal'], r['date'], r['security_id'])
        self.assertEqual({key(r) for r in stops if r['action'] == 'accrual'}, {key(r) for r in gates})
        self.assertEqual([(r['date'], r['security_id']) for r in stops if r['action'] == 'basis'],
                         [('2020-11-17', 'CUSIP.717081103')])
        self.assertEqual(Counter(r['action'] for r in issues if r['status'] == 'UNKNOWN'),
                         {'cash_availability': 13, 'event_date': 3, 'source_completeness': 1})
        summary = json.loads((OUTPUT / 'summary.json').read_text(encoding='utf-8'))
        self.assertEqual(summary['source_revision'], 'b12496b98e1b77ac84e141ae7253bd4adc5ce3cb')
        self.assertEqual(summary['source_status'], 'STOP')
        self.assertEqual(summary['counts']['issues'], {'STOP': 14, 'UNKNOWN': 17})


if __name__ == '__main__':
    unittest.main(verbosity=2)
