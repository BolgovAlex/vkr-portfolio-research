"""Сверка цены фонда на всех сессиях октябрьского окна и квартальных сигналах."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from research.algorithm_growth.round6.ishares_residual_marks.run import API, FUNDS
from research.completion.s01_monthly_paths.audit import csv_text
from research.completion.s01_oct23.prices_audit import ENTRY, EXIT, SIGNAL, archive_marks, coverage, daily_inputs


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PILOT = ROOT / 'research/completion/m06_settlement_extension/trade_dates.csv'
QUARTERS = ROOT / 'research/completion/s01_krs_quarterly_anchors/by_issue.csv'
COLUMNS = ('cusip', 'ticker', 'assetClass', 'currencyCode', 'unitsHeld', 'unitPrice', 'localFxRate')
FISERV = 'CUSIP.337738108'
NEWELL = 'CUSIP.651229106'
TICKER_FAMILY = {'CUSIP.084670702': {'BRK.B', 'BRK-B', 'BRKB'}, 'CUSIP.115637209': {'BF.B', 'BF-B', 'BFB'}}
PRODUCT_IDS = {fund: info[0] for fund, info in FUNDS.items()} | {'IJR': 239774}
COMPARISON_LIMIT = Decimal('0.0005')


def known_symbol(issue, day, dated, observed):
    if issue == FISERV and '2023-06-07' <= day <= '2025-11-10':
        return dated in ('FISV', 'FI') and observed == 'FI'
    if dated == observed:
        return True
    accepted = TICKER_FAMILY.get(issue, set())
    return dated in accepted and observed in accepted


def fund_prices(raw, record, dated):
    data_bytes = raw.read_bytes()
    if (len(data_bytes), sha256(data_bytes).hexdigest()) != (record['bytes'], record['sha256']):
        raise ValueError(f'Не совпал отпечаток {raw.name}')
    doc = json.loads(data_bytes, parse_float=Decimal)
    product = doc['pageScopeData']
    values = doc['componentsByNameMap']['holdings']['containersByNameMap']['all']['dataPointsByNameMap']
    day = record['request_date']
    asset = record['fund']
    expected_day = day.replace('-', '')
    if (raw.name != f'{asset}_{day}.json' or record['url'] != API.format(product=PRODUCT_IDS[asset], day=expected_day)
            or record['as_of_date'] != expected_day or str(values['asOfDate']['value']) != expected_day
            or doc['productId'] != PRODUCT_IDS[asset] or product['ticker'] != asset or product['currencyCode'] != 'USD'
            or len(values['cusip']['value']) != record['holdings_rows']
            or values['unitPrice'].get('asOfDate') is not None):
        raise ValueError(f'Изменилось назначение или дата состава {raw.name}')

    prices = defaultdict(set)
    for cusip, ticker, kind, currency, quantity, value, fx in zip(*(values[key]['value'] for key in COLUMNS), strict=True):
        issue = f'CUSIP.{cusip}'
        if (issue not in dated or not known_symbol(issue, day, dated[issue], ticker) or kind != 'Equity'
                or currency != 'USD' or quantity is None or value is None or fx is None):
            continue
        price = Decimal(value)
        if Decimal(quantity) > 0 and price.is_finite() and price > 0 and Decimal(fx) == 1:
            prices[issue].add(price)
    return {issue: next(iter(marks)) for issue, marks in prices.items() if len(marks) == 1}


def pilot(raw, cta, receipts, sessions):
    roster = coverage(SIGNAL).sort_index()
    dated = roster.ticker.to_dict()
    if len(dated) != 437 or int(roster.joint_candidate.sum()) != 313 or roster.ticker.duplicated().any():
        raise ValueError('Изменился датированный состав октябрьского окна')
    symbols = {issue: 'FI' if issue == FISERV else symbol for issue, symbol in dated.items()}
    market, _ = daily_inputs(cta, sessions, set(symbols.values()))
    archive = archive_marks(sessions, roster)
    primary_days, corroborated_days = Counter(), defaultdict(set)
    by_session, marks = [], []

    for day in sessions:
        reports = [f'{fund}_{day}.json' for fund in ('IVV', 'IWB')]
        ivv, iwb = (fund_prices(raw / name, receipts[name], dated) for name in reports)
        ijr_name = f'IJR_{day}.json'
        ijr = fund_prices(raw / ijr_name, receipts[ijr_name], {NEWELL: dated[NEWELL]})
        counts = Counter()
        for issue, symbol in symbols.items():
            left, right = ivv.get(issue), iwb.get(issue)
            closing = market[day][symbol]['cta_primary_close_usd']
            counts['ivv_price'] += left is not None
            counts['iwb_price'] += right is not None
            same_fund_price = left is not None and left == right
            counts['both_funds_equal'] += same_fund_price
            counts['both_funds_differ'] += left is not None and right is not None and left != right
            nwl_small_cap_pair = issue == NEWELL and left is None and right is not None and right == ijr.get(issue)
            if closing is not None:
                primary_days[issue] += day != SIGNAL
                if day != SIGNAL:
                    corroborated_days[issue].add(day)
                counts['cta_primary'] += 1
                if left is not None:
                    counts['ivv_cta_equal' if left == Decimal(str(closing)) else 'ivv_cta_differ'] += 1
            elif same_fund_price or nwl_small_cap_pair:
                counts['funds_equal_without_cta'] += 1
                counts['nwl_equal_iwb_ijr_without_cta'] += nwl_small_cap_pair
                reference = archive.get(dated[issue], {}).get(day)
                adjusted = reference[2] if reference else None
                fund_price = right if nwl_small_cap_pair else left
                close_agrees = adjusted is not None and abs(adjusted / fund_price - 1) <= COMPARISON_LIMIT
                counts['archive_within_5bp' if close_agrees else 'archive_over_5bp' if reference else 'archive_missing'] += 1
                if day != SIGNAL and close_agrees:
                    corroborated_days[issue].add(day)
                marks.append({'date': day, 'security_id': issue, 'ticker_s02': dated[issue],
                              'fund_pair': 'IWB/IJR' if nwl_small_cap_pair else 'IVV/IWB', 'funds_price_usd': str(fund_price),
                              'nominal_archive_price_usd': str(adjusted) if adjusted is not None else '',
                              'archive_within_5bp': close_agrees if adjusted is not None else ''})
        by_session.append({'date': day, **{key: counts[key] for key in (
            'ivv_price', 'iwb_price', 'both_funds_equal', 'both_funds_differ', 'cta_primary', 'ivv_cta_equal',
            'ivv_cta_differ', 'funds_equal_without_cta', 'nwl_equal_iwb_ijr_without_cta', 'archive_within_5bp',
            'archive_over_5bp', 'archive_missing')}})

    total = {key: sum(row[key] for row in by_session) for key in by_session[0] if key != 'date'}
    conditional = set(roster.index[roster.joint_candidate])
    hold_dates = set(sessions[1:])
    required = len(hold_dates)
    coverage_by_day = {'all': len(dated), 'conditional_m06': len(conditional), 'hold_sessions': required,
                       'cta_all_sessions': sum(count == required for count in primary_days.values()),
                       'cta_all_sessions_conditional': sum(primary_days[i] == required for i in conditional),
                       'corroborated_all_sessions': sum(len(days) == required for days in corroborated_days.values()),
                       'corroborated_all_sessions_conditional': sum(len(corroborated_days[i]) == required for i in conditional),
                       'conditional_missing_paths': {i: {'ticker_s02': dated[i], 'dates': sorted(hold_dates - corroborated_days[i])}
                                                    for i in sorted(conditional) if corroborated_days[i] != hold_dates}}
    return by_session, marks, {'counts': total, 'by_issue_path': coverage_by_day}


def quarter_control(raw, receipts):
    work = defaultdict(list)
    with QUARTERS.open(newline='') as stream:
        for row in csv.DictReader(stream):
            if row['status'] == 'exact_price_match':
                work[row['signal_date']].append(row)
    results = []
    for day, rows in sorted(work.items()):
        name = f'IVV_{day}.json'
        priced = fund_prices(raw / name, receipts[name], {row['security_id']: row['ticker_s02'] for row in rows})
        counts = Counter()
        for row in rows:
            value = priced.get(row['security_id'])
            counts['absent' if value is None else 'equal' if value == Decimal(row['cta_primary_price_usd']) else 'different'] += 1
        results.append({'date': day, 'matched_krs_cta': len(rows), 'ivv_equal': counts['equal'],
                        'ivv_different': counts['different'], 'ivv_absent': counts['absent']})
    return results


def audit(raw, cta):
    manifest = json.loads((HERE / 'sources.json').read_text())
    if sha256(QUARTERS.read_bytes()).hexdigest() != manifest['quarterly_anchors_sha256']:
        raise ValueError('Изменился квартальный контроль KRS и CTA')
    with PILOT.open(newline='') as stream:
        dates = [row['trade_date'] for row in csv.DictReader(stream) if SIGNAL <= row['trade_date'] <= EXIT]
    if len(dates) != 24 or dates[:2] != [SIGNAL, ENTRY] or dates[-1] != EXIT:
        raise ValueError('Неверные границы октябрьского окна')
    sessions, unpriced, result = pilot(raw, cta, manifest['fund_reports'], dates)
    controls = quarter_control(raw, manifest['fund_reports'])
    expected_fund_files = ({f'{fund}_{day}.json' for day in dates for fund in ('IVV', 'IWB', 'IJR')}
                           | {f"IVV_{row['date']}.json" for row in controls})
    if len(controls) != 16 or set(manifest['fund_reports']) != expected_fund_files:
        raise ValueError('Изменился состав исходных ответов фондов')
    strict = ROOT / 'research/completion/m06_reserved_release_review/by_month.csv'
    with strict.open(newline='') as stream:
        admitted = list(csv.DictReader(stream))
    if len(admitted) != 48 or any(int(row['strict_execution_cash_paths']) > 0 for row in admitted):
        raise ValueError('Изменилась базовая редакция строгого допуска')
    return {'pilot': result, 'quarterly_controls': {key: sum(row[key] for row in controls) for key in controls[0] if key != 'date'},
            'strict_admitted': 0, 'strict_months': len(admitted), 'model_postings_added': 0}, sessions, unpriced, controls


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--funds', type=Path, required=True)
    parser.add_argument('--cta', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outcome, sessions, marks, quarters = audit(args.funds, args.cta)
    artifacts = {'result.json': json.dumps(outcome, ensure_ascii=False, indent=2) + '\n',
                 'by_session.csv': csv_text(sessions), 'without_cta.csv': csv_text(marks),
                 'by_quarter.csv': csv_text(quarters)}
    for name, content in artifacts.items():
        path = HERE / name
        data = content.encode()
        if args.check:
            if path.read_bytes() != data:
                raise SystemExit(f'Изменился результат {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(outcome, ensure_ascii=False))
