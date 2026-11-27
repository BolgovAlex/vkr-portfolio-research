"""Инвентаризация прав на фиксированном составе S02 и датах октября 2023."""

import argparse
import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re

import pandas as pd

from tools.data_foundation import m02_reserved_quotes as quotes
from tools.data_foundation.m02_reserved_roster import archive_records, coverage
from tools.s09 import m06_reserved_release_review as review
from tools.s09 import m06_reserved_settlement as settlement
from tools.stage_close.s03 import load_json


OUT = Path(__file__).resolve().parent
SIGNAL = '2023-09-29'
ENTRY = '2023-10-02'
EXIT = '2023-11-01'
CALENDAR_URL = 'https://api.nasdaq.com/api/calendar/dividends?date='


def sessions():
    published = pd.read_csv(review.OUT / 'by_month.csv', dtype=str).set_index('signal_date')
    assert published.at[SIGNAL, 'scheduled_trade_date'] == ENTRY
    assert published.at['2023-10-31', 'scheduled_trade_date'] == EXIT
    calendar = pd.read_csv(settlement.OUT / 'trade_dates.csv', dtype=str)
    days = calendar.loc[calendar.trade_date.between(ENTRY, EXIT), 'trade_date'].tolist()
    assert len(days) == 23
    return published.loc[SIGNAL], days


def archive_flags(roster):
    archives = archive_records()
    flags = {}
    for security_id, row in roster.loc[roster.provider_symbol_matches].sort_index().iterrows():
        archive = quotes.read_archive(archives[row.ticker], EXIT)
        assert archive.symbol == row.provider_ticker and archive.receipt['sha256'] == row.archive_sha256
        events = {(day, kind) for kind, dates in archive.events.items() for day in dates if ENTRY <= day <= EXIT}
        assert len({day for day, _ in events if day > ENTRY}) == row.holder_provider_or_known_event_days
        for day, kind in events:
            flags[security_id, day, kind] = True
    return flags


def calendar_date(value):
    return datetime.strptime(value, '%m/%d/%Y').date().isoformat()


def nasdaq_terms(raw, tickers, days):
    events, receipts = {}, {}
    for day in days:
        blob = (raw / f'NASDAQ_DIVIDEND_{day}.json').read_bytes()
        document = json.loads(blob, parse_float=Decimal)
        body = document['data']['calendar']
        assert document['status']['rCode'] == 200
        expected = date.fromisoformat(day)
        assert datetime.strptime(body['asOf'], '%a, %b %d, %Y').date() == expected
        rows = body['rows'] or []
        receipt = {'bytes': len(blob), 'sha256': sha256(blob).hexdigest(), 'rows': len(rows),
                   'rows_with_announcement_after_ex_date': 0}
        for row in rows:
            ex_date = calendar_date(row['dividend_Ex_Date'])
            assert ex_date == day
            announced = row.get('announcement_Date')
            if announced and calendar_date(announced) > ex_date:
                receipt['rows_with_announcement_after_ex_date'] += 1
            ticker = row['symbol']
            if ticker not in tickers:
                continue
            key = (tickers[ticker], ex_date, 'dividends')
            assert key not in events
            terms = {'date': ex_date, 'nasdaq_url': CALENDAR_URL + day,
                     'calendar_announcement_date': calendar_date(announced) if announced else '',
                     'calendar_record_date': calendar_date(row['record_Date']),
                     'calendar_pay_date': calendar_date(row['payment_Date']),
                     'calendar_cash_usd': str(row['dividend_Rate'])}
            if announced:
                assert terms['calendar_announcement_date'] <= ex_date
            assert ex_date <= terms['calendar_record_date'] <= terms['calendar_pay_date']
            assert Decimal(terms['calendar_cash_usd']) > 0
            events[key] = terms
        receipts[day] = receipt
    return events, receipts


