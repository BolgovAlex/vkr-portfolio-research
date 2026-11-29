"""Recheck the released development windows with four dated Fortive rights."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from tools.data_foundation.s04_close_replay import SESSIONS
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
BEFORE = coverage.HERE / 'result.json'
RIGHTS = ('new_roster_unresolved_daily_right', 'possible_hold_unresolved_right',
          'possible_off_roster_unresolved_right')
LAYER = 'continuity_and_cash'


def audit():
    terms = pd.read_csv(TERMS, parse_dates=['date', 'declared_on', 'record_date', 'pay_date'])
    sessions = pd.DatetimeIndex(pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date'])
                                ['session_date'])
    assert sessions.is_unique and sessions.is_monotonic_increasing
    assert len(terms) == 4 and terms.security_id.eq('CUSIP.34959J108').all()
    assert terms.date.dt.year.eq(2020).all() and terms.amount_usd.eq(0.07).all()
    assert terms.declared_on.lt(terms.date).all() and terms.pay_date.ge(terms.record_date).all()
    record_indices = sessions.get_indexer(terms.record_date)
    assert (record_indices > 0).all() and terms.date.tolist() == sessions[record_indices - 1].tolist()

    before = json.loads(BEFORE.read_text())
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    after = coverage.run(ROOT, protocol, additional_terms=TERMS)
    extra_source = TERMS.relative_to(ROOT).as_posix()
    assert {k: v for k, v in after['source_sha256'].items() if k != extra_source} == before['source_sha256']
    cash_before, cash_after = before['cash_counts_full_release'], after['cash_counts_full_release']
    assert cash_after == {**cash_before, 'cash_terms_applied': cash_before['cash_terms_applied'] + len(terms)}

    affected = []
    for old, new in zip(before['windows'], after['windows'], strict=True):
        assert (old['origin'], old['terminal']) == (new['origin'], new['terminal'])
        assert old['layers']['s04'] == new['layers']['s04']
        old_counts, new_counts = old['layers'][LAYER]['counts'], new['layers'][LAYER]['counts']
        assert all(new_counts[k] == value for k, value in old_counts.items() if k not in RIGHTS)
        diffs = {k: old_counts[k] - new_counts[k] for k in RIGHTS if old_counts[k] != new_counts[k]}
        if diffs:
            assert min(diffs.values()) > 0
            affected.append({'origin': old['origin'], 'remaining_rights_reduced': diffs})

    prior, current = (data['counts_by_layers'][LAYER] for data in (before, after))
    before_missing, after_missing = (data['unique_missing_keys'] for data in (prior, current))
    assert all(after_missing[k] == value for k, value in before_missing.items() if k not in RIGHTS)
    gates = ('entry_support_complete', 'optimistic_own_roster_support_complete',
             'conservative_inventory_support_complete')
    return {
        'baseline_result_sha256': sha256(BEFORE.read_bytes()).hexdigest(),
        'additional_terms_sha256': after['source_sha256'][extra_source],
        'scheduled_payments_restored': len(terms),
        'windows': len(after['windows']),
        'affected_origins': affected,
        'unique_unresolved_rights': {k: {'before': before_missing[k], 'after': after_missing[k]} for k in RIGHTS},
        'window_gates': {k: {'before': prior[k], 'after': current[k]} for k in gates},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
