"""Сверка номинальной ставки и даты ex-dividend с таблицами эмитентов."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

import exchange_calendars as xcals

from research.completion.s01_dividend_basis import audit as basis


HERE = Path(__file__).resolve().parent
AMOUNTS = basis.HERE / 'cash_terms.csv.gz'


def audit():
    terms = basis.csv_rows(HERE / 'issuer_terms.csv')
    sources = {(r['symbol'], r['record_date']): r for r in terms}
    assert len(sources) == len(terms)
    tickers = {r['symbol'] for r in terms}
    market = xcals.get_calendar('XNYS')
    verified = []
    differences = []
    with gzip.open(AMOUNTS, 'rt', newline='') as stream:
        for row in csv.DictReader(stream):
            symbol = row['symbol']
            if symbol not in tickers:
                continue
            term = sources.pop((symbol, row['record_date']))
            gross = Fraction(term['gross_usd_per_share'])
            provider = Fraction(row['yahoo_amount_reversing_all_provider_flags_usd'])
            assert gross == Fraction(row['source_amount_in_event_basis_usd'])
            assert term['scheduled_pay_date'] == row['scheduled_pay_date']
            diff = gross - provider
            rounded = Decimal(term['gross_usd_per_share']).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
            differences.append(diff)
            primary_ex = term['issuer_stated_ex_date']
            market_ex = row['provider_ex_date']
            convention_ex = row['standard_ex_date_by_settlement']
            verified.append({
                'security_id': row['security_id'], **term, 'base_ex_date': market_ex,
                'ordinary_settlement_ex_date': convention_ex, 'source_ex_differs': primary_ex != market_ex,
                'issuer_ex_is_exchange_session': market.is_session(date.fromisoformat(primary_ex)),
                'difference_issuer_minus_yahoo_usd': basis.exact_amount(diff),
                'yahoo_equals_issuer_rounded_to_three_decimals': Fraction(rounded) == provider,
                'on_boundary_in_dated_scope': row['on_entry'] == 'True' or row['on_exit'] == 'True',
            })
    assert not sources
    outliers = [r for r in verified if r['source_ex_differs']]
    return verified, {
        'source_tables': sorted(tickers),
        'verified_amount_and_record_and_pay_terms': len(verified),
        'counts_by_symbol': dict(sorted(Counter(r['symbol'] for r in verified).items())),
        'distinct_issuer_and_yahoo_rate': sum(bool(x) for x in differences),
        'yahoo_equals_issuer_rounded_to_three_decimals': sum(
            r['yahoo_equals_issuer_rounded_to_three_decimals'] for r in verified),
        'max_absolute_issuer_and_yahoo_rate_delta_usd': basis.exact_amount(max(map(abs, differences))),
        'different_issuer_ex_date': len(outliers),
        'different_issuer_ex_date_on_exchange_holiday_or_weekend': sum(
            not row['issuer_ex_is_exchange_session'] for row in outliers),
        'different_issuer_ex_date_where_baseline_matches_ordinary_settlement': sum(
            r['base_ex_date'] == r['ordinary_settlement_ex_date'] for r in outliers),
        'different_issuer_ex_dates_affecting_interval_boundary': sum(r['on_boundary_in_dated_scope'] for r in outliers),
        'base_terms_sha256': sha256(AMOUNTS.read_bytes()).hexdigest(),
        'verified_account_credit_rows': 0,
        'portfolio_outcomes_read': False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, info = audit()
    for name, payload in {
        'comparison.csv': basis.csv_text(rows),
        'evidence.json': json.dumps(info, ensure_ascii=False, indent=2) + '\n',
    }.items():
        path = HERE / name
        if args.check:
            if path.read_text() != payload:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(payload)
    print(info)


if __name__ == '__main__':
    main()
