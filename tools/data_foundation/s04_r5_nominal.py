"""Join frozen conditional close sources, preserving missing dates and price disagreements."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from csv import DictReader
from datetime import date, datetime
from decimal import Decimal as D
from gzip import open as open_gzip
from hashlib import sha256
from io import StringIO
from json import dumps, loads
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

import pandas as pd

from tools.data_foundation.s04_r5_quotes import OUT, PROTOCOL, QUOTES, SUMMARY, calendar, decode
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


VENDORS = OUT / 'vendor_receipts.json'
WIKI = OUT / 'quandl_wiki_excerpt.csv'
DOLT = OUT / 'dolt_ohlcv.csv.gz'
DOLT_RECEIPTS = OUT / 'dolt_receipts.json'
CHART = OUT / 'chartexchange_excerpt.csv'
CHART_RECEIPT = OUT / 'chartexchange_receipts.json'
STOOQ = OUT / 'stooq_2017_CDK_excerpt.csv'
MARKS = OUT / 'nominal_quotes.csv'
COVERAGE = OUT / 'quote_coverage.json'
EAST = ZoneInfo('America/New_York')
CENT = D('0.01')
DOLT_URL = 'https://www.dolthub.com/repositories/post-no-preference/stocks'


def csv_rows(path):
    with path.open(newline='', encoding='utf-8') as stream:
        return list(DictReader(stream))


def checked(path, digest):
    assert sha256(path.read_bytes()).hexdigest() == digest, path
    return path


def add(candidates, day, symbol, close, volume, grade, url):
    if not close or not volume or D(str(close)) <= 0 or int(D(str(volume))) <= 0:
        return
    raw = D(str(close))
    rounded = raw.quantize(D('0.0001'))
    item = (grade, rounded, int(D(str(volume))), url)
    candidates[day, symbol].append(item)


def load_cta(candidates):
    anchors = []
    sessions = set(calendar())
    for name in ('stages/s04/evidence_r4/spinoff_marks', 'stages/s04/evidence_r3/market'):
        folder = ROOT / 'research' / name
        manifest = folder / 'receipts.json'
        anchors.append(manifest)
        receipts = load_json(manifest)
        records = receipts['cta'] if 'cta' in receipts else receipts
        for day, record in records.items():
            path = folder / record['filename']
            if date.fromisoformat(day) not in sessions:
                continue
            if day == '2018-06-08':
                continue
            anchors.append(path)
            raw = checked(path, record['retained_sha256']).read_bytes().decode('ascii').split('\n', 1)[1]
            rows = list(zip(record['retained_original_lines'], DictReader(StringIO(raw)), strict=True))
            for symbol in sorted({x['Symbol'].strip() for _, x in rows}):
                row = decode({'date': day, 'url': record['url']}, rows, symbol)
                add(candidates, day, symbol, row['close_usd'], row['cta_volume'], 'cta_nyse_earlier', record['url'])
    for row in csv_rows(QUOTES):
        if row['status'].startswith('confirmed_fresh'):
            add(candidates, row['date'], row['symbol'], row['close_usd'], row['cta_volume'], 'cta_nyse_r5', row['source'])
    return [QUOTES, SUMMARY, *anchors]


def load_vendors(candidates):
    receipts = load_json(VENDORS)
    paths = [VENDORS]
    for symbol, item in receipts['yahoo_2020']['members'].items():
        path = checked(OUT / f'yahoo2020_{symbol}.csv', item['retained_sha256'])
        paths.append(path)
        for row in csv_rows(path):
            add(candidates, row['Date'], symbol, row['Close'], row['Volume'], 'yahoo_frozen_2020',
                receipts['yahoo_2020']['url'])
    for symbol, item in receipts['yahoo_direct'].items():
        path = checked(OUT / f'yahoo_{symbol}_through_2021.json', item['sha256'])
        paths.append(path)
        result, = load_json(path)['chart']['result']
        assert result['meta']['symbol'] == symbol and result['meta']['currency'] == 'USD'
        assert not result.get('events', {}).get('splits')
        quotes, = result['indicators']['quote']
        for stamp, close, volume in zip(result['timestamp'], quotes['close'], quotes['volume'], strict=True):
            day = str(datetime.fromtimestamp(stamp, EAST).date())
            assert day <= '2021-12-31'
            add(candidates, day, symbol, close, volume, 'yahoo_direct', item['url'])
    paths.append(checked(WIKI, receipts['quandl']['retained_sha256']))
    for row in csv_rows(WIKI):
        add(candidates, row['date'], row['ticker'], row['close'], row['volume'], 'quandl_wiki_unadjusted',
            receipts['quandl']['url'])
    return paths


def load_additional(candidates):
    paths = []
    if DOLT.exists():
        receipt = load_json(DOLT_RECEIPTS)
        paths.extend([checked(DOLT, receipt['sha256']), DOLT_RECEIPTS])
        with open_gzip(DOLT, 'rt', encoding='utf-8', newline='') as stream:
            for row in DictReader(stream):
                add(candidates, row['date'], row['act_symbol'], row['close'], row['volume'],
                    'dolt_nominal_community', DOLT_URL)
    if CHART.exists():
        receipt = load_json(CHART_RECEIPT)
        paths.extend([checked(CHART, receipt['sha256']), CHART_RECEIPT])
        for row in csv_rows(CHART):
            add(candidates, row['date'], row['symbol'], row['close'], row['volume'],
                'chartexchange_reported_close', receipt['urls'][row['symbol']])
    return paths


def review_basis(candidates):
    """Remove a trade-price basis mismatch and a CDK observation copied into the prior date."""
    ratios = []
    for (day, symbol), rows in candidates.items():
        if symbol != 'WPG' or not '2020-04-14' <= day < '2020-12-22':
            continue
        chart = [row for row in rows if row[0] == 'chartexchange_reported_close']
        nominal = [row for row in rows if row[0] == 'dolt_nominal_community']
        if len(chart) == len(nominal) == 1:
            ratios.append(chart[0][1] / nominal[0][1])
        candidates[day, symbol] = [row for row in rows if row not in chart]
    assert len(ratios) > 100 and abs(median(ratios) - 9) < D('0.01')

    receipt = load_json(VENDORS)['stooq_cdk']
    rows = csv_rows(checked(STOOQ, receipt['retained_sha256']))
    scaled = {row['Date']: D(row['Close']) for row in rows}
    ratios = []
    for day, close in scaled.items():
        if day >= '2014-10-28':
            continue
        nominal = {row[1] for row in candidates[day, 'CDK']}
        if len(nominal) == 1:
            ratios.append(close / nominal.pop())
    assert len(ratios) >= 15 and max(ratios) - min(ratios) < D('0.0002')
    factor = median(ratios)
    target, following = '2014-10-28', '2014-10-29'
    source = 'dolt_nominal_community'
    before, = [row for row in candidates[target, 'CDK'] if row[0] == source]
    after, = [row for row in candidates[following, 'CDK'] if row[0] == source]
    yahoo, = [row for row in candidates[target, 'CDK'] if row[0] == 'yahoo_frozen_2020']
    assert before == after and before[1] != yahoo[1]
    assert abs(scaled[target] - factor * yahoo[1]) <= D('0.003')
    assert abs(scaled[target] - factor * before[1]) > D('0.50')
    candidates[target, 'CDK'].remove(before)
    return {'basis_filter': 'WPG ChartExchange observations before 2020-12-22 are excluded; rebase factor 9',
            'cdk_duplicate': {'date': target, 'repeated_dolt_close_usd': str(before[1]),
                              'repeated_dolt_volume': before[2], 'stooq_adjusted_close': str(scaled[target]),
                              'yahoo_nominal_close_usd': str(yahoo[1]), 'historical_stooq_factor': str(factor),
                              'overlap_days': len(ratios), 'source': receipt['url']}}


def choose(candidates, day, symbol):
    rows = sorted(set(candidates[day, symbol]))
    venue = [row for row in rows if row[0].startswith('cta_nyse')]
    comparison = {row[0]: str(row[1]) for row in rows}
    if venue:
        assert len({row[1] for row in venue}) == 1
        grade, price, volume, source = venue[0]
    elif len(set(comparison.values())) == 1:
        grade, price, volume, source = rows[0]
    elif symbol == 'ADP' and len(comparison) == 3:
        # The archived WIKI open/high/low/close snapshot breaks four ties on the old ADP bridge.
        wiki, = [row for row in rows if row[0] == 'quandl_wiki_unadjusted']
        if not any(row[0] != wiki[0] and row[1] == wiki[1] for row in rows):
            return unresolved(comparison, rows)
        grade, price, volume, source = wiki
    else:
        return unresolved(comparison, rows)
    status = ('cta_nyse_agree' if venue else 'conditional_vendor_close')
    return {'close_usd': str(price), 'status': status, 'source_type': grade,
            'source': source, 'volume': volume, 'alternatives': dumps(comparison)}


def unresolved(comparison, rows):
    return {'close_usd': '', 'status': ('disagreement' if rows else 'missing'), 'source_type': '',
            'source': '', 'volume': '', 'alternatives': dumps(comparison)}



def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    candidates = defaultdict(list)
    paths = [PROTOCOL, *load_cta(candidates), *load_vendors(candidates), *load_additional(candidates)]
    audits = review_basis(candidates)
    paths.append(STOOQ)
    cdk = choose(candidates, '2014-10-01', 'CDK')
    adp = choose(candidates, '2014-10-01', 'ADP')
    assert D(cdk['close_usd']) == 31 and D(adp['close_usd']) == D('71.42')
    ratio = D(adp['close_usd']) / (D(adp['close_usd']) + D(cdk['close_usd']) / 3)
    assert (ratio * 100).quantize(CENT) == D('87.36')
    assert (D(cdk['close_usd']) / 3).quantize(CENT) == D('10.33')
    sessions = [str(day) for day in calendar()]
    rows = []
    coverage = {}
    for event in load_json(PROTOCOL)['events']:
        lower = sessions.index(event['ex_date'])
        upper = sessions.index(event['last_expected_quote'])
        parent, child = event['parent'], event['child']
        parent_end = sessions.index(event['parent_bridge_end'])
        for day in sessions[lower - 1:parent_end + 1]:
            rows.append({'date': day, 'symbol': parent, 'security_id': event['parent_id'],
                         **choose(candidates, day, parent)})
        child_rows = [{'date': day, 'symbol': child, 'security_id': event['child_id'],
                       **choose(candidates, day, child)} for day in sessions[lower:upper + 1]]
        rows.extend(child_rows)
        gaps = [row['date'] for row in child_rows if not row['close_usd']]
        first = child_rows.index(next(row for row in child_rows if not row['close_usd'])) if gaps else len(child_rows)
        coverage[child] = {'expected_sessions': len(child_rows), 'coverage': dict(Counter(row['status'] for row in child_rows)),
                           'start': event['ex_date'], 'last_expected_quote': event['last_expected_quote'],
                           'contiguous_from_ex_date': first, 'last_contiguous_session': child_rows[first-1]['date'] if first else None,
                           'gaps': gaps, 'source_counts': dict(Counter(row['source_type'] for row in child_rows if row['source_type'])),
                           'cta_to_vendor_price_conflicts': [
                               row['date'] for row in child_rows if row['status'] == 'cta_nyse_agree'
                               and len(set(loads(row['alternatives']).values())) > 1]}
    frame = pd.DataFrame(rows).sort_values(['date', 'symbol'])
    assert not frame.duplicated(['date', 'security_id']).any()
    body = frame.to_csv(index=False, lineterminator='\n').encode()
    if args.check:
        assert MARKS.read_bytes() == body
    else:
        MARKS.write_bytes(body)
    result = {'coverage': coverage, 'cdk_issuer_allocation_check': {'adp_usd': '71.42', 'cdk_usd': '31.00',
              'adp_allocation_pct': '87.36',
              'issuer_pdf': 'https://s205.q4cdn.com/887941133/files/doc_downloads/faq/Spin-off_of_CDK_Global_Inc-_Tax_Information.pdf'},
              'basis_audits': audits,
              'inputs': [file_info(path) for path in paths], 'code': file_info(Path(__file__)), 'output': file_info(MARKS)}
    if args.check:
        assert result == load_json(COVERAGE)
    else:
        save_json(COVERAGE, result)
    print({symbol: {k: v for k, v in item.items() if k not in ('gaps', 'cta_to_vendor_price_conflicts')}
           for symbol, item in coverage.items()}, flush=True)


if __name__ == '__main__':
    main()
