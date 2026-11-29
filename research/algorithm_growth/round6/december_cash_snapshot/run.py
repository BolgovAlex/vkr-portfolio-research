"""Restore year-end 2021 cash rights from Nasdaq and issuer announcements."""

from argparse import ArgumentParser
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.csx_cash_terms import run as csx
from research.algorithm_growth.round6.final_year_cash_terms import run as cash
from research.algorithm_growth.round6.nvent_year.run import rows


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
ISSUER_TERMS = HERE / 'issuer_terms.csv'
CATALOG = HERE / 'nasdaq_catalog.json'
RESULT = HERE / 'result.json'
ROOT = cash.ROOT
COVERAGE = csx.COVERAGE
FROZEN = ROOT / 'data/release_v1/prices/events.csv.gz'


def verify_snapshots():
    terms = rows(TERMS)
    catalog = json.loads(CATALOG.read_text())
    by_symbol = {row['ticker']: row for row in catalog}
    assert len(terms) == len(catalog) == len(by_symbol) == 12
    assert by_symbol.keys() == {term['symbol'] for term in terms}
    frozen = pd.read_csv(FROZEN, dtype=str, usecols=['source_symbol', 'event_date', 'event_type',
                                                    'cash_source_sha256', 'cash_source_tier'])
    days, _ = cash.clearing_extension()
    assert len(cash.terms_check.check_terms(TERMS, additional_sessions=days)) == len(terms)
    observations = []
    for term in terms:
        symbol = term['symbol']
        day = term['date']
        request = by_symbol[symbol]
        assert day.startswith('2021-12-') and request['provider_symbol'] == symbol
        assert request['url'] == term['source_url'] and request['http_status'] == 200
        source = HERE / 'raw' / f'nasdaq_div_{symbol}.json'
        assert source.stat().st_size == request['bytes'] and COVERAGE.digest(source) == request['sha256']
        matched = frozen.loc[frozen.source_symbol.eq(symbol) & frozen.event_date.eq(day)]
        assert len(matched) == 1 and matched.event_type.item() == 'dividends'
        assert matched.cash_source_tier.item() == 'exchange_API_nominal_cash'
        assert matched.cash_source_sha256.item() == request['sha256']
        events = json.loads(source.read_text())['data']['dividends']['rows']
        (event,) = [row for row in events if row['exOrEffDate'] == date.fromisoformat(day).strftime('%m/%d/%Y')]
        declared = datetime.strptime(event['declarationDate'], '%m/%d/%Y').date().isoformat()
        assert declared < day and event['type'] == 'Cash' and event['currency'] == 'USD'
        assert Decimal(event['amount'].removeprefix('$')) == Decimal(term['amount_usd']) > 0
        assert event['recordDate'] == date.fromisoformat(term['record_date']).strftime('%m/%d/%Y')
        assert event['paymentDate'] == date.fromisoformat(term['pay_date']).strftime('%m/%d/%Y')
        observations.append({'date': day, 'symbol': symbol, 'declaration_date': declared,
                             'amount_usd': term['amount_usd'], 'record_date': term['record_date'],
                             'pay_date': term['pay_date'], 'snapshot_sha256': request['sha256']})
    return observations


def audit():
    verified = verify_snapshots()
    additional_sessions, _ = cash.clearing_extension()
    issuers = cash.terms_check.check_terms(ISSUER_TERMS, additional_sessions=additional_sessions)
    assert len(issuers) == 8 and set(issuers.values()) == {1}
    assert not issuers.keys() & {entry['symbol'] for entry in verified}
    count = len(verified) + len(issuers)
    protocol, inputs = cash.coverage_inputs()
    inputs['additional_terms'] = (*inputs['additional_terms'], cash.TERMS, csx.TERMS)
    before = COVERAGE.run(ROOT, protocol, **inputs)
    added = (TERMS, ISSUER_TERMS)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'additional_terms': (*inputs['additional_terms'], *added)})
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare(before, after, tuple(path.relative_to(ROOT).as_posix() for path in added), count)
    reference = json.loads(csx.RESULT.read_text())
    assert all(change['before'] == reference['unique_unresolved_rights'][key]['after']
               for key, change in changes['unique_unresolved_rights'].items())
    rights = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights['before'] - rights['after'] == count
    return {
        'previous_result_sha256': COVERAGE.digest(csx.RESULT),
        'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path)
                          for path in (*added, CATALOG, FROZEN, cash.CNS)},
        'observed_cash_events': verified,
        'issuer_cash_events': issuers,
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
