"""Check the remaining Versum marks and repeat the 3 bp APD/VSM control."""

from argparse import ArgumentParser
from collections import defaultdict
from csv import DictReader, DictWriter, writer
from datetime import date, datetime
from decimal import Decimal, localcontext
from gzip import compress, decompress
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from tools.data_foundation import s04_r5_quotes as cta, s04_r5_replay as replay
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = replay.OUT.parent / 's04_open_vsm'
RECEIPTS = OUT / 'cta_receipts.jsonl.gz'
DIVIDENDS = OUT / 'dividends.csv'
FALLBACK = OUT / 'corroborated_closes.csv'
GAPS = OUT / 'quote_check.csv'
DAILY = OUT / 'paired_daily.csv'
APD_RAW = OUT / 'apd_yahoo_development.json.gz'
APD_ANCHORS = OUT / 'apd_anchors.jsonl.gz'
APD_WIKI = OUT / 'apd_wiki_overlap.csv'
APD_DAILY = OUT / 'apd_extended_daily.csv'
RESULT = OUT / 'result.json'
SYMBOL = 'VSM'
CHILD = 'CUSIP.92532W103'
PARENT = 'CUSIP.009158106'
APD_URL = 'https://query1.finance.yahoo.com/v8/finance/chart/APD?period1=1513900800&period2=1640995200&interval=1d&events=div%2Csplits'


def csv_rows(path):
    with path.open(newline='', encoding='utf-8') as stream:
        return list(DictReader(stream))


def snapshot(gap_dates):
    lines = []
    for day in sorted(gap_dates):
        path = cta.CACHE / f'{day}.json'
        if path.exists():
            lines.append(path.read_text(encoding='utf-8').rstrip('\n') + '\n')
    RECEIPTS.write_bytes(compress(''.join(lines).encode(), mtime=0))


def apd_references():
    payload, = json.loads(decompress(APD_RAW.read_bytes()))['chart']['result']
    assert payload['meta']['symbol'] == 'APD' and payload['meta']['currency'] == 'USD'
    assert not payload['events'].get('splits')
    bars, = payload['indicators']['quote']
    zone = ZoneInfo('America/New_York')
    pairs = zip(payload['timestamp'], bars['close'], bars['volume'], strict=True)
    prices = {}
    for stamp, price, volume in pairs:
        day = datetime.fromtimestamp(stamp, zone).date()
        assert day not in prices and price > 0 and volume > 0
        prices[day] = {'price': Decimal(str(price)).quantize(Decimal('0.01')), 'source': APD_URL}
    assert set(prices) == {day for day in cta.calendar() if date(2017, 12, 22) <= day}
    wiki = csv_rows(APD_WIKI)
    assert len(wiki) == 64
    for row in wiki:
        assert Decimal(row['split_ratio']) == 1
        assert prices[date.fromisoformat(row['date'])]['price'] == Decimal(row['close'])
    cta_rows = [json.loads(line) for line in decompress(APD_ANCHORS.read_bytes()).splitlines()]
    for record in cta_rows:
        day = date.fromisoformat(record['date'])
        quote = cta.decode(record, cta.read_rows(record), 'APD')
        assert quote['status'] == 'confirmed_fresh' and prices[day]['price'] == Decimal(quote['close_usd'])
        prices[day]['source'] = quote['source']
    return {(day, PARENT): price for day, price in prices.items() if day >= date(2018, 1, 2)}, len(cta_rows)


