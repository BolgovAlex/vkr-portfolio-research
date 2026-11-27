"""Перекрестная сверка номинальных прав без проверки брокерских зачислений."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_dividend_basis import audit as basis


HERE = Path(__file__).resolve().parent
START = '2025-01-02'
END = '2026-02-02'
FLOAT_TOLERANCE = Fraction(1, 10**12)


def dated_symbols():
    _, months, rosters = source.panel.monthly_paths.frozen_rosters(basis.ROOT)
    schedules, _ = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(basis.ROOT, months, rosters)
    _, assignments, _ = source.dated_assignments(basis.ROOT, rosters, schedules)
    routes, dates, monthly_tickers = defaultdict(set), defaultdict(set), defaultdict(set)
    for (signal, day), issues in assignments.items():
        if START <= day <= END:
            month = day[:7]
            dates[month].add(day)
            for issue, (ticker, _) in issues.items():
                if issue in groups[signal]['pre_signal']:
                    routes[day, ticker].add(issue)
                    monthly_tickers[month].add(ticker)
    return routes, dates, monthly_tickers


def provider_rows(path, first, last, symbols, date_column, receipts):
    body = path.read_bytes()
    data = json.loads(body, parse_float=Decimal)
    verdict = data['window']['verdict']
    assert data['source'] == 'Strasmore Research' and not verdict['clipped'] and not verdict['outside']
    assert (verdict['requested_from'], verdict['requested_to']) == (first, last)
    chosen = ', '.join("'" + symbol + "'" for symbol in sorted(symbols))
    assert f"AND ticker IN ({chosen})" in data['sql']
    rows = data['rows']
    assert data['row_count'] == len(rows) and not data['truncated']
    assert len({row['id'] for row in rows}) == len(rows)
    assert all(first <= row[date_column] <= last and row['ticker'] in symbols for row in rows)
    receipts.append({'file': path.name, 'rows': len(rows), 'sha256': sha256(body).hexdigest()})
    return rows


def base_cash_terms():
    with gzip.open(basis.HERE / 'cash_terms.csv.gz', 'rt', newline='') as stream:
        terms = {(r['security_id'], r['provider_ex_date']): (
            r['symbol'], r['record_date'], r['scheduled_pay_date'], Fraction(r['source_amount_in_event_basis_usd']))
            for r in csv.DictReader(stream) if START <= r['provider_ex_date'] <= END}
    for r in basis.csv_rows(basis.HERE / 'unflagged_cash_terms.csv'):
        key = r['security_id'], r['bzx_ex_date']
        assert key not in terms and START <= key[1] <= END
        terms[key] = r['symbol'], r['issuer_record_date'], r['scheduled_pay_date'], Fraction(r['issuer_gross_usd'])
    return terms


def audit(raw):
    routes, dates, monthly_tickers = dated_symbols()
    receipts, observed, outside = [], defaultdict(list), 0
    for month, sessions in sorted(dates.items()):
        rows = provider_rows(raw / f'stocks_dividends_{month}.json', min(sessions), max(sessions),
                             monthly_tickers[month], 'ex_dividend_date', receipts)
        for row in rows:
            day = row['ex_dividend_date']
            issues = routes.get((day, row['ticker']), set())
            if len(issues) == 1:
                observed[next(iter(issues)), day].append(row)
            else:
                assert not issues, (day, row['ticker'], issues)
                outside += 1

    terms = base_cash_terms()
    assert observed.keys() <= terms.keys()
    issuer = {(r['symbol'], r['prior_ex_date']): r for r in basis.csv_rows(HERE / 'issuer_missing_control.csv')}
    components = {(r['symbol'], r['prior_ex_date']): r for r in basis.csv_rows(HERE / 'issuer_component_control.csv')}
    totals = Counter()
    missing_rows, seen_issuer, seen_components = [], set(), set()
    max_difference = Fraction(0)
    for (issue, day), (ticker, record, pay, amount) in sorted(terms.items()):
        key = ticker, day
        rows = observed.get((issue, day))
        if rows:
            assert {(r['ticker'], r['record_date'], r['pay_date'], r['currency']) for r in rows} == {
                (ticker, record, pay, 'USD')}
            dst = [Fraction(r['cash_amount']) for r in rows]
            difference = abs(sum(dst) - amount)
            assert difference <= FLOAT_TOLERANCE
            max_difference = max(max_difference, difference)
            if len(dst) > 1:
                r = components[key]
                assert (record, pay) == (r['record_date'], r['scheduled_pay_date'])
                assert sorted(dst) == sorted(Fraction(r[column]) for column in ('amount_one_usd', 'amount_two_usd'))
                seen_components.add(key)
            totals['matched'] += 1
            totals['float_serialization_differences'] += bool(difference)
        else:
            r = issuer.get(key)
            if r:
                assert (record, pay, amount) == (r['record_date'], r['pay_date'], Fraction(r['usd_per_share']))
                seen_issuer.add(key)
            missing_rows.append({'security_id': issue, 'symbol': ticker, 'prior_ex_date': day,
                                 'record_date': record, 'pay_date': pay, 'known_usd': basis.exact_amount(amount),
                                 'issuer_explicit_ex_date': r['issuer_explicit_ex_date'] if r else '',
                                 'issuer_control_url': r['issuer_source'] if r else ''})
    assert seen_issuer == issuer.keys() and seen_components == components.keys()

    symbols = set.union(*monthly_tickers.values())
    new_flags = provider_rows(raw / 'splits_full_range.json', START, END, symbols, 'execution_date', receipts)
    indexed = {(r['ticker'], r['execution_date']): r for r in new_flags}
    assert len(indexed) == len(new_flags)
    catalog = basis.event_classification()
    flags = []
    for (ticker, day), (price_factor, physical_factor) in sorted(catalog.items()):
        issues = routes.get((day, ticker), set())
        if not issues:
            continue
        issue, = issues
        row = indexed.pop((ticker, day), None)
        if row:
            assert (Fraction(row['split_to']) / Fraction(row['split_from'])) == price_factor
        flags.append({'security_id': issue, 'symbol': ticker, 'date': day,
                      'provider_classification': row['adjustment_type'] if row else '',
                      'price_adjustment_factor': str(price_factor), 'legal_parent_share_factor': str(physical_factor)})
    assert not indexed
    summary = {
        'first_session': START, 'last_session': END, 'sessions': sum(map(len, dates.values())),
        'symbols_in_dated_pre_signal_scope': len(symbols), 'known_cash_terms': len(terms),
        'provider_rows_inside_scope': sum(map(len, observed.values())), 'provider_rows_outside_dated_scope': outside,
        'cash_issue_dates_matched': totals['matched'], 'cash_issue_dates_absent_in_provider': len(missing_rows),
        'matched_cash_issue_dates_with_multiple_components': len(seen_components),
        'absent_cash_issue_dates_with_primary_terms': len(seen_issuer),
        'max_exact_rate_difference_usd': basis.exact_amount(max_difference),
        'cash_sums_differing_by_serialization': totals['float_serialization_differences'],
        'dated_split_catalog_flags': len(flags),
        'provider_flags_classified_as_split_with_parent_share_factor_one': sum(
            r['provider_classification'] == 'forward_split' and r['legal_parent_share_factor'] == '1' for r in flags),
        'verified_account_credit_rows': 0, 'portfolio_outcomes_read': False, 'raw_receipts': receipts,
    }
    return missing_rows, flags, summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    missing, flags, summary = audit(args.raw)
    outputs = {
        'missing_cash_terms.csv': basis.csv_text(missing),
        'split_classification.csv': basis.csv_text(flags),
        'evidence.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
    }
    for name, payload in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != payload:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(payload)
    print({k: v for k, v in summary.items() if k != 'raw_receipts'})


if __name__ == '__main__':
    main()
