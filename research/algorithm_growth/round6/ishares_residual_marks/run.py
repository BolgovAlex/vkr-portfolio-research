"""Проверка последних номинальных оценок S09 по архиву позиций iShares"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.apa_march_mark import run as prior
from research.algorithm_growth.round6.hsic_nominal_scale.run import (
    EXCHANGE_TZ, MARK_FIELDS, chart_date, csv_text, verified_bytes,
)
from research.algorithm_growth.round6.nvent_year.run import cents, decimal_field
from research.algorithm_growth.round6.valuation_only.run import DAILY_MARKS, LAYER, compare_marks


HERE = Path(__file__).resolve().parent
SOURCES, HOLDINGS, MARKS, RESULT = (HERE / name for name in (
    'sources.json', 'holdings.jsonl', 'valuation_marks.csv', 'result.json',
))
apa, hsic = prior.apa, prior.hsic
ROUND = HERE.parent
FUNDS = {
    'IVV': (239726, 'https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf'),
    'ITOT': (239724, 'https://www.ishares.com/us/products/239724/ishares-core-s-p-total-us-stock-market-etf'),
    'IWB': (239707, 'https://www.ishares.com/us/products/239707/ishares-russell-1000-etf-iwb'),
}
API = ('https://www.ishares.com/varnish-api/blk-one01-product-data/product-data/api/v2/get-product-data'
       '?appSubType=ISHARES&appType=PRODUCT_PAGE&component=holdings.all&locale=en_US'
       '&portfolioId={product}&targetSite=us-ishares&userType=individual&excludeContent=true&asOfDate={day}')
SYMBOLS = {
    'CUSIP.74251V102': 'PFG',
    'CUSIP.806407102': 'HSIC',
    'CUSIP.311900104': 'FAST',
    'CUSIP.577081102': 'MAT',
    'CUSIP.640268108': 'NKTR',
    'CUSIP.10922N103': 'BHF',
}
COLUMNS = ('cusip', 'ticker', 'issueName', 'isin', 'assetClass', 'currencyCode',
           'unitsHeld', 'unitPrice', 'localFxRate')
FROZEN_ARCHIVES = (
    ROUND / 'dated_basis_marks/unresolved.csv',
    ROUND / 'residual_nominal_prices/unresolved.csv',
    hsic.RESULT,
)


def funds_url(fund, day):
    return API.format(product=FUNDS[fund][0], day=day.replace('-', ''))


def holdings_excerpt(raw, security, ticker):
    payload = json.loads(raw, parse_float=Decimal)
    scope = payload['pageScopeData']
    container = payload['componentsByNameMap']['holdings']['containersByNameMap']['all']
    data = container['dataPointsByNameMap']
    assert container['hasData'] and data['asOfDate']['name'] == 'asOfDate'
    assert data['unitPrice']['label'] == 'Price' and data['unitsHeld']['label'] == 'Quantity'
    assert scope['productName'] == payload['fundName'] and scope['productType'] == 'IShares ETF'
    cusips, tickers = (data[column]['value'] for column in ('cusip', 'ticker'))
    product = (payload['productId'], scope['portfolioId'], scope['ticker'])
    currencies = (payload['currencyCode'], scope['currencyCode'])
    date_text = str(data['asOfDate']['value'])
    session = datetime.strptime(date_text, '%Y%m%d').date().isoformat()
    assert data['asOfDate']['formattedValue'] == date.fromisoformat(session).strftime('%b %d, %Y')

    rows = []
    if cusips is None or tickers is None:
        assert cusips is None and tickers is None
        assert all(data[column]['value'] is None for column in COLUMNS)
    else:
        assert all(len(data[column]['value']) == len(cusips) for column in COLUMNS)
        for index, (cusip, symbol) in enumerate(zip(cusips, tickers, strict=True)):
            if cusip != security.removeprefix('CUSIP.') and symbol != ticker:
                continue
            row = {column: data[column]['value'][index] for column in COLUMNS}
            row.update({column: str(value) for column, value in row.items() if isinstance(value, Decimal)})
            row['formattedUnitPrice'] = data['unitPrice']['formattedValue'][index]
            rows.append({'index': index, **row})
    return {'product': list(product), 'currencies': list(currencies), 'as_of': session,
            'positions': len(cusips or ()), 'identity_matches': rows}


def direct_excerpt(raw, provider, ticker, days):
    payload = json.loads(raw, parse_float=Decimal)
    if provider == 'nasdaq':
        assert payload['status']['rCode'] == 200
        data = payload['data']
        assert data['symbol'] == ticker and data['tradesTable']['headers']['close'] == 'Close/Last'
        rows = data['tradesTable']['rows']
        assert len(rows) == data['totalRecords']
        quotes = []
        for index, row in enumerate(rows):
            day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
            if day in days:
                quotes.append({'date': day, 'index': index, 'close': str(decimal_field(row['close'])),
                               'volume': int(decimal_field(row['volume']))})
        assert sorted(row['date'] for row in quotes) == sorted(days)
        return {'rows': sorted(quotes, key=lambda row: row['date'])}

    chart = payload['chart']
    assert chart['error'] is None
    data, = chart['result']
    meta = data['meta']
    assert (meta['symbol'], meta['currency'], meta['dataGranularity'], meta['exchangeTimezoneName']) == (
        ticker, 'USD', '1d', EXCHANGE_TZ.key,
    )
    quote, = data['indicators']['quote']
    rows = enumerate(zip(data['timestamp'], quote['close'], quote['volume'], strict=True))
    quotes = [{'date': chart_date(stamp), 'index': index, 'timestamp': stamp,
               'close': str(close), 'volume': volume}
              for index, (stamp, close, volume) in rows if chart_date(stamp) in days]
    assert sorted(row['date'] for row in quotes) == sorted(days)
    splits = [{'session': chart_date(event['date']), 'ratio': event['splitRatio']}
              for event in data.get('events', {}).get('splits', {}).values()]
    return {'rows': sorted(quotes, key=lambda row: row['date']), 'splits': splits}


def nominal_comparisons(sources, direct_dir, keys):
    compared = defaultdict(dict)
    for path in FROZEN_ARCHIVES[:2]:
        for row in apa.rows(path):
            key = row['date'], row['security_id']
            if key in keys:
                assert row['ticker'] == SYMBOLS[key[1]]
                for provider in ('nasdaq', 'yahoo'):
                    value = row[f'{provider}_close_usd']
                    if value:
                        compared[key][f'{provider}_frozen'] = [value, value]

    hsic_security = hsic.SECURITY
    scale = json.loads(hsic.RESULT.read_bytes())['scale_evidence']
    for row in scale['unresolved_candidates']:
        key = row['date'], hsic_security
        assert key in keys
        compared[key]['nasdaq_frozen'] = row['nasdaq_nominal_cents']
        for provider in ('yahoo_archive', 'yahoo_chart'):
            value = row[f'{provider}_nominal_cents']
            compared[key][provider] = [value, value]

    for ticker, providers in sources['direct_quotes'].items():
        security, = (key for key, symbol in SYMBOLS.items() if symbol == ticker)
        days = {day for day, issue in keys if issue == security}
        split = sources['later_splits'].get(ticker)
        for provider, receipt in providers.items():
            excerpt = receipt['excerpt']
            if direct_dir is not None:
                raw = verified_bytes(direct_dir / receipt['file'], receipt)
                assert direct_excerpt(raw, provider, ticker, days) == excerpt
            assert {row['date'] for row in excerpt['rows']} == days
            if provider == 'yahoo':
                expected = [{'session': split['session'], 'ratio': split['ratio']}] if split else []
                assert excerpt['splits'] == expected
            for row in excerpt['rows']:
                if row['volume'] <= 0:
                    continue
                price = Decimal(row['close'])
                assert price.is_finite() and price > 0
                if split:
                    assert row['date'] < split['session']
                    numerator, denominator = map(Decimal, split['ratio'].split(':'))
                    price = price * numerator / denominator
                value = str(cents(price))
                compared[row['date'], security][f'{provider}_direct'] = [value, value]
    assert set(compared) == keys
    return compared


def assess_fund(receipt, day, security, ticker, fund):
    product, _ = FUNDS[fund]
    assert receipt['product'] == [product, str(product), fund]
    assert receipt['currencies'] == ['USD', 'USD']
    matches = receipt['identity_matches']
    if receipt['as_of'] != day:
        return 'different_as_of_date', None
    if not receipt['positions']:
        return 'no_holdings_returned', None
    if not matches:
        return 'security_absent_from_report', None

    if len(matches) != 1:
        return 'conflicting_identity_matches', None
    row = matches[0]
    cusip = security.removeprefix('CUSIP.')
    isin = row['isin']
    if ((row['cusip'], row['ticker']) != (cusip, ticker)
            or not isinstance(isin, str) or len(isin) != 12 or isin[:11] != 'US' + cusip):
        return 'conflicting_identity_matches', None
    assert 0 <= row['index'] < receipt['positions'] and row['issueName']
    if (row['assetClass'], row['currencyCode']) != ('Equity', 'USD'):
        return 'unverified_currency_or_unit', None
    if any(row[column] is None for column in ('unitsHeld', 'unitPrice', 'localFxRate')):
        return 'unverified_currency_or_unit', None
    units, price, fx = (Decimal(row[column]) for column in ('unitsHeld', 'unitPrice', 'localFxRate'))
    if (not all(value.is_finite() for value in (units, price, fx))
            or units <= 0 or price <= 0 or fx != 1 or price != cents(price)
            or decimal_field(row['formattedUnitPrice']) != price):
        return 'unverified_currency_or_unit', None
    return 'identified', price


def check_prices(keys, sources, holdings_dir, direct_dir):
    by_key = defaultdict(dict)
    quotes = nominal_comparisons(sources, direct_dir, keys)
    for line in HOLDINGS.read_text().splitlines():
        record = json.loads(line)
        day, security, fund = (record[field] for field in ('date', 'security_id', 'fund'))
        key, ticker = (day, security), SYMBOLS[security]
        assert key in keys and fund in FUNDS and fund not in by_key[key]
        assert record['url'] == funds_url(fund, day)
        assert record['file'] == f'{fund}_{day}.json'
        if holdings_dir is not None:
            raw = verified_bytes(holdings_dir / record['file'], record)
            assert holdings_excerpt(raw, security, ticker) == record['excerpt']
        by_key[key][fund] = record['excerpt']

    assert set(by_key) == keys
    evidence, marks = [], []
    for day, security in sorted(keys):
        ticker = SYMBOLS[security]
        rows = by_key[day, security]
        assert rows.keys() == FUNDS.keys()
        assessments = {fund: assess_fund(rows[fund], day, security, ticker, fund) for fund in FUNDS}
        valid_prices = {fund: price for fund, (_, price) in assessments.items() if price is not None}
        conflicts = {reason for reason, _ in assessments.values()
                     if reason in {'conflicting_identity_matches', 'unverified_currency_or_unit'}}
        archive_ranges = quotes[day, security]
        outcome = {'date': day, 'security_id': security, 'ticker': ticker,
                   'fund_checks': {fund: state for fund, (state, _) in assessments.items()},
                   'archive_nominal_close_ranges_usd': archive_ranges}
        evidence.append(outcome)
        if conflicts or len(set(valid_prices.values())) != 1:
            outcome['decision'] = 'unresolved_fund_evidence'
            continue
        fund, price = next(iter(valid_prices.items()))
        matched = [name for name, (lower, upper) in archive_ranges.items()
                   if Decimal(lower) <= price <= Decimal(upper)]
        if not matched:
            outcome['decision'] = 'unresolved_archive_disagreement'
            continue
        outcome.update(decision='valuation_only', source_fund=fund, unit_price_usd=str(cents(price)),
                       nominal_archive_matches=matched)
        marks.append({'date': day, 'security_id': security, 'ticker': ticker,
                      'nominal_close_usd': str(cents(price)), 'scope': 'valuation_only',
                      'execution_allowed': 'False'})
    return evidence, marks


def audit(holdings_dir=None, direct_dir=None):
    sources = json.loads(SOURCES.read_bytes())
    assert sources['fund_pages'] == {fund: url for fund, (_, url) in FUNDS.items()}
    assert apa.digest(prior.RESULT) == sources['apa_march_result_sha256']
    baseline = json.loads(prior.RESULT.read_bytes())
    assert baseline['main_revision'] == sources['main_revision']
    keys = set(map(tuple, baseline['remaining_possible_hold_mark_keys']))
    assert len(keys) == len(baseline['remaining_possible_hold_mark_keys']) == 18
    evidence, marks = check_prices(keys, sources, holdings_dir, direct_dir)
    assert MARKS.read_text() == csv_text(MARK_FIELDS, marks)
    new_marks = {(row['date'], row['security_id']) for row in marks}

    protocol, inputs = apa.disputed.coverage_inputs(include_receipts=True)
    inputs['valuation_paths'] += (apa.MARKS, hsic.MARKS, prior.MARKS)
    inputs['identity_path'] += (apa.MOVES,)
    inputs.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    before = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    assert set(before['missing_hold_marks']) == keys
    assert before['origin_windows'] == baseline['development_year_windows'] == 46
    assert len(before['missing_off_roster_trade_states']) == baseline['unchanged_off_roster_trade_state_gaps'] == 668

    name = MARKS.relative_to(apa.ROOT).as_posix()
    inputs['valuation_paths'] += (MARKS,)
    after = apa.COVERAGE.run(apa.ROOT, protocol, **inputs)
    # Полностью закрытая категория отсутствует в сводке покрытия
    for run in (before, after):
        counts = run['counts_by_layers'][LAYER]['unique_missing_keys']
        for category in DAILY_MARKS:
            counts.setdefault(category, 0)
    comparison = compare_marks(before, after, name)
    for section in ('unique_missing_marks', 'window_gates'):
        assert all(item['before'] == baseline[section][metric]['after']
                   for metric, item in comparison[section].items())
    assert before['identity_transfers'] == after['identity_transfers']
    assert before['missing_off_roster_trade_states'] == after['missing_off_roster_trade_states']
    assert before['all_gap_keys']['s04'] == after['all_gap_keys']['s04']
    old_gaps, new_gaps = (record['all_gap_keys'][LAYER] for record in (before, after))
    removed = {}
    for category in old_gaps.keys() | new_gaps.keys():
        old, new = (set(record.get(category, ())) for record in (old_gaps, new_gaps))
        expected = old - new_marks if category in DAILY_MARKS else old
        assert new == expected, category
        if new != old:
            removed[category] = sorted(old - new)
    assert set(after['missing_hold_marks']) == keys - new_marks
    for old, new in zip(before['windows'], after['windows'], strict=True):
        old_layer, new_layer = (window['layers'][LAYER] for window in (old, new))
        valuation_fields = {'counts', 'first_failure_witnesses', 'optimistic_own_roster_support_complete',
                            'conservative_inventory_support_complete'}
        assert ({key: value for key, value in old_layer.items() if key not in valuation_fields}
                == {key: value for key, value in new_layer.items() if key not in valuation_fields})
        old_examples, new_examples = (layer['first_failure_witnesses'] for layer in (old_layer, new_layer))
        assert ({key: value for key, value in old_examples.items() if key not in DAILY_MARKS}
                == {key: value for key, value in new_examples.items() if key not in DAILY_MARKS})

    artifacts = (SOURCES, HOLDINGS, MARKS, *FROZEN_ARCHIVES)
    return {
        'main_revision': sources['main_revision'], 'as_of': sources['as_of'],
        'baseline_apa_march_result_sha256': sources['apa_march_result_sha256'],
        'artifact_sha256': {path.relative_to(apa.ROOT).as_posix(): apa.digest(path) for path in artifacts},
        'development_year_windows': before['origin_windows'], 'candidate_valuation_keys': len(keys),
        'added_valuation_marks': len(marks),
        'source_fund_counts': dict(Counter(row['source_fund'] for row in evidence if 'source_fund' in row)),
        'holdings_responses': len(keys) * len(FUNDS),
        'price_evidence': evidence, 'removed_valuation_gap_keys': dict(sorted(removed.items())),
        'added_execution_keys': 0, 'remaining_possible_hold_mark_keys': after['missing_hold_marks'],
        'remaining_new_roster_mark_keys': new_gaps.get('new_roster_missing_daily_mark', []),
        'unchanged_off_roster_trade_state_gaps': len(after['missing_off_roster_trade_states']),
        **comparison,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path, help='Снимки ответов iShares')
    parser.add_argument('--direct-dir', type=Path, help='Снимки ответов Nasdaq и Yahoo')
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir, args.direct_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
