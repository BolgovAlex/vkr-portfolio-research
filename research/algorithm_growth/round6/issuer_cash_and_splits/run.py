"""Confirm dated issuer cash rights and three ordinary forward splits in S09."""

from argparse import ArgumentParser
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.component_cash_terms import run as components
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.december_cash_snapshot import run as previous
from research.algorithm_growth.round6.intuitive_splits.run import arithmetic_witnesses
from research.algorithm_growth.round6.nvent_year.run import rows


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'cash_terms.csv'
SPLITS = HERE / 'split_terms.csv'
COMPONENTS = HERE / 'cash_components.csv'
RESULT = HERE / 'result.json'
ROOT = previous.ROOT
COVERAGE = previous.COVERAGE


def verify_components():
    terms, count = components.component_terms(COMPONENTS)
    table = {(row['date'], row['security_id']): row for row in rows(TERMS)}
    for term in terms:
        combined = table[term['date'], term['security_id']]
        assert all(combined[key] == term[key] for key in ('symbol', 'record_date', 'pay_date'))
        assert Decimal(combined['amount_usd']) == Decimal(term['amount_usd'])
    assert {term['symbol'] for term in terms} == {'EOG', 'COF'} and set(count.values()) == {2}
    return {term['symbol']: term['amount_usd'] for term in terms}


def coverage_inputs(*, include_new_rights=False):
    cash = previous.cash
    protocol, inputs = cash.coverage_inputs()
    inputs['additional_terms'] = (*inputs['additional_terms'], cash.TERMS, previous.csx.TERMS,
                                  previous.TERMS, previous.ISSUER_TERMS)
    if include_new_rights:
        inputs['additional_terms'] = (*inputs['additional_terms'], TERMS)
        inputs['split_terms'] = (*inputs['split_terms'], SPLITS)
    return protocol, inputs


def audit():
    cash = previous.cash
    term_days, _ = cash.clearing_extension()
    verified_cash = cash.terms_check.check_terms(TERMS, additional_sessions=term_days)
    combined = verify_components()
    verified_splits = arithmetic_witnesses(SPLITS)
    cash_count = sum(verified_cash.values())
    assert cash_count == 44 and len(verified_splits) == 3

    protocol, inputs = coverage_inputs()
    before = COVERAGE.run(ROOT, protocol, **inputs)
    _, updated = coverage_inputs(include_new_rights=True)
    after = COVERAGE.run(ROOT, protocol, **updated)
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare(before, after, tuple(file.relative_to(ROOT).as_posix() for file in (TERMS, SPLITS)), cash_count)
    reference = json.loads(previous.RESULT.read_text())
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(counts['before'] == reference[group][key]['after'] for key, counts in changes[group].items())
    rights = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights['before'] - rights['after'] == cash_count + len(verified_splits)
    marks = components.intuitive.later.followup.bridge.dated.MARKS
    return {
        'previous_result_sha256': COVERAGE.digest(previous.RESULT),
        'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path) for path in
                          (TERMS, SPLITS, COMPONENTS, marks, cash.CNS, cash.terms_check.NO_SETTLEMENT)},
        'cash_rights_by_symbol': verified_cash,
        'amounts_of_combined_rights': combined,
        'nominal_inventory_witnesses': verified_splits,
        **changes,
    }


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
