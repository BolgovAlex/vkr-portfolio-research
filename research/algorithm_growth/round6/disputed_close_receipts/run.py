"""Recover individual nominal closes with a dated price disclosure."""

from argparse import ArgumentParser
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.dhr_nominal_2018 import run as previous
from research.algorithm_growth.round6.nvent_year.run import cents, digest, rows
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = previous.ROOT, previous.COVERAGE
MARKS, RESULT = HERE / 'valuation_marks.csv', HERE / 'result.json'
PANEL = previous.basis.two_archives.YAHOO
IDS = {
    'HSIC': ('US.CIK0001000228.COMMON', 'CUSIP.806407102', Decimal('1.275')),
    'FAST': ('US.CIK0000815556.COMMON', 'CUSIP.311900104', Decimal('2')),
    'URBN': ('US.CIK0000912615.COMMON', 'CUSIP.917047102', Decimal('1')),
}


def check_receipts():
    data = rows(MARKS)
    native = pd.read_parquet(PANEL, columns=['date', 'source_symbol', 'security_id', 'volume',
                                             'ohlc_quality_valid', 'close_provider', 'source_split_normalization_factor'],
                             filters=[('source_symbol', 'in', list(IDS)), ('source_kind', '=', 'yahoo_1d')])
    native = native.set_index(['date', 'source_symbol'], verify_integrity=True)
    keys = set()
    for row in data:
        day, ticker, issue = (row[key] for key in ('date', 'ticker', 'security_id'))
        panel_id, expected_id, scale = IDS[ticker]
        quote = native.loc[day, ticker]
        price = Decimal(row['nominal_close_usd'])
        key = day, issue
        assert issue == expected_id and key not in keys and quote.security_id == panel_id
        assert quote.ohlc_quality_valid and quote.volume > 0
        assert Decimal(str(quote.source_split_normalization_factor)) == scale
        assert cents(Decimal(str(quote.close_provider)) * scale) == price
        numerator, quantity = Decimal(row['source_value_usd']), Decimal(row['source_quantity'])
        assert row['source_url'].startswith('https://') and numerator > 0 and quantity > 0
        assert cents(numerator / quantity) == price
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        keys.add(key)
    assert len(keys) == 19
    return keys


def coverage_inputs(*, include_receipts=False):
    upstream = previous.previous
    protocol, inputs = upstream.previous.previous.coverage_inputs(include_parent_marks=True)
    inputs['valuation_paths'] = (*inputs['valuation_paths'], upstream.previous.MARKS, upstream.MARKS, previous.MARKS)
    if include_receipts:
        inputs['valuation_paths'] = (*inputs['valuation_paths'], MARKS)
    return protocol, inputs


def audit():
    keys = check_receipts()
    protocol, inputs = coverage_inputs()
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)})
    old, new = (set(map(tuple, snapshot['missing_hold_marks'])) for snapshot in (before, after))
    assert len(old) == 174 and len(new) == 155 and old - new == keys and not new - old
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    return {'previous_result_sha256': digest(previous.RESULT),
            'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path) for path in (MARKS, PANEL)},
            'confirmed_keys': sorted(keys), 'added_execution_keys': 0, **changes}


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
