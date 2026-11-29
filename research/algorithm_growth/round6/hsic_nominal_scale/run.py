"""Проверка номинальных оценок HSIC на замороженном расчете S09"""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from research.algorithm_growth.round6.apa_identity import run as apa
from research.algorithm_growth.round6.nvent_year.run import cents, decimal_field
from research.algorithm_growth.round6.valuation_only.run import DAILY_MARKS, GATES, LAYER, compare_marks


HERE = Path(__file__).resolve().parent
EXCERPTS, MARKS, SOURCES, RESULT = (HERE / name for name in (
    'archive_quotes.csv', 'valuation_marks.csv', 'sources.json', 'result.json',
))
SECURITY, TICKER = 'CUSIP.806407102', 'HSIC'
HOLD_GAP = 'possible_hold_missing_mark'
NASDAQ_HALF_TICK, HALF_CENT = Decimal('0.00005'), Decimal('0.005')
LOWER = Context(prec=40, rounding=ROUND_FLOOR)
UPPER = Context(prec=40, rounding=ROUND_CEILING)
EXCHANGE_TZ = ZoneInfo('America/New_York')
OHLC = ('open', 'high', 'low', 'close')
QUOTE_FIELDS = ('source', 'date', 'row', 'timestamp', *OHLC, 'volume')
MARK_FIELDS = ('date', 'security_id', 'ticker', 'nominal_close_usd', 'scope', 'execution_allowed')


def csv_text(fields, rows):
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def verified_bytes(path, receipt):
    raw = path.read_bytes()
    assert len(raw) == receipt['bytes'] and sha256(raw).hexdigest() == receipt['sha256'], path
    return raw


def chart_result(raw):
    chart = json.loads(raw, parse_float=Decimal)['chart']
    assert chart['error'] is None and len(chart['result']) == 1
    result = chart['result'][0]
    metadata = result['meta']
    assert (metadata['symbol'], metadata['currency'], metadata['exchangeTimezoneName']) == (
        TICKER, 'USD', EXCHANGE_TZ.key,
    )
    return result


def chart_date(timestamp):
    return datetime.fromtimestamp(timestamp, EXCHANGE_TZ).date().isoformat()


def yahoo_scale(sources, chart):
    receipt = sources['yahoo_event_archive']
    archive = chart_result(verified_bytes(apa.ROOT / receipt['path'], receipt))
    event = receipt['event']
    for result in (archive, chart):
        if result is not None:
            events = [item for item in result['events']['splits'].values() if chart_date(item['date']) >= '2018-01-01']
            assert events == [event]
    ex_date = chart_date(event['date'])
    identity, action = (sources[key] for key in ('sec_identity', 'nasdaq_corporate_action'))
    for record in (identity, action):
        assert (record['ticker'], 'CUSIP.' + record['cusip']) == (TICKER, SECURITY)
    assert action['ex_date'] == ex_date == '2019-02-08'
    assert action['child_shares_per_parent_share'] == '0.4' and action['child_ticker'] == 'CVET'
    ratio = f"{event['numerator']}:{event['denominator']}"
    assert event['splitRatio'] == ratio == '1275:1000'
    return ex_date, Decimal(event['numerator']) / Decimal(event['denominator'])


def csv_quotes(source, raw, days):
    nasdaq = source == 'nasdaq'
    rows = csv.DictReader(StringIO(raw.decode('utf-8'), newline=''))
    quotes, seen = [], set()
    for row in rows:
        day = (datetime.strptime(row['Date'], '%m/%d/%Y').date() if nasdaq
               else date.fromisoformat(row['Date'])).isoformat()
        assert day not in seen, (source, day)
        seen.add(day)
        if day in days:
            quotes.append({'source': source, 'date': day, 'row': rows.line_num, 'timestamp': '',
                           **{key: str(decimal_field(row[key.capitalize()])) for key in OHLC},
                           'volume': str(decimal_field(row['Volume']))})
    return quotes


def chart_quotes(chart, days):
    assert chart['meta']['dataGranularity'] == '1d'
    quote, = chart['indicators']['quote']
    dates = [chart_date(timestamp) for timestamp in chart['timestamp']]
    assert len(dates) == len(set(dates))
    values = zip(chart['timestamp'], dates, *(quote[key] for key in (*OHLC, 'volume')), strict=True)
    return [{'source': 'yahoo_chart', 'date': day, 'row': index, 'timestamp': timestamp,
             **dict(zip((*OHLC, 'volume'), map(str, ohlcv), strict=True))}
            for index, (timestamp, day, *ohlcv) in enumerate(values, start=1) if day in days]


def validate_quote_rows(excerpts, sources, days):
    indices = {name: set() for name in sources}
    quotes = {}
    for row in excerpts:
        source, day = row['source'], row['date']
        index = int(row['row'])
        assert source in sources and day in days
        assert (source, day) not in quotes and index not in indices[source]
        indices[source].add(index)
        if source == 'yahoo_chart':
            assert index >= 1 and chart_date(int(row['timestamp'])) == day
        else:
            assert index >= 2 and not row['timestamp']
        opening, high, low, close = (Decimal(row[key]) for key in OHLC)
        assert all(price.is_finite() and price > 0 for price in (opening, high, low, close))
        assert low <= min(opening, close) <= max(opening, close) <= high
        assert int(row['volume']) > 0
        quotes[source, day] = close
    assert set(quotes) == {(name, day) for name in sources for day in days}
    return quotes