def issuer_terms(roster, flags, calendar):
    evidence = {}
    with (OUT / 'rights_terms.csv').open(newline='') as stream:
        for row in csv.DictReader(stream):
            key = (row['security_id'], row['date'], row['kind'])
            assert key not in evidence and row['ticker'] == roster.at[row['security_id'], 'ticker']
            assert ENTRY <= row['date'] <= EXIT and row['issuer_source'].startswith('https://')
            if row['kind'] == 'dividends':
                assert key in flags or key in calendar
                sequence = [row[field] for field in ('announcement_date', 'date', 'record_date', 'pay_date')
                            if row[field]]
                assert sequence == sorted(sequence) and Decimal(row['cash_usd']) > 0
                if key in calendar:
                    corroboration = calendar[key]
                    for field in ('record_date', 'pay_date'):
                        if row[field]:
                            assert row[field] == corroboration[f'calendar_{field}']
                    assert Decimal(row['cash_usd']) == Decimal(corroboration['calendar_cash_usd'])
            evidence[key] = row
    return evidence


def public_trader_alerts(raw, tickers):
    matches, files = [], []
    for number in range(550, 650):
        ident = f'ECA2023-{number}'
        blob = (raw / 'eca' / f'{ident}.html').read_bytes()
        title = re.search(r'<title[^>]*>(.*?)</title>', blob.decode('utf-8', 'replace'), re.S)
        name = ' '.join(unescape(title[1]).split())
        assert name.startswith(f'Equity Corporate Actions Alert #2023 - {number} ')
        files.append((ident, sha256(blob).hexdigest()))
        exact_tickers = set(re.findall(r'\(([A-Z][A-Z./]{0,10})\)', name)) & tickers.keys()
        for ticker in sorted(exact_tickers):
            matches.append({'security_id': tickers[ticker], 'ticker': ticker,
                            'source': f'https://www.nasdaqtrader.com/TraderNews.aspx?id={ident}'})
    payload = json.dumps(files, separators=(',', ':')).encode()
    return {'first': files[0][0], 'last': files[-1][0], 'responses': len(files),
            'combined_sha256': sha256(payload).hexdigest(), 'exact_title_ticker_matches': matches}


def term_status(kind, issuer):
    if not issuer:
        return 'no_primary_terms'
    if kind != 'dividends':
        return 'primary_partial_non_cash'
    complete = all(issuer[field] for field in ('announcement_date', 'record_date', 'pay_date', 'cash_usd'))
    return 'primary_cash_terms' if complete else 'primary_partial_cash_terms'


