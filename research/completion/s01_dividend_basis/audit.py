"""Номинальная база денежных дивидендов в зарезервированных окнах S01."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from research.completion.s01_48_source_admission.audit import HERE as SOURCE, LATE_CANDIDATES
from research.completion.s01_monthly_paths.audit import csv_text
from tools.data_foundation import m02_reserved_quotes as quotes
from tools.data_foundation.m02_reserved_roster import archive_records
from tools.s04_next.calendar import calendar_releases


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EARLY = quotes.OUT / 'signal_coverage.parquet'
SETTLEMENT = HERE.parent / 'm06_settlement_extension/trade_dates.csv'
TABLE_COLUMNS = ['Ex-Dividend Date', 'Cash Amount', 'Record Date', 'Pay Date']
AMOUNT_TOLERANCE = Fraction(1, 100000)


def csv_rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def exact_amount(value):
    with localcontext() as context:
        context.prec = 35
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
    if Fraction(decimal) != value:
        return str(value)
    return format(decimal, 'f')


def ratio(text):
    a, b = map(int, text.split(':'))
    factor = Fraction(a, b)
    assert factor > 0
    return factor


def dividend_keys():
    columns = ['signal_date', 'security_id', 'ticker', 'provider_ticker']
    early = pd.read_parquet(EARLY, columns=[*columns, 'archive_sha256'])
    late = pd.read_parquet(ROOT / LATE_CANDIDATES, columns=columns)
    links = pd.concat([early.loc[early.signal_date.lt('2024-01-01')], late], ignore_index=True)
    links = links.set_index(columns[:2], verify_integrity=True)

    fields = ('symbol', 'calendar_terms_state', 'record_date', 'payment_date', 'rate_reported')
    result, signal_edges = {}, defaultdict(dict)
    with gzip.open(SOURCE / 'dividend_events.csv.gz', 'rt', newline='') as stream:
        for row in csv.DictReader(stream):
            if 'dividends' not in row['provider_event_types'].split('|'):
                continue
            issue, day, signal = row['security_id'], row['ex_session'], row['signal']
            link = links.loc[signal, issue]
            fields_row = {name: row[name] for name in fields}
            case = {**fields_row, 'archive_ticker': link.ticker, 'provider_symbol': link.provider_ticker}
            key = issue, day
            assert result.setdefault(key, case) == case
            signal_edges[key][signal] = 'entry' if row['at_entry'] == 'True' else (
                'exit' if row['at_exit'] == 'True' else 'inside')
    return result, signal_edges


def vendor_archives(needed):
    archives, receipts = {}, {}
    records = archive_records()
    for ticker in sorted(needed):
        record = records[ticker]
        path = quotes.january.PRICES / 'raw' / PureWindowsPath(record['file']).name
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        assert digest == record['sha256']
        source, = json.loads(raw, parse_float=Decimal)['chart']['result']
        meta = source['meta']
        assert needed[ticker] == {meta['symbol']} and meta['currency'] == 'USD'
        tz = ZoneInfo(meta['exchangeTimezoneName'])
        dividends, splits = defaultdict(list), {}
        events = source.get('events', {})
        for item in events.get('dividends', {}).values():
            day = datetime.fromtimestamp(item['date'], tz).date().isoformat()
            dividends[day].append(Fraction(item['amount']))
        for item in events.get('splits', {}).values():
            day = datetime.fromtimestamp(item['date'], tz).date().isoformat()
            assert day not in splits
            splits[day] = ratio(item['splitRatio'])
        archives[ticker] = dividends, splits
        receipts[ticker] = {'file': path.name, 'sha256': digest, 'downloaded_at_utc': record['downloaded_at_utc']}
    return archives, receipts


def event_classification():
    catalog = {}
    tables = (
        (SOURCE / 'verified_split_flags.csv', 'symbol', 'official_split_ratio'),
        (SOURCE / 'spin_off_flags.csv', 'parent_symbol', None),
        (HERE / 'additional_basis_events.csv', 'archive_ticker', 'physical_parent_share_ratio'),
    )
    for file, symbol_field, physical_field in tables:
        for row in csv_rows(file):
            key = row[symbol_field], row['provider_flag_date']
            assert key not in catalog
            catalog[key] = ratio(row['provider_split_ratio']), (
                ratio(row[physical_field]) if physical_field is not None else Fraction(1))
    return catalog


def multipliers(ticker, event_day, splits, catalog):
    provider = shares = Fraction(1)
    for day, flagged in sorted(splits.items()):
        if day <= event_day:
            continue
        quoted_flag, physical_ratio = catalog[ticker, day]
        assert quoted_flag == flagged
        provider *= flagged
        shares *= physical_ratio
    return provider, shares


def secondary_terms(pages):
    histories = {}
    receipts = json.loads((SOURCE / 'dividend_secondary_receipts.json').read_text())['symbol_receipts']
    for symbol, receipt in sorted(receipts.items()):
        histories[symbol] = defaultdict(set)
        if 'file' not in receipt:
            continue
        body = (pages / receipt['file']).read_bytes()
        assert len(body) == receipt['bytes'] and sha256(body).hexdigest() == receipt['sha256']
        try:
            tables = pd.read_html(StringIO(body.decode()), flavor='lxml')
        except ValueError as ex:
            if 'No tables found' not in str(ex):
                raise
            continue
        matches = [table for table in tables if list(table.columns) == TABLE_COLUMNS]
        if not matches:
            continue
        table, = matches
        for event, value, record, pay in table.itertuples(index=False, name=None):
            dates = pd.to_datetime([event, record, pay], format='%b %d, %Y', errors='coerce')
            if dates.isna().any():
                continue
            try:
                amount = Fraction(Decimal(str(value).removeprefix('$').replace(',', '')))
            except (InvalidOperation, ValueError, OverflowError):
                continue
            if amount > 0:
                e, r, p = [d.date().isoformat() for d in dates]
                histories[symbol][e].add((r, p, amount))
    return histories


def comparison(estimate, stated):
    if estimate is None or stated is None:
        return 'unresolved'
    if estimate == stated:
        return 'exact'
    if abs(estimate - stated) <= AMOUNT_TOLERANCE:
        return 'within_display_rounding'
    return 'different'


def settlement_calendar():
    issued = csv_rows(SETTLEMENT)
    book = json.loads((SOURCE / 'price_calendar.json').read_text())
    held_sessions = book['sessions_by_signal']['2025-12-31']
    start, terminal = date.fromisoformat(issued[-1]['trade_date']), date.fromisoformat(book['terminal'])
    appendix = xcals.get_calendar('XNYS').sessions_in_range(start, '2026-02-04')
    sessions = tuple(session.date() for session in appendix)
    assert date(2026, 1, 19) not in sessions
    assert list(map(str, sessions[:-2])) == held_sessions
    # В проверенном хвосте расписания NYSE и NSCC совпадают.
    releases = calendar_releases(sessions, sessions, terminal)
    rebuilt_start = releases.pop(start)
    assert str(rebuilt_start.settlement_date) == issued[-1]['candidate_settlement_date']
    assert str(rebuilt_start.first_open_with_proceeds) == issued[-1]['candidate_first_open_with_proceeds']
    extra = [{
        'trade_date': day.isoformat(), 'candidate_settlement_date': terms.settlement_date.isoformat(),
        'candidate_first_open_with_proceeds': terms.first_open_with_proceeds.isoformat(),
    } for day, terms in releases.items()]
    assert extra[-1] == {
        'trade_date': '2026-02-02', 'candidate_settlement_date': '2026-02-03',
        'candidate_first_open_with_proceeds': '2026-02-04',
    }
    return [*issued, *extra], extra, issued[-1]['candidate_settlement_date']


def audit(pages):
    cases, signal_edges = dividend_keys()
    wanted = defaultdict(set)
    for event in cases.values():
        wanted[event['archive_ticker']].add(event['provider_symbol'])
    archives, receipts = vendor_archives(wanted)
    history = secondary_terms(pages)
    catalog = event_classification()
    issuer = {(r['security_id'], r['provider_ex_date']): r
              for r in csv_rows(SOURCE / 'issuer_dividend_gap_terms.csv')}
    controls = {(r['symbol'], r['provider_ex_date']): r for r in csv_rows(HERE / 'issuer_crosschecks.csv')}
    controls_used = set()
    settlement, terminal_settlement, prior_last_settlement = settlement_calendar()
    due = [row['candidate_settlement_date'] for row in settlement]
    assert due == sorted(due)
    rows, differences = [], []
    for (issue, day), event in sorted(cases.items()):
        symbol, ticker = event['symbol'], event['archive_ticker']
        dividends, splits = archives[ticker]
        provider_factor, physical_factor = multipliers(ticker, day, splits, catalog)
        cash = dividends[day]
        archived = cash[0] if len(cash) == 1 else None
        transformed = archived * provider_factor if archived is not None and day not in splits else None
        baseline = event['calendar_terms_state']
        declared, published_ex, source_link = '', '', ''
        if baseline == 'terms_observed':
            terms_source = 'nasdaq_calendar'
            record_day, pay_day = event['record_date'], event['payment_date']
            stated = Fraction(event['rate_reported'])
            published_ex = day
        elif (issue, day) in issuer:
            terms_source = 'issuer'
            terms = issuer[issue, day]
            record_day, pay_day = terms['issuer_record_date'], terms['issuer_payment_date']
            stated = Fraction(terms['issuer_gross_usd_per_share'])
            declared, published_ex, source_link = exact_amount(stated), terms['issuer_ex_date'], terms['issuer_source']
        else:
            terms_source = 'stockanalysis'
            (record_day, pay_day, current_amount), = history[symbol][day]
            stated = current_amount * physical_factor if day not in splits else None
            published_ex = day

        case = controls.get((symbol, day))
        if case is not None:
            assert (symbol, day) not in controls_used
            controls_used.add((symbol, day))
            assert (record_day, pay_day) == (case['issuer_record_date'], case['issuer_payment_date'])
            declared, source_link = case['issuer_gross_usd_per_share'], case['issuer_source']
        standard_ex = (settlement[bisect_right(due, record_day)]['trade_date']
                       if due[0] <= record_day < due[-1] else None)
        edges = signal_edges[issue, day]
        if stated is not None and transformed is not None:
            differences.append(abs(stated - transformed))
        rows.append({
            'security_id': issue, 'symbol': symbol, 'provider_ex_date': day,
            'terms_source_ex_date': published_ex, 'terms_source': terms_source, 'archive_ticker': ticker,
            'observed_signal_rows': len(edges), 'on_entry': 'entry' in edges.values(), 'on_exit': 'exit' in edges.values(),
            'record_date': record_day, 'scheduled_pay_date': pay_day, 'standard_ex_date_by_settlement': standard_ex,
            'source_amount_as_displayed_usd': exact_amount(current_amount if terms_source == 'stockanalysis' else stated),
            'physical_share_factor_after_event': str(physical_factor), 'yahoo_flag_factor_after_event': str(provider_factor),
            'source_amount_in_event_basis_usd': exact_amount(stated) if stated is not None else '',
            'issuer_declared_amount_usd_if_checked': declared, 'issuer_source_if_checked': source_link,
            'yahoo_amount_as_displayed_usd': exact_amount(archived) if archived is not None else '',
            'yahoo_amount_reversing_all_provider_flags_usd': exact_amount(transformed) if transformed is not None else '',
            'yahoo_same_day_split_flag': day in splits,
            'yahoo_comparison_to_source': comparison(transformed, stated),
            'event_basis_amount_vs_issuer_crosscheck': comparison(stated, Fraction(declared)) if declared else '',
        })
    assert controls_used == controls.keys()
    rates_by_source = defaultdict(Counter)
    for row in rows:
        rates_by_source[row['terms_source']][row['yahoo_comparison_to_source']] += 1
    return rows, terminal_settlement, {
        'scope': 'declared or reconstructed gross per-share amounts and scheduled dates; no account credits',
        'unique_dividend_issue_dates': len(rows),
        'verified_account_credit_rows': 0,
        'portfolio_outcomes_read': False,
        'rates_by_source_and_yahoo_diagnostic_agreement': rates_by_source,
        'affected_by_physical_split': sum(row['physical_share_factor_after_event'] != '1' for row in rows),
        'affected_by_nonphysical_yahoo_flag_factor': sum(
            row['physical_share_factor_after_event'] != row['yahoo_flag_factor_after_event'] for row in rows),
        'issuer_crosscheck_rows': len(controls),
        'amount_displays_rounding_tolerance_usd': exact_amount(AMOUNT_TOLERANCE),
        'max_abs_difference_between_source_and_transformed_yahoo_usd': exact_amount(max(differences)),
        'cash_rates_on_interval_boundary_issue_dates': sum(row['on_entry'] or row['on_exit'] for row in rows),
        'additional_trade_days_in_terminal_diagnostic': len(terminal_settlement),
        'cash_terms_dates_covered_by_terminal_diagnostic': sum(
            prior_last_settlement <= row['record_date'] < due[-1] for row in rows),
        'dates_differing_from_ordinary_settlement': sum(
            row['standard_ex_date_by_settlement'] not in (None, row['provider_ex_date']) for row in rows),
        'dates_outside_ordinary_settlement_calendar': sum(row['standard_ex_date_by_settlement'] is None for row in rows),
        'source_file_sha256': {
            str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in (
                SOURCE / 'dividend_events.csv.gz', SOURCE / 'verified_split_flags.csv', SOURCE / 'spin_off_flags.csv',
                SOURCE / 'issuer_dividend_gap_terms.csv', SOURCE / 'dividend_secondary_receipts.json',
                SOURCE / 'price_calendar.json', SETTLEMENT, HERE / 'additional_basis_events.csv',
                HERE / 'issuer_crosschecks.csv',
            )
        },
        'yahoo_archives': receipts,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--pages', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, terminal_settlement, evidence = audit(args.pages)
    outputs = {
        'cash_terms.csv.gz': gzip.compress(csv_text(rows).encode(), mtime=0),
        'terminal_settlement_calendar.csv': csv_text(terminal_settlement).encode(),
        'evidence.json': (json.dumps(evidence, ensure_ascii=False, indent=2) + '\n').encode(),
    }
    for name, value in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_bytes() != value:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_bytes(value)
    print({key: value for key, value in evidence.items() if key != 'yahoo_archives'})


if __name__ == '__main__':
    main()
