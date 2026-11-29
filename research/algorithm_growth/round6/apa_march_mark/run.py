"""Repeat the coverage check for the cent-denominated APA valuation of 2021-03-23."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal
from html import unescape
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.apa_identity import run as apa
from research.algorithm_growth.round6.hsic_nominal_scale import run as hsic
from research.algorithm_growth.round6.nvent_year.run import cents, decimal_field
from research.algorithm_growth.round6.valuation_only.run import DAILY_MARKS, GATES, LAYER, compare_marks


HERE = Path(__file__).resolve().parent
SOURCES, MARKS, RESULT = (HERE / name for name in ('sources.json', 'valuation_marks.csv', 'result.json'))
DAY = '2021-03-23'
KEY = (DAY, apa.NEW)


def verify_sec_sources(sources, sec_dir):
    texts = {}
    for name in ('ubs', 'issuer'):
        spec = sources[name]
        path = sec_dir / spec['filename']
        assert path.stat().st_size == spec['bytes'] and apa.digest(path) == spec['sha256'], path
        texts[name] = ' '.join(unescape(re.sub(r'<[^>]+>', ' ', path.read_text())).split())

    ubs, issuer = sources['ubs'], sources['issuer']
    description, history = texts['ubs'].split(ubs['section'], 1)
    assert f'ticker symbol "{ubs["reported_ticker"]}"' in description
    assert ubs['reported_issuer'] in description
    assert ' '.join(ubs['table_header']) in history and ' '.join(ubs['table_row']) in history
    assert f'through {ubs["period_note_through"]}' in history
    assert ubs['price_feed'] in history and 'without independent verification' in history
    assert 'may be adjusted by Bloomberg for corporate actions' in history
    assert f'March 24, 2021 was ${ubs["next_session_close_usd"]}' in history
    assert f'{issuer["new_public_issuer"]} ({issuer["exchange"]}: {issuer["ticker"]})' in texts['issuer']
    assert 'APA replaces Apache as the public company' in texts['issuer']
    start = datetime.strptime(issuer['first_session'], '%Y-%m-%d')
    first_session = f'{start:%B} {start.day}, {start.year}'
    assert f'trading on {first_session}, under the new CUSIP number {issuer["new_cusip"]}' in texts['issuer']


def admissible_mark(sources, raw_dir):
    prior = next(row for row in apa.rows(apa.ARCHIVE) if row['date'] == DAY)
    specs = json.loads(apa.SOURCES.read_text())
    api_spec = sources['nasdaq_api']
    api_path = HERE / api_spec['filename']
    assert api_path.stat().st_size == api_spec['bytes'] and apa.digest(api_path) == api_spec['sha256']
    api = json.loads(api_path.read_text())
    assert api['status']['rCode'] == 200 and api['data']['symbol'] == sources['issuer']['ticker']
    table = api['data']['tradesTable']
    assert table['headers']['close'] == 'Close/Last'
    exchange_row, = table['rows']
    quotes = {}
    for kind, receipt in sources['archives'].items():
        spec = specs[kind]
        if raw_dir is not None:
            path = raw_dir / spec['filename']
            assert path.stat().st_size == receipt['bytes'] and apa.digest(path) == spec['sha256'], path
            lines = path.read_text().splitlines()
            assert (lines[0], lines[receipt['row'] - 1]) == (receipt['header'], receipt['raw_row'])

        row, = csv.DictReader((receipt['header'], receipt['raw_row']))
        assert datetime.strptime(row['Date'], spec['date_format']).date().isoformat() == DAY
        close = decimal_field(row['Close'])
        volume = int(decimal_field(row['Volume']))
        assert 0 < close and decimal_field(row['Low']) <= close <= decimal_field(row['High']) and volume > 0
        prefix = 'nasdaq_' if kind == 'nasdaq' else ''
        assert (receipt['row'], cents(close), volume) == (
            int(prior[f'{kind}_line']), Decimal(prior[f'{prefix}close_usd']), int(prior[f'{kind}_volume']))
        if kind == 'nasdaq':
            assert exchange_row == {field.lower(): value for field, value in row.items()}
        quotes[kind] = close

    ubs, issuer = sources['ubs'], sources['issuer']
    session = date.fromisoformat(DAY)
    assert date.fromisoformat(issuer['first_session']) <= session < date.fromisoformat(ubs['document_date'])
    assert ubs['reported_ticker'] == issuer['ticker'] == 'APA' and f'CUSIP.{issuer["new_cusip"]}' == apa.NEW
    end = datetime.strptime(ubs['table_row'][1].rstrip('*'), '%m/%d/%Y')
    assert end.date().isoformat() == DAY
    assert ubs['period_note_through'] == f'{end:%B} {end.day}, {end.year}'
    price = decimal_field(ubs['table_row'][ubs['table_header'].index('Quarterly Close')])
    assert price == cents(quotes['nasdaq']) and price != cents(quotes['yahoo'])
    expected = dict(date=DAY, security_id=apa.NEW, ticker=issuer['ticker'],
                    nominal_close_usd=str(price), scope='valuation_only', execution_allowed='False')
    assert list(apa.rows(MARKS)) == [expected]
    return {'added_mark': {**expected, 'execution_allowed': False}, 'ubs_quarterly_close_usd': str(price),
            'nasdaq_raw_close_usd': str(quotes['nasdaq']), 'yahoo_raw_close_usd': str(quotes['yahoo'])}


def audit(raw_dir=None, sec_dir=None):
    sources = json.loads(SOURCES.read_text())
    if sec_dir is not None:
        verify_sec_sources(sources, sec_dir)
    price = admissible_mark(sources, raw_dir)

    hsic_hash = apa.digest(hsic.RESULT)
    assert hsic_hash == sources['baseline_hsic_result_sha256']
    hsic_result = json.loads(hsic.RESULT.read_text())
    protocol, inputs = apa.disputed.coverage_inputs(include_receipts=True)
    inputs['valuation_paths'] += (apa.MARKS, hsic.MARKS)
    inputs['identity_path'] += (apa.MOVES,)
    inputs.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    before = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    baseline_hold_gaps = [tuple(key) for key in hsic_result['remaining_possible_hold_mark_keys']]
    assert before['missing_hold_marks'] == baseline_hold_gaps
    assert before['origin_windows'] == hsic_result['development_year_windows'] == 46
    baseline_trade_gap_count = hsic_result['unchanged_off_roster_trade_state_gaps']
    assert len(before['missing_off_roster_trade_states']) == baseline_trade_gap_count == 668
    assert KEY in set(map(tuple, before['missing_hold_marks']))
    assert before['source_sha256'][hsic.MARKS.relative_to(apa.ROOT).as_posix()] == (
        hsic_result['source_sha256'][hsic.MARKS.relative_to(apa.ROOT).as_posix()])

    inputs['valuation_paths'] += (MARKS,)
    after = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    comparison = compare_marks(before, after, MARKS.relative_to(apa.ROOT).as_posix())
    assert all(comparison[section][metric]['before'] == baseline['after']
               for section in ('unique_missing_marks', 'window_gates')
               for metric, baseline in hsic_result[section].items())
    assert before['identity_transfers'] == after['identity_transfers']
    assert before['missing_off_roster_trade_states'] == after['missing_off_roster_trade_states']
    assert before['all_gap_keys'].keys() == after['all_gap_keys'].keys()
    removed = {}
    for layer, old_gaps in before['all_gap_keys'].items():
        new_gaps = after['all_gap_keys'][layer]
        assert old_gaps.keys() == new_gaps.keys()
        for category, keys in old_gaps.items():
            old, new = set(map(tuple, keys)), set(map(tuple, new_gaps[category]))
            expected = old - {KEY} if layer == LAYER and category in DAILY_MARKS else old
            assert new == expected, (layer, category)
            if new != old:
                removed[category] = sorted(old - new)

    for old_window, new_window in zip(before['windows'], after['windows'], strict=True):
        old, new = (window['layers'][LAYER] for window in (old_window, new_window))
        assert all(old[gate] == new[gate] for gate in GATES)
        assert all(old['first_failure_witnesses'].get(category) == new['first_failure_witnesses'].get(category)
                   for category in old['first_failure_witnesses'].keys() | new['first_failure_witnesses'].keys()
                   if category not in DAILY_MARKS)

    evidence_paths = (SOURCES, MARKS, HERE / sources['nasdaq_api']['filename'])
    return {'main_revision': sources['main_revision'], 'as_of': sources['as_of'],
            'baseline_hsic_result_sha256': hsic_hash,
            'artifact_sha256': {path.relative_to(apa.ROOT).as_posix(): apa.digest(path) for path in evidence_paths},
            'price_evidence': price, 'development_year_windows': before['origin_windows'],
            'removed_valuation_gap_keys': removed, 'added_execution_keys': 0,
            'remaining_possible_hold_mark_keys': after['missing_hold_marks'],
            'unchanged_off_roster_trade_state_gaps': len(after['missing_off_roster_trade_states']),
            **comparison}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    parser.add_argument('--sec-dir', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir, args.sec_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_bytes() == payload.encode(), RESULT
    else:
        print(payload, end='')


if __name__ == '__main__':
    main()
