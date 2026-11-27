"""Сверка общедоступных лент торговых остановок и выборок других площадок."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd


START_SIGNAL = '2023-09-29'
NEXT_SIGNAL = '2023-10-31'
ENTRY = '2023-10-02'
EXIT = '2023-11-01'
RSS_ROOT = 'https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts&haltdate='
NYSE_SAMPLES = 'https://ftp.nyse.com/Historical%20Data%20Samples/'
VENUES = {'AMEX': ('NYSE%20AMERICAN', '9'), 'NATIONAL': ('NYSE%20NATIONAL', '10')}
CTA_SUMMARY = 'https://ftp.nyse.com/cts_summary_files/'


def fingerprint(path):
    digest = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return {'bytes': path.stat().st_size, 'sha256': digest.hexdigest()}


def rosters(path):
    data = pd.read_parquet(path, columns=['signal_date', 'signal_at_utc', 'security_id', 'ticker',
                                         'ticker_known_at_utc', 'cusip_known_at_utc'])
    sets = {}
    for signal, count in ((START_SIGNAL, 437), (NEXT_SIGNAL, 442)):
        selected = data.loc[pd.to_datetime(data.signal_date).eq(signal)]
        assert len(selected) == count
        assert not selected.ticker.duplicated().any()
        assert not selected.security_id.duplicated().any()
        assert selected.ticker_known_at_utc.le(selected.signal_at_utc).all()
        assert selected.cusip_known_at_utc.le(selected.signal_at_utc).all()
        sets[signal] = dict(zip(selected.ticker, selected.security_id))
    return sets[START_SIGNAL], sets[NEXT_SIGNAL]


def sessions(path):
    with path.open(newline='') as stream:
        calendar = tuple(row['trade_date'] for row in csv.DictReader(stream) if ENTRY <= row['trade_date'] <= EXIT)
    assert len(calendar) == 23 and sorted(set(calendar)) == list(calendar)
    assert (calendar[0], calendar[-1]) == (ENTRY, EXIT)
    return calendar


def scan_halts(path, day, held, next_roster):
    root = ElementTree.parse(path).getroot()
    assert root.tag == 'rss'
    assert root.find('channel') is not None
    fields = ('IssueSymbol', 'Mkt', 'ReasonCode', 'HaltDate', 'HaltTime',
              'ResumptionDate', 'ResumptionQuoteTime', 'ResumptionTradeTime')
    records = [{node.tag.split('}')[-1]: node.text for node in item} for item in root.findall('./channel/item')]
    selected = []
    for raw in records:
        event = {field: raw[field] for field in fields}
        assert event['HaltDate'] == date.fromisoformat(day).strftime('%m/%d/%Y')
        ticker = event['IssueSymbol']
        held_issue = held.get(ticker)
        next_issue = next_roster.get(ticker) if day == EXIT else None
        if held_issue or next_issue:
            selected.append({'issue_held_at_october_signal': held_issue,
                             'issue_in_next_signal': next_issue, **event})
    return {'source': RSS_ROOT + date.fromisoformat(day).strftime('%m%d%Y'), 'file': path.name,
            **fingerprint(path), 'published_events': len(records), 'roster_matches': selected}


def scan_venue(path, roster, venue):
    counts = Counter()
    status = set()
    listings = defaultdict(set)
    auction_trades = []
    with gzip.open(path, 'rt', encoding='ascii') as stream:
        for line in stream:
            values = line.rstrip('\r\n').split(',')
            kind = values[0]
            counts[kind] += 1
            if kind == '3' and values[2] in roster:
                assert values[3] == venue
                listings[values[2]].add(values[5])
            elif kind == '34' and values[3] in roster:
                status.add(values[3])
            elif kind == '220' and values[9] == '6':
                if Decimal(values[6]) > 0 and int(values[7]) > 0:
                    auction_trades.append(values[3])
            elif kind not in ('3', '34', '220'):
                raise ValueError(f'Нужно проверить новый тип записи {kind}')
    assert all(len(codes) == 1 for codes in listings.values())
    return {'message_counts': dict(sorted(counts.items())),
            'listed_roster_tickers_by_exchange_code': dict(sorted(Counter(
                next(iter(codes)) for codes in listings.values()).items())),
            'roster_tickers_without_literal_listing_match': sorted(roster.keys() - listings.keys()),
            'roster_tickers_with_venue_status_message': len(status),
            'positive_closing_trades': len(auction_trades),
            'literal_roster_closing_trades': sum(symbol in roster for symbol in auction_trades)}


def scan_exit_marks(raw, held, next_roster):
    from tools.data_foundation.sources_cta_summary import parse_summary

    summary = raw / 'CTA.Summary.EODSUM.20231101.csv'
    rows, _, _, schema = parse_summary(summary.read_bytes(), held.keys() | next_roster.keys(),
                                       date.fromisoformat(EXIT))
    marks = {row['source_symbol']: row['cta_primary_listing_market']
             for row in rows if row['cta_primary_close_usd'] is not None}
    corrections = raw / 'CTA.Summary.CXE.20231101.csv'
    with corrections.open(newline='', encoding='ascii') as stream:
        next(stream)
        *records, trailer = csv.DictReader(stream)
    assert trailer['Msg Cat/Type'] == f'total {len(records)}'
    amended = sum(any(flag in row['saleCondition'] + row['origSaleCondition'] for flag in '6M9')
                  for row in records)
    return {'eodsum': {'source': CTA_SUMMARY + summary.name, 'file': summary.name, **fingerprint(summary),
                       'schema': schema,
                       'fresh_marks_by_primary_venue_for_held_roster': dict(sorted(Counter(
                           marks[ticker] for ticker in held.keys() & marks.keys()).items())),
                       'fresh_marks_by_primary_venue_for_next_signal_roster': dict(sorted(Counter(
                           marks[ticker] for ticker in next_roster.keys() & marks.keys()).items()))},
            'cxe': {'source': CTA_SUMMARY + corrections.name, 'file': corrections.name,
                    **fingerprint(corrections), 'rows': len(records), 'closing_condition_rows': amended}}


def audit(root, raw):
    admissions = root / 'research/data_foundation/s02/admissions.parquet'
    calendar = root / 'research/completion/m06_settlement_extension/trade_dates.csv'
    held, next_roster = rosters(admissions)
    rss = {}
    for day in sessions(calendar):
        stamp = date.fromisoformat(day).strftime('%m%d%Y')
        rss[day] = scan_halts(raw / f'nasdaq_halts_{stamp}.xml', day, held, next_roster)
    venues = {}
    for day in (ENTRY, '2023-10-03'):
        compact = day.replace('-', '')
        for venue, (folder, code) in VENUES.items():
            name = f'EQY_US_TAQ_{venue}_TRADES_{compact}.gz'
            path = raw / name
            venues[f'{day}/{venue}'] = {'source': f'{NYSE_SAMPLES}TAQ%20{folder}%20TRADES/{name}',
                                        'file': name, **fingerprint(path), **scan_venue(path, held, code)}
    return {'s02': fingerprint(admissions), 'calendar': fingerprint(calendar), 'held_roster': len(held),
            'next_signal_roster': len(next_roster), 'rss_days': len(rss),
            'rss_events': sum(day['published_events'] for day in rss.values()),
            'rss_roster_matches': sum(len(day['roster_matches']) for day in rss.values()),
            'nasdaq_trader_rss': rss, 'additional_venue_trades': venues,
            'exit_cta_marks_and_corrections': scan_exit_marks(raw, held, next_roster)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.root, args.raw)
    if args.check and result != json.loads(Path(__file__).with_name('auctions_receipt.json').read_text()):
        raise SystemExit('Квитанция площадок отличается')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
