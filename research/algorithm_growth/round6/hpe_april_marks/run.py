"""Номинальные оценки HPE для состава сигнала S09 в апреле 2017 года."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.apa_march_mark import run as apa_march
from research.algorithm_growth.round6.hsic_nominal_scale.run import (
    HALF_CENT, LOWER, MARK_FIELDS, UPPER, csv_text, verified_bytes,
)
from research.algorithm_growth.round6.ishares_residual_marks import run as prior
from research.algorithm_growth.round6.nvent_year.run import cents, decimal_field
from research.algorithm_growth.round6.valuation_only.run import DAILY_MARKS, LAYER, compare_marks


HERE = Path(__file__).resolve().parent
SOURCES, EXCERPTS, MARKS, RESULT = (HERE / name for name in (
    'sources.json', 'archive_quotes.csv', 'valuation_marks.csv', 'result.json',
))
TICKER, SECURITY = 'HPE', 'CUSIP.42824C109'
FIRST, LAST = '2017-04-03', '2017-04-28'
QUOTE_FIELDS = ('date', 'nasdaq_open', 'nasdaq_close', 'nasdaq_volume',
                'plotly_open', 'plotly_close', 'plotly_volume')
apa, hsic = prior.apa, prior.hsic


def archive_rows(plotly_path, nasdaq_path, sources):
    plotly = csv.DictReader(StringIO(verified_bytes(plotly_path, sources['plotly']).decode()))
    nasa = json.loads(verified_bytes(nasdaq_path, sources['nasdaq']))
    table = nasa['data']['tradesTable']
    assert nasa['status']['rCode'] == 200 and nasa['data']['symbol'] == TICKER
    assert table['headers']['close'] == 'Close/Last'
    assert len(table['rows']) == nasa['data']['totalRecords'] == sources['nasdaq']['rows']
    plotly_rows = [row for row in plotly if row['Name'] == TICKER and FIRST <= row['date'] <= LAST]
    nasdaq_rows = []
    for row in table['rows']:
        day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
        if FIRST <= day <= LAST:
            nasdaq_rows.append({**row, 'date': day})
    nasdaq_rows.sort(key=lambda row: row['date'])
    plotly_rows.sort(key=lambda row: row['date'])
    rows = []
    for old, current in zip(plotly_rows, nasdaq_rows, strict=True):
        assert old['date'] == current['date']
        rows.append({'date': old['date'], 'plotly_open': old['open'], 'plotly_close': old['close'],
                     'plotly_volume': old['volume'], 'nasdaq_open': current['open'],
                     'nasdaq_close': current['close'], 'nasdaq_volume': current['volume']})
    return rows


def check_documents(sources, pdf_dir):
    from pypdf import PdfReader

    for name in ('schwab', 'principal', 'everett', 'occ', 'seattle'):
        receipt = sources[name]
        document = PdfReader(BytesIO(verified_bytes(pdf_dir / receipt['filename'], receipt)))
        for page, snippets in receipt['excerpts'].items():
            page_text = ' '.join(document.pages[int(page) - 1].extract_text().split())
            assert all(snippet in page_text for snippet in snippets), (name, page)


def published_prices(sources):
    schwab_page = sources['schwab']['excerpts']
    schwab = re.fullmatch(
        r'HEWLETT PACKARD ENTERPRISE CO \(HPE\) [\d.]+% \$[\d.]+ (\$[\d.]+)',
        schwab_page['9'][-1],
    )
    assert schwab and schwab_page['9'][0].endswith('April 3, 2017')
    assert 'market closing prices' in schwab_page['18'][0]
    end_price = decimal_field(schwab[1])

    principal = sources['principal']['excerpts']
    assert 'last reported sale price' in principal['114'][0]
    assert principal['275'][:-1] == [
        'LargeCap S&P 500 Index Fund', 'April 30, 2017', "COMMON STOCKS - 98.67% Shares Held Value (000's)",
    ]
    fund_line = re.fullmatch(r'Hewlett Packard Enterprise Co ([\d,]+) ([\d,]+)', principal['275'][-1])
    assert fund_line and date.fromisoformat('2017-04-30').weekday() == 6
    shares, dollars_thousands = map(decimal_field, fund_line.groups())
    assert shares > 0 and dollars_thousands > 0
    total = dollars_thousands * 1000
    return {
        FIRST: (end_price - HALF_CENT, end_price + HALF_CENT),
        LAST: (LOWER.divide(total - 500, shares), UPPER.divide(total + 500, shares)),
    }


def displayed_interval(raw_price):
    value = decimal_field(raw_price)
    # Строки Close/Last сохраняют исходное число знаков после точки
    half_tick = Decimal('0.5').scaleb(value.as_tuple().exponent)
    assert value > half_tick
    return value - half_tick, value + half_tick


def price_marks(rows, sources, keys):
    assert [(row['date'], SECURITY) for row in rows] == sorted(keys)
    assert {key[1] for key in keys} == {SECURITY} and len(keys) == 19
    assert rows[0]['date'] == FIRST and rows[-1]['date'] == LAST
    assert sources['occ']['excerpts']['1'][-1] == 'CUSIPS: HPE: 42824C109'
    assert sources['occ']['excerpts']['1'][1] == 'EFFECTIVE DATE: April 3, 2017'
    assert sources['sec']['security'] == {'cusip': '42824C109', 'class': 'Common', 'date': '2017-09-30'}

    observed = {row['date']: displayed_interval(row['nasdaq_close']) for row in rows}
    anchors = published_prices(sources)
    anchor_intervals = {}
    for day, (published_lower, published_upper) in anchors.items():
        nasdaq_lower, nasdaq_upper = observed[day]
        anchor_intervals[day] = (LOWER.divide(published_lower, nasdaq_upper),
                                 UPPER.divide(published_upper, nasdaq_lower))
    lower = max(bounds[0] for bounds in anchor_intervals.values())
    upper = min(bounds[1] for bounds in anchor_intervals.values())
    assert 0 < lower <= upper

    marks, evidence = [], []
    for row in rows:
        day = row['date']
        nasdaq_lower, nasdaq_upper = observed[day]
        nominal_lower = LOWER.multiply(nasdaq_lower, lower)
        nominal_upper = UPPER.multiply(nasdaq_upper, upper)
        reconstructed = cents(nominal_lower)
        archived = decimal_field(row['plotly_close'])
        assert reconstructed == cents(nominal_upper) == archived, day
        assert decimal_field(row['nasdaq_volume']) > 0 and decimal_field(row['plotly_volume']) > 0
        marks.append({'date': day, 'security_id': SECURITY, 'ticker': TICKER,
                      'nominal_close_usd': str(reconstructed), 'scope': 'valuation_only',
                      'execution_allowed': False})
        evidence.append({'date': day, 'nominal_interval_usd': strings((nominal_lower, nominal_upper)),
                         'nominal_close_usd': str(reconstructed),
                         'archive_volume_equal': decimal_field(row['nasdaq_volume'])
                         == decimal_field(row['plotly_volume'])})

    issuer = cents((decimal_field(rows[0]['plotly_open']) + Decimal(marks[0]['nominal_close_usd'])) / 2)
    assert f'${issuer}' == sources['everett']['hpe_average_usd']
    return marks, {
        'anchors': {day: {'nominal_interval_usd': strings(anchors[day]),
                          'nasdaq_interval_usd': strings(observed[day]),
                          'scale_interval': strings(anchor_intervals[day])} for day in anchors},
        'scale_intersection': strings((lower, upper)),
        'price_evidence': evidence,
    }


def strings(bounds):
    return list(map(str, bounds))


def coverage_diff(baseline, keys):
    protocol, inputs = apa.disputed.coverage_inputs(include_receipts=True)
    inputs['valuation_paths'] += (apa.MARKS, hsic.MARKS, apa_march.MARKS, prior.MARKS)
    inputs['identity_path'] += (apa.MOVES,)
    inputs.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    before = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    after = apa.COVERAGE.run(apa.ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)})
    for run in (before, after):
        counts = run['counts_by_layers'][LAYER]['unique_missing_keys']
        for category in DAILY_MARKS:
            counts.setdefault(category, 0)
    comparison = compare_marks(before, after, MARKS.relative_to(apa.ROOT).as_posix())
    for section in ('unique_missing_marks', 'window_gates'):
        assert all(item['before'] == baseline[section][metric]['after']
                   for metric, item in comparison[section].items())
    assert before['origin_windows'] == baseline['development_year_windows'] == 46
    assert before['identity_transfers'] == after['identity_transfers']
    assert before['missing_off_roster_trade_states'] == after['missing_off_roster_trade_states']
    assert len(after['missing_off_roster_trade_states']) == baseline['unchanged_off_roster_trade_state_gaps'] == 668
    assert before['missing_hold_marks'] == after['missing_hold_marks'] == baseline['remaining_possible_hold_mark_keys']
    assert before['all_gap_keys']['s04'] == after['all_gap_keys']['s04']
    old_gaps, new_gaps = (snapshot['all_gap_keys'][LAYER] for snapshot in (before, after))
    assert set(old_gaps['new_roster_missing_daily_mark']) == keys
    removed = {}
    for category in sorted(old_gaps.keys() | new_gaps.keys()):
        old, new = (set(record.get(category, ())) for record in (old_gaps, new_gaps))
        assert new == (old - keys if category in DAILY_MARKS else old), category
        if new != old:
            removed[category] = sorted(old - new)

    windows = []
    valuation_fields = {'counts', 'first_failure_witnesses', 'optimistic_own_roster_support_complete',
                        'conservative_inventory_support_complete'}
    for old, new in zip(before['windows'], after['windows'], strict=True):
        old_layer, new_layer = (window['layers'][LAYER] for window in (old, new))
        assert ({key: value for key, value in old_layer.items() if key not in valuation_fields}
                == {key: value for key, value in new_layer.items() if key not in valuation_fields})
        old_examples, new_examples = (layer['first_failure_witnesses'] for layer in (old_layer, new_layer))
        assert ({key: value for key, value in old_examples.items() if key not in DAILY_MARKS}
                == {key: value for key, value in new_examples.items() if key not in DAILY_MARKS})
        windows.append({'origin': old['origin'], 'terminal': old['terminal'],
                        'new_roster_missing_daily_mark': {'before': old_layer['counts'][DAILY_MARKS[0]],
                                                          'after': new_layer['counts'][DAILY_MARKS[0]]}})
    return {
        'development_year_windows': len(windows),
        'removed_valuation_gap_keys': removed,
        'remaining_possible_hold_mark_keys': after['missing_hold_marks'],
        'remaining_new_roster_mark_keys': new_gaps.get('new_roster_missing_daily_mark', []),
        'added_execution_keys': 0,
        'unchanged_off_roster_trade_state_gaps': len(after['missing_off_roster_trade_states']),
        **comparison,
        'windows': windows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--plotly-csv', type=Path)
    parser.add_argument('--nasdaq-json', type=Path)
    parser.add_argument('--pdf-dir', type=Path)
    args = parser.parse_args()
    if bool(args.plotly_csv) != bool(args.nasdaq_json):
        parser.error('--plotly-csv и --nasdaq-json передаются вместе')

    sources = json.loads(SOURCES.read_bytes())
    assert apa.digest(prior.RESULT) == sources['ishares_result_sha256']
    baseline = json.loads(prior.RESULT.read_bytes())
    keys = set(map(tuple, baseline['remaining_new_roster_mark_keys']))
    assert len(keys) == len(baseline['remaining_new_roster_mark_keys'])
    with EXCERPTS.open(newline='') as excerpt:
        rows = list(csv.DictReader(excerpt))
    if args.plotly_csv:
        assert archive_rows(args.plotly_csv, args.nasdaq_json, sources) == rows
    if args.pdf_dir:
        check_documents(sources, args.pdf_dir)

    marks, price_evidence = price_marks(rows, sources, keys)
    table = csv_text(MARK_FIELDS, marks)
    if args.check:
        assert MARKS.read_text() == table
    else:
        MARKS.write_text(table)
    inputs = (SOURCES, EXCERPTS, MARKS, prior.RESULT, prior.MARKS, apa_march.MARKS, hsic.MARKS, apa.MARKS)
    report = {
        'main_revision': sources['main_revision'],
        'baseline_ishares_calculation_revision': baseline['main_revision'],
        'as_of': sources['as_of'],
        'artifact_sha256': {path.relative_to(apa.ROOT).as_posix(): apa.digest(path) for path in inputs},
        'candidate_valuation_keys': len(keys),
        'added_valuation_marks': len(marks),
        **price_evidence,
        **coverage_diff(baseline, keys),
    }
    payload = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
        print(f'Проверено {len(marks)} цен на {report["development_year_windows"]} окнах')
    else:
        RESULT.write_text(payload)


if __name__ == '__main__':
    main()
