"""Confirm the six-decimal post-split CSX cash right in the S09 windows."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.final_year_cash_terms import run as previous
from research.algorithm_growth.round6.nvent_year.run import rows


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
SNAPSHOT = HERE / 'nasdaq_response.json'
REQUEST = HERE / 'nasdaq_request.json'
RESULT = HERE / 'result.json'
ROOT = previous.ROOT
COVERAGE = previous.baseline.aon.coverage


def verify_cash_right():
    assert previous.terms_check.check_terms(TERMS) == {'CSX': 1}
    (term,) = rows(TERMS)
    rate = (Decimal('0.28') / 3).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
    assert Decimal(term['amount_usd']) == rate
    request = json.loads(REQUEST.read_text())
    assert request['status'] == 'downloaded' and request['http_status'] == 200
    assert request['ticker'] == request['provider_symbol'] == term['symbol']
    assert request['bytes'] == SNAPSHOT.stat().st_size and request['sha256'] == COVERAGE.digest(SNAPSHOT)
    table = json.loads(SNAPSHOT.read_text())['data']['dividends']['rows']
    (row,) = [item for item in table if item['exOrEffDate'] == date.fromisoformat(term['date']).strftime('%m/%d/%Y')]
    assert row['type'] == 'Cash' and row['currency'] == 'USD'
    assert Decimal(row['amount'].removeprefix('$')) == rate
    assert row['recordDate'] == date.fromisoformat(term['record_date']).strftime('%m/%d/%Y')
    assert row['paymentDate'] == date.fromisoformat(term['pay_date']).strftime('%m/%d/%Y')
    return row


def audit():
    row = verify_cash_right()
    protocol, inputs = previous.coverage_inputs()
    inputs['additional_terms'] = (*inputs['additional_terms'], previous.TERMS)
    before = COVERAGE.run(ROOT, protocol, **inputs)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'additional_terms': (*inputs['additional_terms'], TERMS)})
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), 1)
    reference = json.loads(previous.RESULT.read_text())
    assert all(change['before'] == reference['unique_unresolved_rights'][key]['after']
               for key, change in changes['unique_unresolved_rights'].items())
    assert changes['unique_unresolved_rights']['possible_hold_unresolved_right'] == {'before': 107, 'after': 106}
    assert changes['unique_unresolved_rights']['possible_off_roster_unresolved_right'] == {'before': 1, 'after': 0}
    return {
        'previous_result_sha256': COVERAGE.digest(previous.RESULT),
        'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path) for path in (TERMS, REQUEST, SNAPSHOT)},
        'exchange_event': row,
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
