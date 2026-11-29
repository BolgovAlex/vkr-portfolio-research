"""Check Centene's split and the dividend preserved across Federal Realty's reorganization."""

from argparse import ArgumentParser
from datetime import date
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.intuitive_splits.run import arithmetic_witnesses
from research.algorithm_growth.round6.nvent_year.run import rows
from research.algorithm_growth.round6.splits_2021_prices import run as prior


HERE = Path(__file__).resolve().parent
TERMS, SPLITS, RESULT = (HERE / name for name in ('cash_terms.csv', 'split_terms.csv', 'result.json'))
ROOT, COVERAGE = prior.ROOT, prior.COVERAGE


def coverage_inputs(*, include_new_rights=False):
    protocol, inputs = prior.previous.coverage_inputs(include_new_rights=True)
    inputs['valuation_paths'] = (*inputs['valuation_paths'], prior.MARKS)
    inputs['split_terms'] = (*inputs['split_terms'], prior.SPLITS)
    if include_new_rights:
        inputs['additional_terms'] = (*inputs['additional_terms'], TERMS)
        inputs['split_terms'] = (*inputs['split_terms'], SPLITS)
    return protocol, inputs


def verify_terms(protocol):
    cash = prior.previous.previous.cash
    days, _ = cash.clearing_extension()
    assert cash.terms_check.check_terms(TERMS, additional_sessions=days) == {'FRT': 1}
    term, = rows(TERMS)
    ex, conversion, record, pay = (date.fromisoformat(term[key]) for key in
                                   ('date', 'conversion_date', 'record_date', 'pay_date'))
    assert ex <= date.fromisoformat(protocol['development_cutoff']) < conversion <= record < pay
    assert term['security_id'] == term['legal_security_id'] == 'CUSIP.313747206'
    assert term['record_security_id'] == 'CUSIP.313745101'
    assert term['amount_usd'] == '1.07'
    assert all(term[key].startswith('https://') for key in ('identity_source_url', 'continuity_source_url'))
    split, = rows(SPLITS)
    assert split['record_date'] < split['distribution_date'] < split['date']
    bridge = cash.terms_check.bridge
    witness, = arithmetic_witnesses(SPLITS, archive_path=bridge.two_archives.MARKS)
    assert witness['prior_close_per_share_usd'] == '126.16'
    assert witness['position_close_usd'] == '127.82'
    return term, witness


def audit():
    protocol, inputs = coverage_inputs()
    term, witness = verify_terms(protocol)
    before = COVERAGE.run(ROOT, protocol, **inputs)
    _, updated = coverage_inputs(include_new_rights=True)
    after = COVERAGE.run(ROOT, protocol, **updated)
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare(before, after, tuple(path.relative_to(ROOT).as_posix() for path in (TERMS, SPLITS)), 1)
    rights = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights == {'before': 35, 'after': 33}
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    previous = json.loads(prior.RESULT.read_text())
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(value['before'] == previous['rights_changes'][group][key]['after']
                   for key, value in changes[group].items())
    return {'previous_result_sha256': COVERAGE.digest(prior.RESULT),
            'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path) for path in (TERMS, SPLITS)},
            'frt_terms': term, 'cnc_witness': witness, **changes}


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
