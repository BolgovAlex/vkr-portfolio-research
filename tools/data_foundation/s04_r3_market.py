"""Capture and recheck the two dated S04 market evidence cases."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation.sources_cta_summary import INDEX, get


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s04/evidence_r3/market'
XEL_URL = ('https://investors.xcelenergy.com/feed/StockQuote.svc/GetStockQuoteHistoricalList?'
           'exchange=XNAS&symbol=XEL&startDate=2018-06-07&endDate=2018-06-11&pageSize=5')
XEL_ID = 'CUSIP.98389B100'
VNO_ID = 'CUSIP.929042109'
UE_ID = 'CUSIP.91704F104'
XEL_DAY = '2018-06-08'
EX_DAY = '2015-01-16'
CTA_KEYS = {'2015-01-15': {('VNO', ''), ('VNOw', ''), ('UEw', '')},
            EX_DAY: {('VNO', ''), ('VNO', 'XD'), ('UE', '')},
            XEL_DAY: {('XEL', '')}}
FIELDS = ['date', 'security_id', 'symbol', 'nominal_close_usd', 'evidence_url', 'fresh', 'volume',
          'listing_mic', 'source', 'source_symbol', 'source_suffix', 'source_line']


def digest(body):
    return hashlib.sha256(body).hexdigest()


def freeze_cta(day):
    stem = day.replace('-', '')
    body, receipt = get(f'{INDEX}CTA.Summary.EODSUM.{stem}.csv')
    source = io.BytesIO(body)
    banner, header = source.readline(), source.readline()
    expected_date = date.fromisoformat(day)
    normalized = ' '.join(banner.decode('ascii').split()).replace(' 0', ' ')
    assert f'{expected_date:%b} {expected_date.day} ' in normalized and str(expected_date.year) in normalized
    fields = next(csv.reader([header.decode('ascii')]))
    assert fields[5:8] == ['Symbol', 'Suffix', 'PartId']
    selected = [banner, header]
    original_lines = []
    for number, line in enumerate(source, start=3):
        parts = line.split(b',', 8)
        if len(parts) < 8 or parts[0] != b'Equity' or parts[1] not in (b'Con_EOD', b'Part_EOD'):
            continue
        key = tuple(parts[place].decode('ascii').strip() for place in (5, 6))
        if key in CTA_KEYS[day]:
            selected.append(line)
            original_lines.append(number)
    subset = b''.join(selected)
    name = f'cta_{stem}.csv'
    (OUT / name).write_bytes(subset)
    return {**receipt, 'filename': name, 'retained_sha256': digest(subset),
            'keys': sorted(CTA_KEYS[day]), 'retained_original_lines': original_lines}


def freeze_sources():
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        issuer_result = pool.submit(get, XEL_URL)
        cta = dict(zip(CTA_KEYS, pool.map(freeze_cta, CTA_KEYS), strict=True))
        issuer_body, issuer_receipt = issuer_result.result()
    (OUT / 'xel_issuer_history.json').write_bytes(issuer_body)
    sources = {'issuer': {**issuer_receipt, 'filename': 'xel_issuer_history.json'}, 'cta': cta}
    (OUT / 'receipts.json').write_text(json.dumps(sources, indent=2) + '\n', encoding='utf-8')
    return sources


def read_cta(receipt):
    subset = (OUT / receipt['filename']).read_bytes()
    assert digest(subset) == receipt['retained_sha256']
    rows = csv.DictReader(io.StringIO(subset.decode('ascii').split('\n', 1)[1]))
    return list(zip(receipt['retained_original_lines'], rows, strict=True))


def exact_cta(rows, symbol, suffix, message, participant=None):
    matches = [(line, row) for line, row in rows
               if (row['Symbol'].strip(), row['Suffix'].strip(), row['MsgType']) == (symbol, suffix, message)
               and (participant is None or row['PartId'] == participant)]
    assert matches, (symbol, suffix, message, participant)
    return max(matches, key=lambda item: (item[1]['OutputTime'], int(item[1]['SeqNum']), item[0]))


def market_row(day, security_id, symbol, close, url, volume, mic, source, suffix='', line=''):
    assert Decimal(close) > 0 and int(volume) > 0
    return dict(zip(FIELDS, [day, security_id, symbol, close, url, 'true', str(volume), mic, source,
                             symbol, suffix, str(line)], strict=True))


def market_rows(sources):
    issuer = sources['issuer']
    issuer_payload = (OUT / issuer['filename']).read_bytes()
    assert digest(issuer_payload) == issuer['sha256'] and issuer['url'] == XEL_URL
    history = json.loads(issuer_payload)['GetStockQuoteHistoricalListResult']
    exact_dates = {datetime.strptime(row['HistoricalDate'].split()[0], '%m/%d/%Y').date().isoformat(): row
                   for row in history}
    assert len(exact_dates) == len(history) == 3
    xel_day = exact_dates[XEL_DAY]
    assert Decimal(str(xel_day['Last'])) == Decimal('42.69') and xel_day['Volume'] == 2526835
    assert xel_day['Low'] <= min(xel_day['Open'], xel_day['Last']) <= max(xel_day['Open'], xel_day['Last']) <= xel_day['High']
    assert exact_dates['2018-06-07']['Last'] == 42.72 and exact_dates['2018-06-11']['Last'] == 42.13
    assert read_cta(sources['cta'][XEL_DAY]) == []
    rows = [market_row(XEL_DAY, XEL_ID, 'XEL', str(xel_day['Last']), issuer['url'], xel_day['Volume'],
                       'XNAS', 'issuer_historical_stock_quote')]
    for day, symbol, sec_id, suffix, close, volume in [
        ('2015-01-15', 'VNO', VNO_ID, '', '126.0000', '1468121'),
        (EX_DAY, 'VNO', VNO_ID, 'XD', '114.2700', '1430879'),
        (EX_DAY, 'UE', UE_ID, '', '23.9800', '5379635'),
    ]:
        receipt = sources['cta'][day]
        cta = read_cta(receipt)
        line, consolidated = exact_cta(cta, symbol, suffix, 'Con_EOD')
        _, nyse = exact_cta(cta, symbol, suffix, 'Part_EOD', 'NYSE')
        assert consolidated['Network'] == nyse['Network'] == 'A'
        assert consolidated['PrClsDate'].strip() == nyse['PrClsDate'].strip() == ''
        assert consolidated['LastPrice'].strip('_') == nyse['LastPrice'].strip('_') == close
        assert consolidated['TotVolume'] == volume and int(nyse['TotVolume']) > 0
        rows.append(market_row(day, sec_id, symbol, close, receipt['url'], volume, 'XNYS',
                               'cta_tape_a_consolidated_and_nyse_participant_close', suffix, line))
    return rows


def verify_distribution(rows):
    terms = json.loads((OUT / 'vno_ue_distribution.json').read_bytes())
    accrual = terms['accrual_and_market_valuation']
    assert terms['ex_date'] == terms['child_first_regular_way_date'] == accrual['verified_market_date'] == EX_DAY
    assert terms['parent_security_id'] == VNO_ID and terms['child_security_id'] == UE_ID
    closes = {row['security_id']: Decimal(row['nominal_close_usd']) for row in rows if row['date'] == EX_DAY}
    parent = Decimal(accrual['parent_units'])
    child = Decimal(accrual['child_whole_units'])
    fractional = Decimal(accrual['child_fractional_units_considered_for_cil'])
    assert parent == 29 and parent * Decimal(terms['child_quantity_per_parent_share']) == child + fractional
    assert closes[VNO_ID] == Decimal(accrual['parent_close_usd'])
    assert closes[UE_ID] == Decimal(accrual['child_close_usd'])
    parent_mark = parent * closes[VNO_ID]
    child_mark = child * closes[UE_ID]
    fractional_mark = fractional * closes[UE_ID]
    assert parent_mark == Decimal(accrual['parent_position_value_usd'])
    assert child_mark == Decimal(accrual['child_whole_position_value_usd'])
    assert fractional_mark == Decimal(accrual['fractional_right_close_reference_usd'])
    assert parent_mark + child_mark + fractional_mark == Decimal(accrual['indicative_bundle_value_usd'])
    cil = terms['cash_in_lieu']
    assert cil['right_verified'] is True and cil['strict_cash_replay_may_advance'] is False
    assert all(cil[field] is None for field in ('net_usd_per_whole_share_equivalent', 'net_usd_for_held_fraction',
                                                'agent_execution_date', 'pay_date', 'broker_credit_date'))


def check_replay():
    replay_path = ROOT / 'research/stages/s04/cash_continuity/replay.json'
    base = json.loads(replay_path.read_bytes())
    assert base['reserved_outcomes_read'] is False
    stops = [row['unknown'] for row in base['runs'] if row['unknown']]
    missing_bars = [(row['day'], row['key']) for row in stops if row['reason'] == 'invalid_or_missing_archive_bar']
    distributions = [(row['day'], row['key'], Decimal(row['held_units'])) for row in stops
                     if row['reason'] == 'unresolved_basis_distribution_or_multiple_actions']
    assert missing_bars == [(XEL_DAY, XEL_ID)] * 4
    assert distributions == [(EX_DAY, VNO_ID, Decimal('29'))] * 2

    bars = pd.read_parquet(ROOT / 'data/release_v1/prices/daily_panel.parquet',
                           columns=['date', 'open_provider', 'high_provider', 'low_provider', 'close_provider', 'volume'],
                           filters=[('source_symbol', '=', 'XEL'), ('date', '>=', '2018-06-07'), ('date', '<=', XEL_DAY)])
    before, zero_volume = [bars.loc[bars.date.eq(day)].iloc[0] for day in ('2018-06-07', XEL_DAY)]
    assert len(bars) == 2 and zero_volume.volume == 0
    assert before.close_provider == zero_volume.close_provider == zero_volume.open_provider
    assert zero_volume.close_provider == zero_volume.high_provider == zero_volume.low_provider

    paths = pd.read_parquet(ROOT / 'research/data_foundation/s04/development_daily_paths.parquet',
                            filters=[('security_id', '=', XEL_ID), ('date', '=', pd.Timestamp(XEL_DAY))])
    assert len(paths) == 1 and paths.nominal_close_candidate_usd.isna().all()
    assert not paths.cash_failure.any() and not paths.basis_failure.any()
    assert paths.share_factor_from_anchor.eq(1).all()


def write_or_verify_csv(name, rows, refresh):
    path = OUT / name
    if refresh:
        with path.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
    with path.open(newline='', encoding='utf-8') as stream:
        assert list(csv.DictReader(stream)) == rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Download evidence from issuer and CTA')
    args = parser.parse_args()
    sources = freeze_sources() if args.refresh else json.loads((OUT / 'receipts.json').read_bytes())
    rows = market_rows(sources)
    verify_distribution(rows)
    check_replay()
    write_or_verify_csv('verified_daily_marks.csv', rows, args.refresh)
    write_or_verify_csv('xel_mark_overlay.csv', [rows[0]], args.refresh)
    print('Verified market marks:', [(r['date'], r['security_id'], r['nominal_close_usd']) for r in rows])
    print('Matched 4 XEL price stops and 2 VNO distribution stops; no CIL payment is inferred.')


if __name__ == '__main__':
    main()
