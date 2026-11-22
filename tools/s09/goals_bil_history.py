"""Build a split-aware analytical BIL NAV series from issuer workbooks."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / '.research_work/long_history/goals_bil'
OUT = ROOT / 'research/goal_based_portfolio/dynamic_cushion'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
CUTOFF = date(2018, 12, 31)
EVALUATION_END = date(2019, 1, 2)
SPLIT = date(2017, 11, 30)
BAD_TERMS = date(2008, 3, 3)
BAD_AUM_IDENTITY = date(2014, 10, 7)
STARTS = [date(2007, 12, 31), date(2011, 6, 30), date(2017, 12, 29)]
NAV = 'navhist-us-en-bil.xlsx'
NAV_HASH = '14b3448596972532085cc77e701ace8a6b3e25d4c775240a68aacaaeaac9c8aa'
DISTRIBUTIONS = 'spdr-etf-historical-distributions.xlsx'
DISTRIBUTIONS_HASH = '0008b3cc16472d89944e1cf36dced2ec5df5430e07c8731fcf1e38f3dd67774c'
BASE = 'https://www.ssga.com/library-content/products/fund-data/etfs/us/'
SEC_ANNUAL_2008_2017 = 'https://www.sec.gov/Archives/edgar/data/1064642/000119312518331964/R313.htm'
SEC_ANNUAL_2018 = 'https://www.sec.gov/Archives/edgar/data/1064642/000119312519278074/d798439d497k.htm'
ISSUER_SPLIT_RELEASE = ('https://www.streetinsider.com/Press%2BReleases/'
                        'State%2BStreet%2BGlobal%2BAdvisors%2BAnnounces%2BETF%2BShare%2BSplits/13511071.html')
PUBLISHED = dict(zip(range(2008, 2019), ('1.77', '0.07', '0.01', '-0.05', '-0.04', '-0.07',
                                        '-0.10', '-0.11', '0.12', '0.69', '1.70')))
D = Decimal


def receipt(path):
    return {'path': path.relative_to(ROOT).as_posix(), 'sha256': sha256(path.read_bytes()).hexdigest(),
            'bytes': path.stat().st_size}


def workbook_rows(path, sheet, max_col):
    with path.open('rb') as stream:
        book = load_workbook(stream, read_only=True, data_only=True)
        try:
            yield from book[sheet].iter_rows(max_col=max_col, values_only=True)
        finally:
            book.close()


def nav_inputs(path):
    marks = {}
    rows = workbook_rows(path, 'navhist', 4)
    assert next(rows)[0] == 'Fund Name:'
    assert next(rows)[:2] == ('Ticker Symbol:', 'BIL')
    next(rows)
    assert next(rows) == ('Date', 'NAV', 'Shares Outstanding', 'Total Net Assets')
    for number, (day_text, nav, shares, assets) in enumerate(rows, 5):
        if not day_text or nav is None:
            continue
        day = datetime.strptime(day_text, '%d-%b-%Y').date()
        if day > EVALUATION_END:
            continue
        assert day not in marks and nav > 0 and shares > 0 and assets > 0
        identity_gap = abs(nav * shares - assets) / assets
        assert (identity_gap <= 1e-7) == (day != BAD_AUM_IDENTITY)
        marks[day] = (D(str(nav)), D(str(shares)), number, identity_gap)
    assert min(marks) == date(2007, 5, 30)
    return marks


def distribution_inputs(path):
    payouts = {}
    rows = workbook_rows(path, 'dividend', 10)
    assert next(rows)[1:9] == ('TICKER', 'CUSIP', 'EX-DATE', 'RECORD DATE', 'PAYABLE DATE', 'DIVIDEND ($)',
                              'SHORT TERM CAPITAL GAIN ($)', 'LONG TERM CAPITAL GAIN ($)')
    for number, (_, ticker, cusip, ex, record, pay, income, short, long, _) in enumerate(rows, 2):
        if ticker != 'BIL':
            continue
        day = datetime.strptime(ex, '%m/%d/%Y').date()
        if day > CUTOFF:
            continue
        assert cusip == '78468R663' and day not in payouts
        amount = tuple(D(str(value).strip() or '0') for value in (income, short, long))
        assert all(part >= 0 for part in amount)
        record, pay = (datetime.strptime(value, '%m/%d/%Y').date() for value in (record, pay))
        assert (day <= record <= pay) == (day != BAD_TERMS)
        payouts[day] = (amount, record, pay, number)
    return payouts


def build():
    nav_file, distribution_file = RAW / NAV, RAW / DISTRIBUTIONS
    source_inputs = [receipt(nav_file), receipt(distribution_file), receipt(CALENDAR)]
    assert [entry['sha256'] for entry in source_inputs[:2]] == [NAV_HASH, DISTRIBUTIONS_HASH]
    marks, payouts = nav_inputs(nav_file), distribution_inputs(distribution_file)
    with CALENDAR.open(encoding='utf-8', newline='') as stream:
        dates = [date.fromisoformat(row['date']) for row in csv.DictReader(stream)]
    expected = [day for day in dates if min(marks) <= day <= EVALUATION_END]
    extra = set(marks) - set(expected)
    assert extra == {date(2012, 10, 29), date(2012, 10, 30), date(2014, 4, 18)}
    assert set(expected) <= marks.keys() and payouts.keys() <= set(expected)
    assert expected[-2:] == [CUTOFF, EVALUATION_END]
    assert len(expected) == 2920 and len(payouts) == 139

    index = D(100)
    previous_nav = None
    closing_levels, out = {}, []
    for day in expected:
        mark, shares, nav_row, _ = marks[day]
        split = D('0.5') if day == SPLIT else D(1)
        amount, record, pay, dist_row = payouts.get(day, ((D(0),) * 3, None, None, None))
        factor = (mark + sum(amount)) * split / previous_nav if previous_nav is not None else None
        assert factor is None or abs(factor - 1) < D('.01')
        if factor is not None:
            index *= factor
        if day == SPLIT:
            assert abs(shares / previous_shares - split) < D('.01')
        closing_levels[day.year] = index
        out.append({'date': day, 'nav_total_return_index': f'{index:.14f}',
                    'evaluation_tail_only': day > CUTOFF,
                    'daily_total_return': f'{factor - 1:.15f}' if factor is not None else None,
                    'nominal_nav_usd': mark, 'shares_outstanding': shares, 'split_new_per_old': split,
                    'income_usd_per_share': amount[0], 'short_gain_usd_per_share': amount[1],
                    'long_gain_usd_per_share': amount[2], 'raw_record_date': record, 'raw_pay_date': pay,
                    'pay_date_for_accounting': pay if day != BAD_TERMS else None,
                    'nav_source_row': nav_row, 'distribution_source_row': dist_row})
        previous_nav, previous_shares = mark, shares

    checks = {}
    for year, published in PUBLISHED.items():
        calculated = 100 * (closing_levels[year] / closing_levels[year - 1] - 1)
        checks[year] = {'calculated_percent': float(calculated), 'published_percent': float(published),
                        'absolute_difference_pp': float(abs(calculated - D(published)))}
    assert max(row['absolute_difference_pp'] for row in checks.values()) < .025
    test_windows = {}
    for origin in STARTS:
        assert origin in expected
        start = expected.index(origin)
        test_windows[origin.isoformat()] = {'origin_and_forward_marks': len(expected[start:start + 253]),
                                           'end_after_252_returns': expected[start + 252].isoformat(),
                                           'available_marks_through_origin': start + 1}
    metadata = {
        'ticker': 'BIL', 'first_nav': str(expected[0]), 'end': str(EVALUATION_END), 'marks': len(expected),
        'calibration_end': str(CUTOFF), 'evaluation_tail_only': str(EVALUATION_END),
        'extra_nonexchange_nav_dates': [str(day) for day in sorted(extra)],
        'issuer_aum_identity_discrepancy': {
            'date': str(BAD_AUM_IDENTITY), 'relative_gap': marks[BAD_AUM_IDENTITY][3],
            'action': 'Keep the directly published NAV. Shares and total net assets are ignored in the return series.'},
        'distributions': {'all_issuer_rows': len(payouts), 'positive_rows': sum(sum(row[0]) > 0 for row in payouts.values()),
                          'pay_date_conflict_ex_date': str(BAD_TERMS), 'conflict_source_row': payouts[BAD_TERMS][3],
                          'conflict_action': 'Keep issuer ex-date and amount for NAV proxy. Do not admit cash spendability for this entitlement.'},
        'reverse_split': {'date': str(SPLIT), 'new_per_old': .5, 'split_source': ISSUER_SPLIT_RELEASE},
        'sources': {'nav': BASE + NAV, 'distribution_terms': BASE + DISTRIBUTIONS,
                    'annual_returns_2008_through_2017': SEC_ANNUAL_2008_2017, 'annual_return_2018': SEC_ANNUAL_2018},
        'source_files': source_inputs, 'code': receipt(Path(__file__)), 'annual_return_checks': checks,
        'historic_replay_coverage': test_windows,
        'scope': 'Retrospective total return proxy from issuer NAV, including documented split and distributions reinvested at ex-date. '
                 'NAV is a valuation, not a firm trading price or cash account. No market quote, funding, spread, or auction evidence is supplied.'}
    return out, metadata


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    import io

    rows, metadata = build()
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=rows[0].keys(), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    body = buffer.getvalue().encode('utf-8')
    output = OUT / 'bil_nav.csv'
    metadata['output'] = {'path': output.relative_to(ROOT).as_posix(), 'sha256': sha256(body).hexdigest(),
                          'bytes': len(body)}
    manifest = json.dumps(metadata, ensure_ascii=False, indent=2).encode('utf-8') + b'\n'
    result = OUT / 'bil_nav_receipt.json'
    if args.check:
        assert output.read_bytes() == body and result.read_bytes() == manifest
    else:
        output.write_bytes(body)
        result.write_bytes(manifest)
    print(f'{len(rows)} BIL marks and {len(metadata["annual_return_checks"])} annual NAV checks')


if __name__ == '__main__':
    main()