def price_evidence(sources, days, raw_dir, raw_yahoo, write):
    records = sources['price_sources']
    chart = chart_result(verified_bytes(raw_yahoo, records['yahoo_chart'])) if raw_yahoo else None
    ex_date, yahoo_factor = yahoo_scale(sources, chart)
    raw_rows = {}
    if raw_dir:
        for name in ('nasdaq', 'yahoo_archive'):
            receipt = records[name]
            raw_rows[name] = csv_quotes(name, verified_bytes(raw_dir / receipt['filename'], receipt), days)
    if chart is not None:
        raw_rows['yahoo_chart'] = chart_quotes(chart, days)
    if write:
        output = sorted((row for rows in raw_rows.values() for row in rows), key=lambda row: (row['source'], row['date']))
        EXCERPTS.write_text(csv_text(QUOTE_FIELDS, output))
    excerpts = apa.rows(EXCERPTS)
    for name, rows in raw_rows.items():
        expected = sorted(rows, key=lambda row: row['date'])
        actual = [row for row in excerpts if row['source'] == name]
        assert actual == [{key: str(value) for key, value in row.items()} for row in expected], name
    return validate_quote_rows(excerpts, records, days), ex_date, yahoo_factor


def nominal_anchors(sources):
    prior = [row for row in apa.rows(apa.disputed.MARKS)
             if row['security_id'] == SECURITY and row['date'].startswith('2018-')]
    assert len(prior) == len({row['date'] for row in prior}) == 15
    anchors = {}
    for row in prior:
        assert (row['ticker'], row['scope'], row['execution_allowed']) == (TICKER, 'valuation_only', 'False')
        price = cents(Decimal(row['source_value_usd']) / Decimal(row['source_quantity']))
        assert price == Decimal(row['nominal_close_usd'])
        anchors[row['date']] = price
    sec = sources['sec_nominal_anchor']
    assert sec['date'] not in anchors
    price = cents(Decimal(sec['value_usd']) / Decimal(sec['shares']))
    assert price == Decimal('79.41')
    anchors[sec['date']] = price
    return anchors


def infer_scale(anchors, quotes):
    intervals = {}
    for day, price in anchors.items():
        observed = quotes['nasdaq', day]
        assert observed == observed.quantize(Decimal('0.0001'))
        intervals[day] = (LOWER.divide(price - HALF_CENT, observed + NASDAQ_HALF_TICK),
                          UPPER.divide(price + HALF_CENT, observed - NASDAQ_HALF_TICK))
    lower_day = max(intervals, key=lambda day: intervals[day][0])
    upper_day = min(intervals, key=lambda day: intervals[day][1])
    lower, upper = intervals[lower_day][0], intervals[upper_day][1]
    assert 0 < lower <= upper, intervals
    return lower, upper, lower_day, upper_day


def yahoo_cents(quotes, day, factor):
    return tuple(cents(quotes[source, day] * factor) for source in ('yahoo_archive', 'yahoo_chart'))


def classify(candidates, anchors, quotes, ex_date, yahoo_factor):
    lower, upper, lower_day, upper_day = infer_scale(anchors, quotes)
    assert all(yahoo_cents(quotes, day, yahoo_factor) == (price, price) for day, price in anchors.items())
    assert {day for day in candidates if day >= ex_date} == {'2019-07-12'}
    accepted, unresolved = {}, []
    for day in sorted(candidates):
        observed = quotes['nasdaq', day]
        if day < ex_date:
            assert min(anchors) <= day <= max(anchors)
            assert observed == observed.quantize(Decimal('0.0001'))
            first = cents(LOWER.multiply(observed - NASDAQ_HALF_TICK, lower))
            last = cents(UPPER.multiply(observed + NASDAQ_HALF_TICK, upper))
            factor = yahoo_factor
        else:
            first = last = cents(observed)
            factor = Decimal(1)
        archive, chart = yahoo_cents(quotes, day, factor)
        if first == last == archive == chart:
            accepted[day] = archive
        else:
            unresolved.append({'date': day, 'nasdaq_raw_close': str(observed),
                               'nasdaq_nominal_cents': [str(first), str(last)],
                               'yahoo_archive_nominal_cents': str(archive), 'yahoo_chart_nominal_cents': str(chart),
                               'reason': 'nasdaq_cent_ambiguous' if first != last else 'archive_close_conflict'})
    assert len(accepted) == 53 and len(unresolved) == 11
    assert unresolved[-1]['date'] == '2019-07-12' and unresolved[-1]['nasdaq_raw_close'] == '70.585'
    return accepted, {
        'yahoo_event_date': ex_date,
        'yahoo_pre_event_price_factor': str(yahoo_factor),
        'nasdaq_factor_bounds': [str(lower), str(upper)],
        'nasdaq_factor_bound_anchor_dates': [lower_day, upper_day],
        'nominal_anchors': {day: str(anchors[day]) for day in sorted(anchors)},
        'unresolved_candidates': unresolved,
    }


