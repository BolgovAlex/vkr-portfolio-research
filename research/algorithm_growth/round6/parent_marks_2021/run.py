"""Validate parent-share daily marks without changing delivery, rights or execution."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.cnc_frt_terms import run as prior
from research.algorithm_growth.round6.dte_continuity import run as dte
from research.algorithm_growth.round6.mrk_ibm_distributions import run as distributions
from research.algorithm_growth.round6.nvent_year.run import rows
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
DTE_MARKS, RESULT = (HERE / name for name in ('dte_marks.csv', 'result.json'))
PARENT_MARKS = distributions.HERE / 'parent_valuation_marks.csv'
ROOT, COVERAGE = prior.ROOT, prior.COVERAGE
ADDITIONS = (DTE_MARKS, PARENT_MARKS)


def coverage_inputs(*, include_parent_marks=False):
    protocol, inputs = prior.coverage_inputs(include_new_rights=True)
    if include_parent_marks:
        inputs['valuation_paths'] = (*inputs['valuation_paths'], *ADDITIONS)
    return protocol, inputs


def verify_marks():
    days, quotes, _ = dte.prices()
    expected = {(str(day), dte.PARENT): quotes[day, dte.PARENT]['close'] for day in days}
    keys, counts = set(), Counter()
    for path in ADDITIONS:
        for row in rows(path):
            key = row['date'], row['security_id']
            assert key not in keys
            assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
            close = Decimal(row['nominal_close_usd'])
            if path == DTE_MARKS:
                assert close == expected[key] and row['ticker'] == 'DTE'
            else:
                assert close == Decimal(row['nasdaq_close_usd']) == Decimal(row['yahoo_close_usd']) > 0
            keys.add(key)
            counts[row['ticker']] += 1
    assert counts == {'DTE': 128, 'MRK': 148, 'IBM': 40}
    return keys, dict(counts)


def audit():
    keys, counts = verify_marks()
    protocol, inputs = coverage_inputs()
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    _, updated = coverage_inputs(include_parent_marks=True)
    after = COVERAGE.run(ROOT, protocol, **{**updated, 'include_missing_hold_marks': True})
    old, new = (set(map(tuple, snapshot['missing_hold_marks'])) for snapshot in (before, after))
    assert old - new == keys and not (new - old)
    assert len(old) == 3672 and len(new) == 3356
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare_marks(before, after, *(path.relative_to(ROOT).as_posix() for path in ADDITIONS))
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    return {'previous_result_sha256': COVERAGE.digest(prior.RESULT),
            'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path) for path in ADDITIONS},
            'parent_close_counts': counts, 'added_execution_keys': 0, **changes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