def collect(raw):
    published, days = sessions()
    roster = coverage(SIGNAL)
    assert len(roster) == int(published.dated_s02_issues)
    assert roster.joint_candidate.sum() == int(published.conditional_cfo_and_next_mark)
    assert roster.ticker.is_unique
    assert pd.to_datetime(roster.next_scheduled_session).eq(ENTRY).all()
    assert pd.to_datetime(roster.holder_exit_session).eq(EXIT).all()
    assert not roster.strict_ledger_available.any()
    tickers = {ticker: security_id for security_id, ticker in roster.ticker.items()}
    flags = archive_flags(roster)
    calendar, receipts = nasdaq_terms(raw, tickers, days)
    alerts = public_trader_alerts(raw, tickers)
    issuer = issuer_terms(roster, flags, calendar)
    events = []
    for security_id, day, kind in sorted(flags.keys() | calendar.keys() | issuer.keys()):
        key = security_id, day, kind
        ev = issuer.get(key, {})
        issue = roster.loc[security_id]
        events.append({
            'security_id': security_id, 'ticker': issue.ticker, 'date': day, 'kind': kind,
            'joint_candidate': bool(issue.joint_candidate), 'on_entry': day == ENTRY,
            'provider_flag': key in flags, **calendar.get(key, {}),
            'issuer_status': term_status(kind, ev),
            **{field: ev.get(field, '') for field in ('announcement_date', 'record_date', 'pay_date', 'cash_usd',
                                                     'child_ticker', 'shares_per_parent', 'issuer_source',
                                                     'extra_source', 'notes')},
        })
    events = pd.DataFrame(events)
    assert not events.duplicated(['security_id', 'date', 'kind']).any()
    by_issue = roster[['ticker', 'joint_candidate', 'provider_symbol_matches',
                       'holder_ticker_cusip_change_observed_in_s02']].sort_index()
    by_issue = by_issue.rename(columns={'provider_symbol_matches': 'provider_flag_archive_available'})
    grouped = events.assign(verified=events.issuer_status.eq('primary_cash_terms'),
                            non_cash=events.issuer_status.eq('primary_partial_non_cash')).groupby('security_id')
    provider_counts = grouped.provider_flag.sum().reindex(by_issue.index, fill_value=0).astype('Int64')
    by_issue['observed_provider_event_flags'] = provider_counts.where(by_issue.provider_flag_archive_available)
    by_issue['observed_event_keys'] = grouped.size().reindex(by_issue.index, fill_value=0)
    by_issue['verified_event_terms'] = grouped.verified.sum().reindex(by_issue.index, fill_value=0)
    by_issue['partly_verified_reorganizations'] = grouped.non_cash.sum().reindex(by_issue.index, fill_value=0)
    by_issue['unresolved_observed_flags'] = by_issue.observed_event_keys - by_issue.verified_event_terms
    by_issue['complete_rights_path'] = False
    by_issue = by_issue.reset_index()

    def counts(issues, known):
        return {'issues': len(issues), 'provider_archives': int(issues.provider_flag_archive_available.sum()),
                'provider_flags': int(known.provider_flag.sum()),
                'provider_flags_on_entry': int((known.provider_flag & known.on_entry).sum()),
                'observed_event_keys_on_entry': int(known.on_entry.sum()),
                'provider_flags_after_entry': int((known.provider_flag & ~known.on_entry).sum()),
                'nasdaq_calendar_events': int(known.nasdaq_url.notna().sum()),
                'observed_event_keys': len(known),
                'primary_cash_terms': int(known.issuer_status.eq('primary_cash_terms').sum()),
                'primary_partial_cash_terms': int(known.issuer_status.eq('primary_partial_cash_terms').sum()),
                'primary_partial_reorganizations': int(known.issuer_status.eq('primary_partial_non_cash').sum()),
                'remaining_observed_events_without_full_terms':
                    int(known.issuer_status.ne('primary_cash_terms').sum()),
                'complete_rights_paths': int(issues.complete_rights_path.sum())}

    frozen = load_json(review.FREEZE)['reserved']
    assert frozen['admission'] is False and frozen['hypothesis_status'] == 'not_evaluated'
    summary = {'signal': SIGNAL, 'entry': ENTRY, 'holder_exit': EXIT, 'sessions': len(days),
               'full_s02': counts(by_issue, events),
               'conditional_m06': counts(by_issue.loc[by_issue.joint_candidate], events.loc[events.joint_candidate]),
               'nasdaq_calendar': receipts,
               'nasdaq_public_reorganization_alerts': alerts,
               'nasdaq_rows_across_dates': sum(r['rows'] for r in receipts.values()),
               'nasdaq_dates_with_empty_rows': [day for day, r in receipts.items() if not r['rows']],
               'strict_admission': frozen['admission'], 'hypothesis_status': frozen['hypothesis_status']}
    return events, by_issue, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    events, by_issue, summary = collect(args.raw)
    outputs = {'rights_events.csv': events.to_csv(index=False, lineterminator='\n'),
               'rights_by_issue.csv': by_issue.to_csv(index=False, lineterminator='\n'),
               'rights_summary.json': json.dumps(summary, indent=2, ensure_ascii=False) + '\n'}
    for filename, content in outputs.items():
        if args.check:
            assert (OUT / filename).read_text() == content, filename
        else:
            (OUT / filename).write_text(content)
    print('rights', summary['full_s02'], summary['conditional_m06'])


if __name__ == '__main__':
    main()