def coverage_diff(before, after, accepted):
    mark_name = MARKS.relative_to(apa.ROOT).as_posix()
    comparable = compare_marks(before, after, mark_name)
    assert before['identity_transfers'] == after['identity_transfers']
    assert before['missing_off_roster_trade_states'] == after['missing_off_roster_trade_states']
    assert before['all_gap_keys']['s04'] == after['all_gap_keys']['s04']
    old, new = (item['all_gap_keys'][LAYER] for item in (before, after))
    assert old.keys() == new.keys()
    keys = {(day, SECURITY) for day in accepted}
    for kind in old:
        old_keys, new_keys = (set(map(tuple, gaps[kind])) for gaps in (old, new))
        assert new_keys == (old_keys - keys if kind in DAILY_MARKS else old_keys), kind
    for old_window, new_window in zip(before['windows'], after['windows'], strict=True):
        old_layer, new_layer = (window['layers'][LAYER] for window in (old_window, new_window))
        assert all(old_layer[name] == new_layer[name] for name in GATES)
        for name in old_layer['first_failure_witnesses'].keys() | new_layer['first_failure_witnesses'].keys():
            if name not in DAILY_MARKS:
                assert old_layer['first_failure_witnesses'].get(name) == new_layer['first_failure_witnesses'].get(name)
    return comparable


def audit(raw_dir=None, raw_yahoo=None, write=False):
    sources = json.loads(SOURCES.read_text())
    protocol, inputs = apa.disputed.coverage_inputs(include_receipts=True)
    inputs['valuation_paths'] += (apa.MARKS,)
    inputs['identity_path'] += (apa.MOVES,)
    inputs.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    before = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    assert json.loads(json.dumps(before['counts_by_layers'][LAYER])) == json.loads(apa.RESULT.read_text())['after_summary']
    baseline_gaps = json.dumps(before['all_gap_keys'][LAYER], sort_keys=True, separators=(',', ':'))
    baseline_gaps_hash = sha256(baseline_gaps.encode()).hexdigest()
    assert baseline_gaps_hash == sources['baseline_continuity_and_cash_gap_keys_sha256']
    old_keys = set(map(tuple, before['missing_hold_marks']))
    candidates = {day for day, issue in old_keys if issue == SECURITY}
    assert len(old_keys) == 72 and len(candidates) == 64
    anchors = nominal_anchors(sources)
    quotes, ex_date, yahoo_factor = price_evidence(sources, candidates | anchors.keys(), raw_dir, raw_yahoo, write)
    accepted, evidence = classify(candidates, anchors, quotes, ex_date, yahoo_factor)
    direct = sources['sec_nominal_anchor']
    assert accepted[direct['date']] == anchors[direct['date']]
    marks = csv_text(MARK_FIELDS, ({'date': day, 'security_id': SECURITY, 'ticker': TICKER,
                                  'nominal_close_usd': price, 'scope': 'valuation_only', 'execution_allowed': False}
                                 for day, price in accepted.items()))
    if write:
        MARKS.write_text(marks)
    assert MARKS.read_text() == marks
    inputs['valuation_paths'] += (MARKS,)
    after = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    coverage = coverage_diff(before, after, accepted)
    return {
        'baseline_sha256': apa.digest(apa.RESULT),
        'baseline_gap_keys_sha256': baseline_gaps_hash,
        'source_sha256': {path.relative_to(apa.ROOT).as_posix(): apa.digest(path)
                          for path in (SOURCES, EXCERPTS, MARKS, apa.disputed.MARKS)},
        'development_year_windows': before['origin_windows'],
        'candidate_hsic_marks': len(candidates),
        'added_valuation_marks': len(accepted),
        'new_direct_anchor': {
            'date': direct['date'],
            'nominal_close_usd': str(accepted[direct['date']]),
            'shares': direct['shares'],
            'value_usd': direct['value_usd'],
        },
        'added_marks_conditional_on_archive_scale': len(accepted) - 1,
        'added_execution_keys': 0,
        'remaining_possible_hold_mark_keys': after['missing_hold_marks'],
        'unchanged_off_roster_trade_state_gaps': len(after['missing_off_roster_trade_states']),
        'scale_evidence': evidence,
        **coverage,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    parser.add_argument('--raw-yahoo', type=Path)
    args = parser.parse_args()
    if args.write and not (args.raw_dir and args.raw_yahoo):
        parser.error('--write требует --raw-dir и --raw-yahoo')
    payload = json.dumps(audit(args.raw_dir, args.raw_yahoo, args.write), indent=2, ensure_ascii=False) + '\n'
    if args.write:
        RESULT.write_text(payload)
    elif args.check:
        assert RESULT.read_text() == payload
    else:
        print(payload, end='')


if __name__ == '__main__':
    main()
