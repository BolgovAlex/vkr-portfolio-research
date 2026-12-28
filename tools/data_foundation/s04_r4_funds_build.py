"""Build and verify conditional Treasury ETF quote and issuer payment inputs for S04."""

from collections import Counter
import argparse
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.data_foundation.s04_r4_funds_fetch import (
    ROOT, WORK, SYMBOLS, YEARS, expected_sessions, nasdaq_url, yahoo_url,
)


OUT = ROOT / 'research/stages/s04/evidence_r4/funds'
IDS = {'SHY': 'CUSIP.464287457', 'IEF': 'CUSIP.464287440'}
ISSUER_INPUTS = ROOT / 'research/studies/drawdown_control/inputs'
USD_CENT = Decimal('.01')
NASDAQ_OFFSET = 1477
RELEASED = ['cta_filtered.jsonl', 'cta_2020_tape_ab_control.json', 'distributions.csv', 'issuer_excerpt.json',
            *[f'quotes_{year}.csv' for year in YEARS],
            *[f'yahoo_{symbol}_{year}.json' for year in YEARS for symbol in SYMBOLS],
            *[f'nasdaq_historical_{symbol}_2020.json' for symbol in SYMBOLS]]
SOURCE_MANIFEST = ISSUER_INPUTS / 'defensive_funds_manifest.json'
FIELDS = ['date', 'symbol', 'security_id', 'listing_mic', 'close_usd', 'volume_shares',
          'source', 'close_scope', 'quote_status', 'yahoo_close_usd', 'yahoo_volume_shares',
          'close_difference_usd', 'comparison', 'primary_venue_close_usd',
          'primary_venue_volume_shares', 'source_url', 'source_line', 'primary_venue_source_line',
          'cta_consolidated_volume_raw', 'cta_venue_volume_raw', 'cta_suffix']
EVENT_FIELDS = ['symbol', 'security_id', 'ex_date', 'record_date', 'pay_date', 'nominal_amount',
                'issuer_income', 'issuer_st_cap_gains', 'issuer_lt_cap_gains',
                'issuer_return_of_capital', 'broker_credit_date', 'source_row_sha256', 'source_url']


