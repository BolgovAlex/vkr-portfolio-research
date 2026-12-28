"""Verify the S04 audit against the source archives and fixed reference calculations."""

import csv
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'research/stages/s04/secondpass'
WORK = REPORT / 'local'


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(file):
    with file.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def main():
    result = json.loads((REPORT / 'result.json').read_text(encoding='utf-8'))
    coverage = read_rows(REPORT / 'mark_coverage.csv')
    grouped = read_rows(REPORT / 'monthly_coverage.csv')
    terminal = read_rows(REPORT / 'terminal_observations.csv')
    assert len(coverage) == 31672 == sum(int(row['total']) for row in grouped)
    assert Counter(row['status'] for row in coverage) == result['mark_comparison']
    c = pd.DataFrame(coverage).query('status == "within_one_cent"')
    c['security_id'] = 'CUSIP.' + c['cusip']
    bvl = pd.read_csv(ROOT / 'research/stages/s04/followup/quote_matches.csv').query('reconciled_open_to_cent')
    common = c.merge(bvl, on=['signal_date', 'security_id'], validate='one_to_one')
    assert common.groupby('signal_date').size().to_dict() == result['sec_close_and_bvl_open_matches_by_signal']
    no_admission = pd.read_parquet(ROOT / 'research/stage_close/s04_causal/next_open_diagnostics.parquet')
    assert len(no_admission) == len(coverage) and not no_admission['filled'].any()
    assert all(row['signal_date'] <= '2021-12-31' and row['sec_settlement_date'] <= '20211231' for row in coverage)
    assert all(checksum(ROOT / path) == expected for path, expected in result['inputs'].items())
    assert all(checksum(REPORT / path) == expected for path, expected in result['outputs'].items())

    exact_raw_rows = 0
    covered_dates = set()
    raw_terminal_rows = 0
    for archive in result['archives']:
        filename = archive['archive']
        if archive['status'] != 'downloaded':
            continue
        raw_path = WORK / f's04_secondpass_{filename}'
        assert checksum(raw_path) == archive['sha256']
        measured = {(row['sec_settlement_date'], row['cusip']): row for row in coverage
                    if row['archive'] == filename and row['sec_previous_close_usd']}
        terminal_measured = {(row['settlement_date'], row['cusip']): row for row in terminal if row['archive'] == filename}
        with ZipFile(raw_path) as raw:
            for member in raw.namelist():
                for line in raw.read(member).decode('latin-1').splitlines():
                    cells = [cell.strip() for cell in line.split('|')]
                    key = tuple(cells[:2])
                    if key in terminal_measured:
                        terminal_row = terminal_measured.pop(key)
                        assert cells[2:6] == [terminal_row[name] for name in ('symbol', 'fail_shares', 'description', 'price')]
                        assert terminal_row['member'] == member
                        raw_terminal_rows += 1
                    if key not in measured:
                        continue
                    reported = measured.pop(key)
                    assert cells[2] == reported['sec_symbol']
                    assert int(cells[3]) == int(reported['sec_fail_shares'])
                    price = Decimal(cells[5])
                    assert price == Decimal(reported['sec_previous_close_usd'])
                    difference = price - Decimal(reported['candidate_close_usd'])
                    assert difference == Decimal(reported['difference_usd'])
                    assert (abs(difference) <= Decimal('0.01')) == (reported['status'] == 'within_one_cent')
                    exact_raw_rows += 1
                    covered_dates.add(key[0])
        assert not measured and not terminal_measured

    keys = {(row['settlement_date'], row['cusip']): row for row in terminal}
    assert len(terminal) == len(keys)
    assert keys['20160902', '478366107']['price'] == '45.04'
    assert keys['20160906', 'G51502105']['symbol'] == 'JCIZZZZ'
    assert keys['20160531', 'G25839104']['symbol'] == 'CCEZZZZ'
    assert keys['20160531', 'G25839104']['price'] == '1.00'
    assert keys['20170228', '847560109']['price'] == keys['20170301', '847560109']['price'] == '40.68'
    assert keys['20170227', '29250N105']['price'] == '41.34'
    jci = result['terminal_values']['jci_cil']
    assert int(jci['new_shares_locked']) == 83
    assert jci['gross_cil_candidate_usd'] == '25.6728000'
    assert Decimal(jci['gross_merger_cash_and_cil_candidate_usd']) == Decimal(5986028) / 10000
    assert jci['historical_account_credit_date'] is None and jci['historical_share_delivery_date'] is None
    spectra = result['terminal_values']['spectra']
    assert Decimal(spectra['stock_holder_minus_derivative_usd']) == Decimal(1418) / 1000
    assert result['terminal_values']['att_sbc'] == {'required_pre_merger_closes': 20,
                                                    'sbc_archive_records_in_settlement_window': 13,
                                                    'numeric_prices': 0}
    receipt = {'status': 'PASS', 'coverage_rows': len(coverage), 'raw_price_rows_checked': exact_raw_rows,
               'settlement_sessions_with_prices_checked': len(covered_dates), 'terminal_assertions': 12,
               'raw_terminal_rows_checked': raw_terminal_rows,
               'sec_and_bvl_keys_checked': len(common),
               'strict_openings_added': 0, 'reserved_evaluation_outcomes_used': False}
    (REPORT / 'verification.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
