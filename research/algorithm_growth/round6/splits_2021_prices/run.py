"""Check 2021 post-split nominal marks and conditional S09 coverage."""
from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.intuitive_splits.run import arithmetic_witnesses
from research.algorithm_growth.round6.issuer_cash_and_splits import run as previous
from research.algorithm_growth.round6.nvent_year import run as nvent
from research.algorithm_growth.round6.valuation_only.run import compare_marks

HERE = Path(__file__).resolve().parent
ROOT = previous.ROOT
COVERAGE = previous.COVERAGE
MARKS, SPLITS, CTA, RESULT = (HERE / name for name in ('valuation_marks.csv', 'split_terms.csv', 'cta_extract.json', 'result.json'))
END = date(2021, 12, 31)
# Fixed snapshots precede NVDA's and ANET's later 2024 splits
COMMITS = {'nasdaq': '0352380b59129a878249aedbb1723696c893f920',
           'yahoo': 'a342efb774eb9ba994d553f735372ec04e944063'}
HASHES = {
    'CSX': ('f779b7c5c3aaaa7bd522734e44aa37709f70acc44d8ed5bb8fcf94665a63c32d', 'eef67260b4a24f0728285e53caef05e29e2a738c297672ebc0d7fd4306fb5fe8'),
    'NVDA': ('56af0bc237707a18e98d3ef249aa0d3a2b798087363828b37818b3968441ec76', 'c39ec8e83d4292100544cb2b6d1dbb8756d0bf9ba1bdbae3b8810edeb7f6dff2'),
    'MCHP': ('ddcd28a1e291a0a238eef4135dab55056337e10fd62cb1e6ed5ea274f511c43d', 'd3b100757815ebce3d2ffc9b249189104a12c662fa54bc558032195fd7fa1779'),
    'ANET': ('3c9a6ed32c0dfeeb272aaff28e798b9e6c264e33b6d8e467980c07dbc36231a8', 'd8e53a8adaf5f6bb39f92673fd880087b01c9d1e652ca9ec64becbfa82689e50'),
}
SPECS = {
    'CSX': ('CUSIP.126408103', '2021-06-29', '3', 130, '31.56', '37.60', '48809'),
    'NVDA': ('CUSIP.67066G104', '2021-07-20', '4', 116, '186.12', '294.11', '48828'),
    'MCHP': ('CUSIP.595017104', '2021-10-13', '2', 56, '70.25', '87.06', '49303'),
    'ANET': ('CUSIP.040413106', '2021-11-18', '4', 30, '132.55', '143.75', '49520'),
}
ANCHORS = [
    {'symbol': 'CSX', 'date': '2021-06-30', 'shares': 47400, 'value_usd': 1520592, 'url': 'https://www.sec.gov/Archives/edgar/data/912900/000139834421018502/fp0068091_ncsrs.htm'},
    {'symbol': 'NVDA', 'date': '2021-07-20', 'close_usd': '186.12', 'url': 'https://www.sec.gov/Archives/edgar/data/1114446/000111444621006367/tc6739021i_0fwp.htm'},
    {'symbol': 'NVDA', 'date': '2021-12-31', 'close_usd': '294.11', 'url': 'https://www.sec.gov/Archives/edgar/data/895421/000095010322006793/dp171435_424b2-ps4833.htm'},
    {'symbol': 'MCHP', 'date': '2021-12-31', 'shares': 20580, 'value_usd': 1791695, 'url': 'https://www.sec.gov/Archives/edgar/data/1081400/000114554922013346/fund422k.htm'},
    {'symbol': 'MCHP', 'date': '2021-12-31', 'close_usd': '87.06', 'url': 'https://ir.microchip.com/sec-filings/all-sec-filings/content/0000827054-22-000025/0000827054-22-000025.pdf'},
]
CTA_HASHES = {'2021-11-18': '38ec27941a030e1d88b42753299afbb56495f5fd34c70f3fc5fb2ef43558bc50',
              '2021-12-31': 'c896949217d4ae3179c79f5649ec4b475e08a1333d4389b56c5c373511c4ebce'}