def compact(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode()


def write_csv(path, fields, rows):
    result = io.StringIO(newline='')
    writer = csv.DictWriter(result, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    path.write_bytes(result.getvalue().encode())


def read_issuer(symbol, manifest):
    from lxml import etree

    from tools.s07.defensive_funds import DISTRIBUTIONS, HISTORY, dated_rows

    path = WORK / symbol.lower()
    payload = path.read_bytes()
    assert sha256(payload).hexdigest() == manifest['workbook_sha256'], symbol
    parser = etree.XMLParser(recover=True, no_network=True, resolve_entities=False)
    workbook = etree.fromstring(payload, parser)
    assert set(e.message for e in parser.error_log) <= {
        "EntityRef: expecting ';'", 'xmlParseEntityRef: no name',
    }
    history = dated_rows(workbook, 'Historical', HISTORY, 0)
    payouts = dated_rows(workbook, 'Distributions', DISTRIBUTIONS, 1)
    wanted = {date.fromisoformat(item) for year in YEARS for item in expected_sessions(year)}
    return {day: (historical, payouts.get(day)) for day, historical in history.items()
            if day in wanted}


def issuer_events(symbol, known_hashes, manifest, published):
    write_rows, anchors, split_max = [], [], {}
    with localcontext() as context:
        context.prec = 40
        for year in YEARS:
            sessions = [date.fromisoformat(day) for day in expected_sessions(year)]
            split_max[str(year)] = Decimal(0)
            prior_nav = None
            for day in sessions:
                historical, payout = published[day]
                row_hash = sha256(compact([symbol, day.isoformat(), historical, payout])).hexdigest()
                assert row_hash == known_hashes[(symbol, day.isoformat())]
                nav = Decimal(historical[1])
                assert nav > 0 and Decimal(historical[3]) > 0
                if prior_nav is not None:
                    change = abs(nav / prior_nav - 1)
                    assert change < Decimal('.10'), (symbol, day, change)
                    split_max[str(year)] = max(split_max[str(year)], change)
                prior_nav = nav
                amount = Decimal(0) if historical[2] == '--' else Decimal(historical[2])
                assert amount == (Decimal(payout[3]) if payout else Decimal(0))
                anchors.append([day.isoformat(), historical, payout, row_hash])
                if not payout:
                    continue
                record, ex, pay = (datetime.strptime(value, '%b %d, %Y').date() for value in payout[:3])
                assert record >= ex == day and pay > record
                total, income, short, long, capital = map(Decimal, payout[3:])
                assert total > 0 and total == income + short + long + capital
                write_rows.append(dict(zip(EVENT_FIELDS, [symbol, IDS[symbol], ex, record, pay,
                                       total, income, short, long, capital, '', row_hash,
                                       manifest['download_url']], strict=True)))
    return write_rows, anchors, {yr: str(move) for yr, move in split_max.items()}


def yahoo_source(symbol, year, out, frozen):
    name = f'yahoo_{symbol}_{year}'
    payload = (frozen / f'{name}.json' if frozen else WORK / name).read_bytes()
    data = json.loads(payload)['chart']['result'][0]
    assert data['meta']['symbol'] == symbol and data['meta']['currency'] == 'USD'
    assert data['meta']['instrumentType'] == 'ETF'
    utc_dates = [datetime.fromtimestamp(v, timezone.utc).date().isoformat() for v in data['timestamp']]
    q = data['indicators']['quote'][0]
    quotes = {}
    for day, o, h, l, c, v in zip(utc_dates, q['open'], q['high'], q['low'], q['close'], q['volume'],
                                  strict=True):
        assert l <= min(o, c) <= max(o, c) <= h and l > 0 and v > 0, (symbol, day)
        quotes[day] = (Decimal(str(c)).quantize(USD_CENT, rounding=ROUND_HALF_UP), v)
    assert list(quotes) == expected_sessions(year)
    assert not data.get('events', {}).get('splits'), (symbol, year)
    dividends = {datetime.fromtimestamp(int(stamp), timezone.utc).date().isoformat(): Decimal(str(v['amount']))
                 for stamp, v in data.get('events', {}).get('dividends', {}).items()}
    (out / f'{name}.json').write_bytes(payload)
    return quotes, dividends


def nasdaq_source(symbol, out, frozen):
    name = f'nasdaq_historical_{symbol}_2020'
    payload = (frozen / f'{name}.json' if frozen else WORK / name).read_bytes()
    data = json.loads(payload)['data']
    assert data['symbol'] == symbol
    quotes = {}
    for row in data['tradesTable']['rows']:
        day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
        assert day not in quotes
        o, h, l, c = (Decimal(row[field].strip('$')) for field in ['open', 'high', 'low', 'close'])
        v = int(row['volume'].replace(',', ''))
        assert l <= min(o, c) <= max(o, c) <= h and l > 0 and v > 0, (symbol, day)
        quotes[day] = (c, v)
    assert sorted(quotes) == expected_sessions(2020)
    (out / f'{name}.json').write_bytes(payload)
    return quotes


def cta_source(out, frozen):
    if frozen:
        inputs = {}
        for line in (frozen / 'cta_filtered.jsonl').read_bytes().splitlines():
            source = json.loads(line)
            day = source.pop('date')
            assert day not in inputs
            inputs[day] = source
    else:
        inputs = {path.stem.removeprefix('cta_'): json.loads(path.read_bytes())
                  for path in sorted(WORK.glob('cta_2014-*.json'))}
    sources = {}
    for day, source in inputs.items():
        names = next(csv.reader([source['header']]))
        keys = {}
        for line_number, line in source['selected']:
            parts = dict(zip(names, next(csv.reader([line]))))
            symbol = parts['Symbol'].strip()
            if parts['Network'] != 'B' or parts['Suffix'].strip() not in ('', 'XD'):
                continue
            if parts['MsgType'] == 'Part_EOD' and parts['PartId'] != 'NYSE_ARCA':
                continue
            key = (symbol, parts['MsgType'], parts['Suffix'].strip())
            order = (parts['OutputTime'], int(parts['SeqNum']), line_number)
            if key not in keys or order > keys[key][0]:
                keys[key] = (order, parts)
        sources[day] = (source, keys)
    (out / 'cta_filtered.jsonl').write_bytes(b''.join(
        compact({'date': day, **source}) + b'\n' for day, (source, _) in sources.items()))
    path = (frozen / 'cta_2020_tape_ab_control.json' if frozen else WORK / 'cta_2020-03-18.json')
    tape_ab = json.loads(path.read_bytes())
    assert tape_ab['selected'] == [] and tape_ab['receipt']['url'].endswith('.20200318.csv')
    (out / 'cta_2020_tape_ab_control.json').write_bytes(compact(tape_ab) + b'\n')
    return sources


def cta_price(day, symbol, is_ex_date, sources):
    if day not in sources:
        return None
    source, keys = sources[day]
    suffix = 'XD' if is_ex_date else ''
    result = []
    for kind in ('Con_EOD', 'Part_EOD'):
        item = keys.get((symbol, kind, suffix))
        if item is None:
            return None
        order, row = item
        close = Decimal(row['LastPrice'].strip().strip('_'))
        volume = int(row['TotVolume'])
        if row['PrClsDate'].strip() or close <= 0 or volume <= 0:
            return None
        assert Decimal(row['LowPrice'].strip('_')) <= close <= Decimal(row['HighPrice'].strip('_'))
        result.append((order[2], close, volume))
    return result, source['receipt']['url']


def compare_with_yahoo(close, yahoo):
    if close == yahoo:
        return 'exact'
    if close.quantize(USD_CENT, rounding=ROUND_HALF_UP) == yahoo:
        return 'cent_rounded_match'
    return 'price_conflict'


def market_2020(symbol, yahoo, nasdaq):
    quotes = []
    for day, (yahoo_close, yahoo_volume) in yahoo.items():
        close, volume = nasdaq[day]
        match = compare_with_yahoo(close, yahoo_close)
        status = 'conditional_close_last' if match != 'price_conflict' else 'conditional_mark_conflict'
        quotes.append(dict(zip(FIELDS, [day, symbol, IDS[symbol], 'XNAS', close, volume,
                                       'nasdaq_historical', 'close_last', status, yahoo_close, yahoo_volume,
                                       close - yahoo_close, match, '', '', nasdaq_url(symbol, NASDAQ_OFFSET),
                                       '', '', '', '', ''], strict=True)))
    return quotes


def market_2014(symbol, yahoo, cta, dates_with_payout):
    quotes = []
    for day, (yahoo_close, yahoo_volume) in yahoo.items():
        values = [day, symbol, IDS[symbol], 'ARCX', yahoo_close, yahoo_volume, 'yahoo_chart',
                  'provider_close', 'provider_candidate', yahoo_close, yahoo_volume,
                  '', 'no_cta_venue_price', '', '', yahoo_url(symbol, 2014), '', '', '', '', '']
        official = cta_price(day, symbol, day in dates_with_payout, cta)
        if official:
            (con, venue), url = official
            line, close, volume = con
            venue_line, venue_close, venue_volume = venue
            match = compare_with_yahoo(close, yahoo_close)
            status = 'conditional_close_last' if close == venue_close and match != 'price_conflict' else 'conditional_mark_conflict'
            # Some 2014 messages carry volume as round-lot count. The raw fields and
            # independently sourced share-volume are retained without inferring a per-row unit.
            values = [day, symbol, IDS[symbol], 'ARCX', close, '', 'cta_tape_b',
                      'consolidated_last', status, yahoo_close, yahoo_volume, close - yahoo_close,
                      match, venue_close, '', url, line, venue_line, volume, venue_volume,
                      'XD' if day in dates_with_payout else '']
        quotes.append(dict(zip(FIELDS, values, strict=True)))
    return quotes


def build(out, frozen=None):
    out.mkdir(parents=True, exist_ok=True)
    with (ISSUER_INPUTS / 'defensive_funds.csv').open(encoding='utf-8', newline='') as source:
        known_hashes = {(row['ticker'], row['date']): row['source_row_sha256'] for row in csv.DictReader(source)
                       if int(row['date'][:4]) in (2013, 2014, 2019, 2020)}
    issuer = json.loads(SOURCE_MANIFEST.read_bytes())['funds']
    cta = cta_source(out, frozen)
    events_all, rows_all, issuer_extract, distributions = [], [], {}, {}
    frozen_issuer = json.loads((frozen / 'issuer_excerpt.json').read_bytes()) if frozen else None
    for symbol in SYMBOLS:
        published = ({date.fromisoformat(day): (history, payout)
                      for day, history, payout, _ in frozen_issuer[symbol]} if frozen
                     else read_issuer(symbol, issuer[symbol]))
        events, issuer_extract[symbol], max_nav_move = issuer_events(
            symbol, known_hashes, issuer[symbol], published)
        events_all.extend(events)
        news = {}
        for year in YEARS:
            yahoo, dividends = yahoo_source(symbol, year, out, frozen)
            relevant = {str(event['ex_date']): event['nominal_amount'] for event in events
                        if event['ex_date'].year == year}
            assert relevant.keys() == dividends.keys() and len(relevant) == 12
            assert all(dividends[day] == amount.quantize(Decimal('.001'), rounding=ROUND_HALF_UP)
                       for day, amount in relevant.items()), (symbol, year, relevant, dividends)
            news[year] = {'events': len(relevant), 'largest_raw_nav_move': max_nav_move[str(year)]}
            if year == 2020:
                rows_all.extend(market_2020(symbol, yahoo, nasdaq_source(symbol, out, frozen)))
            else:
                rows_all.extend(market_2014(symbol, yahoo, cta, relevant))
        distributions[symbol] = news
    (out / 'issuer_excerpt.json').write_bytes(compact(issuer_extract) + b'\n')
    for year in YEARS:
        series = sorted([row for row in rows_all if row['date'][:4] in (str(year), YEARS[year][:4])],
                        key=lambda row: (row['date'], row['symbol']))
        write_csv(out / f'quotes_{year}.csv', FIELDS, series)
    write_csv(out / 'distributions.csv', EVENT_FIELDS,
              sorted(events_all, key=lambda row: (row['ex_date'], row['symbol'])))
    evidence = {str(year): dict(Counter(row['quote_status'] for row in rows_all if row['date'][:4] == str(year)))
                for year in YEARS}
    months = {}
    for year in YEARS:
        sessions = expected_sessions(year)
        month_starts = {day for previous, day in zip(sessions, sessions[1:]) if previous[:7] != day[:7]}
        months[str(year)] = {symbol: [row['date'] for row in rows_all if row['date'] in month_starts
                                    and row['symbol'] == symbol and row['quote_status'] == 'conditional_close_last']
                             for symbol in SYMBOLS}
    summary = {'fund_ids': IDS, 'market_status_by_year_excluding_anchor': evidence,
               'conditional_month_first_sessions': months,
               'issuer_distribution_checks': distributions,
               'nasdaq_discrepancies': [{key: str(row[key]) for key in
                                        ('date', 'symbol', 'close_usd', 'yahoo_close_usd', 'comparison')}
                                       for row in rows_all if row['source'] == 'nasdaq_historical'
                                       and row['comparison'] != 'exact'],
               'cta_sessions_fetched': len(cta),
               'sha256': {name: sha256((out / name).read_bytes()).hexdigest() for name in sorted(RELEASED)},
               'source_workbook_sha256': {symbol: issuer[symbol]['workbook_sha256'] for symbol in SYMBOLS},
               'reference_nav_csv_sha256': sha256((ISSUER_INPUTS / 'defensive_funds.csv').read_bytes()).hexdigest(),
               'quote_calendar_sha256': sha256((ROOT / 'data/long_history/market/sessions.csv').read_bytes()).hexdigest(),
               'reserved_outcome_values_used': False}
    (out / 'manifest.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(evidence))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay', action='store_true', help='Verify the frozen self-contained extracts locally')
    args = parser.parse_args()
    if not args.replay:
        build(OUT)
        return
    manifest = json.loads((OUT / 'manifest.json').read_bytes())
    for name, expected in manifest['sha256'].items():
        assert sha256((OUT / name).read_bytes()).hexdigest() == expected, name
    with TemporaryDirectory() as folder:
        target = Path(folder)
        build(target, frozen=OUT)
        assert (target / 'manifest.json').read_bytes() == (OUT / 'manifest.json').read_bytes()
    print('Frozen Treasury ETF inputs reproduced exactly.')


if __name__ == '__main__':
    main()