def store_daily(path, records, fields, check):
    if check:
        assert [tuple(row.values()) for row in csv_rows(path)] == [tuple(map(str, row)) for row in records]
    else:
        with path.open('w', encoding='utf-8', newline='') as stream:
            table = writer(stream, lineterminator='\n')
            table.writerow(fields)
            table.writerows(records)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot-cache', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    assert not (args.snapshot_cache and args.check)
    OUT.mkdir(exist_ok=True)

    old_marks = csv_rows(replay.MARKS)
    gap_dates = {row['date'] for row in old_marks if row['symbol'] == SYMBOL and not row['close_usd']}
    assert len(gap_dates) == 199
    if args.snapshot_cache:
        snapshot(gap_dates)
    records = [json.loads(line) for line in decompress(RECEIPTS.read_bytes()).splitlines()]
    assert len(records) == len({record['date'] for record in records})
    quotes = {}
    for record in records:
        assert record['date'] in gap_dates and SYMBOL in record['symbols']
        quotes[record['date']] = cta.decode(record, cta.read_rows(record), SYMBOL)
    for row in csv_rows(FALLBACK):
        day = row['date']
        assert day in gap_dates and Decimal(row['close_usd']) > 0 and int(row['volume_trf']) > 0
        assert row['press_method'] in {'direct_last', 'previous_friday_from_weekly_change'}
        assert all(row[key] for key in ('source_ishares', 'source_press', 'source_finra', 'page_press'))
        if day not in quotes:
            quotes[day] = {'date': day, 'symbol': SYMBOL, 'close_usd': row['close_usd'],
                           'status': 'corroborated_close_trf_active', 'source': row['source_press']}
        elif quotes[day]['status'] == 'confirmed_fresh':
            assert Decimal(quotes[day]['close_usd']) == Decimal(row['close_usd']), day
    checks = [quotes.get(day, {'date': day, 'symbol': SYMBOL, 'status': 'source_not_obtained'})
              for day in sorted(gap_dates)]
    patch = {day: row for day, row in quotes.items()
             if row['status'] in {'confirmed_fresh', 'corroborated_close_trf_active'}}
    references = {(date.fromisoformat(row['date']), row['security_id']):
                  {'price': Decimal(row['close_usd']), 'source': row['source']}
                  for row in old_marks if row['close_usd']}
    for day, row in patch.items():
        key = (date.fromisoformat(day), CHILD)
        assert key not in references
        references[key] = {'price': Decimal(row['close_usd']), 'source': row['source']}

    plan = load_json(replay.prior.PROTOCOL)
    events = {date.fromisoformat(event['ex_date']): event for event in load_json(replay.PROTOCOL)['events']}
    inputs, _ = replay.inputs_and_baseline()
    baseline, = [pair['locked_strict'] for pair in load_json(replay.RESULT)['controls']
                 if pair['baseline']['start'] == '2015-12-31' and str(pair['baseline']['cost_bps']) == '3']
    child_rules = defaultdict(dict)
    for row in csv_rows(replay.CHILD_ACTIONS) + csv_rows(DIVIDENDS):
        child_rules[date.fromisoformat(row['date'])][row['security_id']] = row
    parameters = {'start': date.fromisoformat(baseline['start']), 'policy': baseline['policy'],
                  'bps': baseline['cost_bps'], 'mode': baseline['mode']}
    with localcontext() as context:
        context.prec = 40
        result, _, _, daily = replay.run(plan, inputs, events, references, child_rules, **parameters)
        apd_patch, cta_anchors = apd_references()
        assert not references.keys() & apd_patch.keys()
        extended, _, _, extended_daily = replay.run(plan, inputs, events, references | apd_patch, child_rules,
                                                     **parameters)
    assert extended_daily[:len(daily)] == daily
    control_keys = ('start', 'policy', 'cost_bps', 'mode')
    daily_fields = ('date', 'nav_usd', 'positions', 'claims')
    baseline_daily = [tuple(row[key] for key in daily_fields) for row in csv_rows(replay.DAILY)
                      if all(row[key] == str(baseline[key]) for key in control_keys)]
    assert len(baseline_daily) == baseline['daily_marks']
    assert [tuple(map(str, row)) for row in daily[:len(baseline_daily)]] == baseline_daily

    fields = tuple(next(iter(quotes.values())))
    if args.check:
        assert csv_rows(GAPS) == [{key: str(row.get(key, '')) for key in fields} for row in checks]
    else:
        with GAPS.open('w', encoding='utf-8', newline='') as stream:
            table = DictWriter(stream, fieldnames=fields, lineterminator='\n')
            table.writeheader()
            table.writerows(checks)
    store_daily(DAILY, daily, daily_fields, args.check)
    store_daily(APD_DAILY, extended_daily, daily_fields, args.check)
    report = {'requested_gaps': len(gap_dates), 'obtained_files': len(records), 'verified_closes': len(patch),
              'unresolved_dates': sorted(gap_dates - patch.keys()), 'baseline': baseline, 'updated': result,
              'updated_with_apd_candidate': extended, 'apd_added_bars': len(apd_patch),
              'apd_cta_anchors': cta_anchors,
              'unchanged_daily_prefix': len(baseline_daily), 'strict_auction_execution_certified': False,
              'broker_delivery_certified': False, 'inputs': [file_info(path) for path in
              (RECEIPTS, DIVIDENDS, replay.MARKS, replay.CHILD_ACTIONS, replay.RESULT, replay.DAILY,
               FALLBACK, APD_RAW, APD_ANCHORS, APD_WIKI, replay.PROTOCOL, replay.prior.PROTOCOL, *inputs[-1], Path(__file__),
               Path(cta.__file__), Path(replay.__file__))],
              'outputs': [file_info(path) for path in (GAPS, DAILY, APD_DAILY)]}
    if args.check:
        assert report == load_json(RESULT)
    else:
        save_json(RESULT, report)
    stop = result['unknown']
    print(len(patch), result['daily_marks'], result['last_completed_session'],
          (stop['day'], stop['key'], stop['reason']) if stop else None, flush=True)
    stop = extended['unknown']
    print('APD', len(apd_patch), extended['daily_marks'], extended['last_completed_session'],
          (stop['day'], stop['key'], stop['reason']) if stop else None, flush=True)


if __name__ == '__main__':
    main()