def check_marks(raw_dir=None, cta_dir=None):
    days = tuple(date.fromisoformat(r['session_date']) for r in nvent.rows(nvent.SESSIONS))
    assert days == tuple(sorted(set(days)))
    rows = nvent.rows(MARKS)
    keys, prices, counts = set(), {}, Counter()
    raw = {}
    if raw_dir is not None:
        for symbol in SPECS:
            for i, kind in enumerate(('nasdaq', 'yahoo')):
                spec = {'sha256': HASHES[symbol][i], 'date_format': '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'}
                raw[kind, symbol] = nvent.read_raw(kind, raw_dir / f'{kind}_{symbol}.csv', {kind: spec})
    for row in rows:
        symbol, day = row['ticker'], date.fromisoformat(row['date'])
        security, ex, _, _, _, _, _ = SPECS[symbol]
        key = (str(day), security)
        assert key not in keys and row['security_id'] == security and date.fromisoformat(ex) <= day <= END
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        price = Decimal(row['nominal_close_usd'])
        assert price > 0 and nvent.cents(price) == price
        for i, kind in enumerate(('nasdaq', 'yahoo')):
            assert row[f'{kind}_sha256'] == HASHES[symbol][i]
            assert Decimal(row[f'{kind}_close_usd']) == price
            line, volume = int(row[f'{kind}_line']), int(row[f'{kind}_volume'])
            assert line > 1 and volume > 0
            if raw:
                assert raw[kind, symbol][day] == (line, price, volume)
        keys.add(key); prices[symbol, str(day)] = price; counts[symbol] += 1
    for symbol, (security, ex, ratio, expected, first, last, memo) in SPECS.items():
        expected_days = {str(d) for d in days if date.fromisoformat(ex) <= d <= END}
        assert {d for d, issue in keys if issue == security} == expected_days
        assert counts[symbol] == expected and prices[symbol, ex] == Decimal(first) and prices[symbol, str(END)] == Decimal(last)
    assert len(keys) == 332
    for anchor in ANCHORS:
        expected = Decimal(anchor['close_usd']) if 'close_usd' in anchor else nvent.cents(Decimal(anchor['value_usd']) / Decimal(anchor['shares']))
        assert prices[anchor['symbol'], anchor['date']] == expected
    cta = json.loads(CTA.read_text())
    for day, source in cta.items():
        assert source['sha256'] == CTA_HASHES[day]
        assert source['line'] == {'2021-11-18': 12274, '2021-12-31': 12489}[day]
        fields = next(csv.reader([source['raw']]))
        assert fields[0] == 'ConsolidatedEODSummary' and fields[3:6] == ['ANET', 'Equity', 'NYSE']
        assert Decimal(fields[7]) == prices['ANET', day]
        if cta_dir is not None:
            path = cta_dir / f'CTA.Summary.EODSUM.{day.replace("-", "")}.csv'
            assert COVERAGE.digest(path) == source['sha256']
            lines = path.read_text().splitlines()
            assert lines[1] == source['header'] and lines[source['line'] - 1] == source['raw']
    assert set(cta) == set(CTA_HASHES)
    split_rows = nvent.rows(SPLITS)
    assert len(split_rows) == len(SPECS) and {r['symbol'] for r in split_rows} == set(SPECS)
    for r in split_rows:
        security, ex, ratio, _, _, _, memo = SPECS[r['symbol']]
        assert (r['date'], r['security_id'], r['ratio'], r['source_url']) == (ex, security, ratio, f'https://infomemo.theocc.com/infomemos?number={memo}')
    return keys, dict(counts)


def audit(raw_dir=None, cta_dir=None):
    keys, counts = check_marks(raw_dir, cta_dir)
    witnesses = arithmetic_witnesses(SPLITS, archive_path=MARKS)
    assert len(witnesses) == 4
    protocol, inputs = previous.coverage_inputs(include_new_rights=True)
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    valued_inputs = {**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)}
    valued = COVERAGE.run(ROOT, protocol, **valued_inputs)
    final_inputs = {**valued_inputs, 'split_terms': (*inputs['split_terms'], SPLITS)}
    final = COVERAGE.run(ROOT, protocol, **final_inputs)
    assert before['identity_transfers'] == valued['identity_transfers'] == final['identity_transfers']
    prior_gaps, after_gaps = (set(map(tuple, x['missing_hold_marks'])) for x in (before, valued))
    assert prior_gaps - after_gaps == keys and not (after_gaps - prior_gaps)
    assert len(prior_gaps) == 4004 and len(after_gaps) == 3672
    mark_changes = compare_marks(before, valued, MARKS.relative_to(ROOT).as_posix())
    right_changes = compare(valued, final, (SPLITS.relative_to(ROOT).as_posix(),), 0)
    assert right_changes['unique_unresolved_rights']['possible_hold_unresolved_right'] == {'before': 39, 'after': 35}
    assert valued['missing_hold_marks'] == final['missing_hold_marks']
    prior = json.loads(previous.RESULT.read_text())
    for key, value in right_changes['unique_unresolved_rights'].items():
        assert value['before'] == prior['unique_unresolved_rights'][key]['after']
    return {
        'scope': 'conditional retained-position valuation, no execution evidence',
        'previous_result_sha256': COVERAGE.digest(previous.RESULT),
        'source_sha256': {p.relative_to(ROOT).as_posix(): COVERAGE.digest(p) for p in (MARKS, SPLITS, CTA, nvent.SESSIONS)},
        'archive_sources': {symbol: {kind: {'sha256': HASHES[symbol][i], 'url': f'https://raw.githubusercontent.com/dieperdev/{"nasdaq-stock-data" if kind == "nasdaq" else "yfinance-stock-data"}/{COMMITS[kind]}/data/{symbol}.csv'} for i, kind in enumerate(('nasdaq', 'yahoo'))} for symbol in SPECS},
        'cta_sources': {day: {'sha256': sha, 'url': f'https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.{day.replace("-", "")}.csv?date={day.replace("-", "")}'} for day, sha in CTA_HASHES.items()},
        'anchors': ANCHORS, 'added_marks_by_symbol': counts, 'added_execution_keys': 0,
        'split_witnesses': witnesses, 'valuation_changes': mark_changes, 'rights_changes': right_changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path, help='directory with eight raw Nasdaq and Yahoo CSVs')
    parser.add_argument('--cta-dir', type=Path, help='directory with two CTA.Summary.EODSUM.YYYYMMDD.csv files')
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir, args.cta_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
