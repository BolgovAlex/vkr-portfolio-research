"""Audit S04 closes with dated, exact-CUSIP SEC/NSCC clearing records."""

import csv
import hashlib
import io
import json
import re
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zipfile import BadZipFile, ZipFile

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research/stages/s04/secondpass'
CACHE = OUT / 'local'
MARKS = ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
OPENS = ROOT / 'research/stage_close/s04_causal/next_open_diagnostics.parquet'
BVL = ROOT / 'research/stages/s04/followup/quote_matches.csv'
EARLY_SESSIONS = ROOT / 'data/long_history/market/sessions.csv'
SEC = 'https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/'
SEC_CATALOG = 'https://www.sec.gov/data/foiadocsfailsdatahtm'
HEADERS = {'User-Agent': 'S04 research archive (historical-data-verification)'}
END = pd.Timestamp('2021-12-31')
TERMINAL_FILES = {
    'cnsp_sec_fails_2005q4.zip': ({'001957505', '78387G103', '00206R102'}, '20051017', '20051130'),
    'cnsfails201310b.zip': ({'24702R101'}, '20131028', '20131031'),
    'cnsfails201605b.zip': ({'19122T109', 'G25839104'}, '20160526', '20160531'),
    'cnsfails201609a.zip': ({'478366107', 'G51502105'}, '20160901', '20160908'),
    'cnsfails201702b.zip': ({'847560109', '29250N105'}, '20170224', '20170228'),
    'cnsfails201703a.zip': ({'847560109', '29250N105'}, '20170301', '20170302'),
}


def archive_name(day):
    return f'cnsfails{day:%Y%m}{"a" if day.day < 16 else "b"}.zip'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def csv_output(path, rows):
    with path.open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def catalog_urls():
    response = requests.get(SEC_CATALOG, timeout=(10, 25), headers=HEADERS)
    response.raise_for_status()
    urls = {}
    for href in re.findall(r'href="([^\"]+\.zip)"', response.text, flags=re.IGNORECASE):
        url = urljoin(response.url, href)
        parsed = urlparse(url)
        if parsed.scheme == 'https' and parsed.hostname == 'www.sec.gov':
            urls[Path(parsed.path).name] = url
    return urls


def read_archive(task):
    name, required_dates, saved, suggested_url = task
    path = CACHE / f's04_secondpass_{name}'
    url = (saved or {}).get('url', suggested_url)
    error = None
    if not path.is_file():
        if saved is not None:
            if saved['status'] == 'unavailable':
                return saved, {}, []
            raise FileNotFoundError(f'Missing source snapshot: {path}')
        try:
            response = requests.get(url, timeout=(10, 25), headers=HEADERS)
            response.raise_for_status()
            with ZipFile(io.BytesIO(response.content)) as archive:
                if not archive.namelist():
                    raise ValueError('Empty ZIP')
            path.write_bytes(response.content)
        except (requests.RequestException, BadZipFile, ValueError, OSError) as exc:
            error = str(exc)
    receipt = {'archive': name, 'url': url, 'status': 'unavailable', 'error': error}
    if not path.is_file():
        return receipt, {}, []
    content = path.read_bytes()
    if saved is not None and sha(content) != saved['sha256']:
        raise ValueError(f'Source changed: {path}')
    receipts, observations = {}, []
    terminal_codes, start, end = TERMINAL_FILES.get(name, (set(), '', ''))
    observed_dates = set()
    with ZipFile(io.BytesIO(content)) as archive:
        for member in archive.namelist():
            rows = csv.reader(io.TextIOWrapper(archive.open(member), encoding='latin-1'), delimiter='|')
            for fields in rows:
                if len(fields) < 6 or not fields[0].isdigit():
                    continue
                day, cusip, symbol, qty, description, price = (f.strip() for f in fields[:6])
                if day in required_dates:
                    observed_dates.add(day)
                if cusip in required_dates.get(day, set()) or (cusip in terminal_codes and start <= day <= end):
                    row = {'settlement_date': day, 'cusip': cusip, 'symbol': symbol,
                           'fail_shares': int(qty), 'description': description, 'price': price,
                           'archive': name, 'member': member}
                    if cusip in required_dates.get(day, set()):
                        key = (day, cusip)
                        if key in receipts:
                            raise ValueError(f'Duplicate settlement key {key}')
                        receipts[key] = row
                    if cusip in terminal_codes and start <= day <= end:
                        observations.append(row)
    receipt.update(status='downloaded', error=None, bytes=len(content), sha256=sha(content),
                   required_dates=sorted(required_dates), observed_dates=sorted(observed_dates))
    return receipt, receipts, observations


def compare_marks(marks, archives, records):
    checks = []
    for row in marks.itertuples(index=False):
        cusip = row.security_id.removeprefix('CUSIP.')
        check = {'signal_date': row.signal_date.date(), 'cusip': cusip, 'symbol': row.source_symbol,
                 'candidate_close_usd': row.close_nominal_candidate_usd, 'sec_settlement_date': '',
                 'sec_symbol': '', 'sec_fail_shares': '', 'sec_previous_close_usd': '',
                 'difference_usd': '', 'archive': '', 'status': 'outside_development'}
        if row.next_scheduled_session <= END:
            day = row.next_scheduled_session.strftime('%Y%m%d')
            name = archive_name(row.next_scheduled_session)
            check.update(sec_settlement_date=day, archive=name)
            sec = records.get((day, cusip))
            if archives[name]['status'] != 'downloaded':
                check['status'] = 'archive_unavailable'
            elif day not in archives[name]['observed_dates']:
                check['status'] = 'no_settlement_date'
            elif sec is None:
                check['status'] = 'no_exact_cusip_row'
            else:
                check.update(sec_symbol=sec['symbol'], sec_fail_shares=sec['fail_shares'])
                if sec['price'] in ('', '.'):
                    check['status'] = 'no_sec_price'
                elif sec['symbol'].endswith('ZZZZ'):
                    check['status'] = 'sec_placeholder_symbol'
                else:
                    difference = Decimal(sec['price']) - Decimal(str(row.close_nominal_candidate_usd))
                    check.update(sec_previous_close_usd=sec['price'], difference_usd=str(difference),
                                 status='within_one_cent' if abs(difference) <= Decimal('.01') else 'price_conflict')
        checks.append(check)
    return checks


def terminal_values(rows):
    observed = {(row['settlement_date'], row['cusip']): row for row in rows}
    jci = observed['20160902', '478366107']
    jci_positions = Decimal(100) * Decimal('.8357')
    jci_fraction = (jci_positions % 1).quantize(Decimal('.001'), rounding=ROUND_HALF_UP)
    jci_rate = Decimal(jci['price']).quantize(Decimal('.0001'), rounding=ROUND_HALF_UP)
    se = [observed[day, '847560109'] for day in ('20170228', '20170301')]
    sessions = pd.read_csv(EARLY_SESSIONS, usecols=['date'])['date']
    window = sessions.loc[sessions.between('2005-10-17', '2005-11-14')]
    following = set(window.iloc[1:].str.replace('-', '', regex=False))
    assert len(following) == 20
    sec_sbc = [row for row in rows if row['cusip'] == '78387G103' and row['settlement_date'] in following]
    se_stock_cash = Decimal('.4') * Decimal('42.67')
    se_derivative_cash = (Decimal('.4') * Decimal('39.113111')).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    return {
        'jci_cil': {'old_cusip': jci['cusip'], 'exchange_session': '2016-09-01',
                    'sec_settlement_date': jci['settlement_date'], 'sec_fail_shares': jci['fail_shares'],
                    'candidate_contract_rate_usd': str(jci_rate), 'new_shares_locked': int(jci_positions),
                    'fraction_rounded': str(jci_fraction), 'gross_cil_candidate_usd': str(jci_rate * jci_fraction),
                    'gross_merger_cash_usd': str(Decimal(100) * Decimal('5.7293')),
                    'gross_merger_cash_and_cil_candidate_usd': str(Decimal(100) * Decimal('5.7293') + jci_rate * jci_fraction),
                    'historical_share_delivery_date': None, 'historical_account_credit_date': None},
        'spectra': {'issuer_last_old_close_on_2017_02_24': '40.68',
                    'later_old_close_records': [row['price'] for row in se],
                    'stock_holder_gross_cash_usd': str(se_stock_cash),
                    'derivative_cash_usd': str(se_derivative_cash),
                    'stock_holder_minus_derivative_usd': str(se_stock_cash - se_derivative_cash),
                    'enb_close_before_merger_sec_ftd_usd': observed['20170227', '29250N105']['price']},
        'att_sbc': {'required_pre_merger_closes': len(following), 'sbc_archive_records_in_settlement_window': len(sec_sbc),
                    'numeric_prices': sum(row['price'] not in ('', '.') for row in sec_sbc)},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--refresh', action='store_true', help='Download missing SEC files and recalculate coverage')
    refresh = parser.parse_args().refresh
    CACHE.mkdir(parents=True, exist_ok=True)
    result_file = OUT / 'result.json'
    saved = {}
    suggested = {}
    if result_file.exists() and not refresh:
        saved = {row['archive']: row for row in json.loads(result_file.read_text(encoding='utf-8'))['archives']}
    else:
        suggested = catalog_urls()
    marks = pd.read_parquet(MARKS)
    marks = marks.loc[marks.nominal_mark_admitted]
    openings = pd.read_parquet(OPENS)
    assert len(marks) == len(openings) == 31672 and marks.signal_date.max() <= END
    assert len(marks) == len(marks[['security_id', 'signal_date']].drop_duplicates())
    assert marks.security_id.str.fullmatch(r'CUSIP\.[A-Z0-9]{9}').all()
    assert not openings.filled.any()
    tasks = defaultdict(lambda: defaultdict(set))
    for row in marks.loc[marks.next_scheduled_session <= END].itertuples(index=False):
        day = row.next_scheduled_session
        tasks[archive_name(day)][day.strftime('%Y%m%d')].add(row.security_id.removeprefix('CUSIP.'))
    for name in TERMINAL_FILES:
        tasks[name]
    archives, records, terminal = {}, {}, []
    ordered = [(name, dates, saved.get(name), suggested.get(name, SEC + name)) for name, dates in sorted(tasks.items())]
    with ThreadPoolExecutor(max_workers=3) as executor:
        for receipt, exact, observations in executor.map(read_archive, ordered):
            archives[receipt['archive']] = receipt
            records.update(exact)
            terminal.extend(observations)
    checks = compare_marks(marks, archives, records)
    values = terminal_values(terminal)
    monthly = defaultdict(Counter)
    for row in checks:
        monthly[row['signal_date']].update([row['status']])
    counts = dict(sorted(Counter(row['status'] for row in checks).items()))
    with BVL.open(encoding='utf-8', newline='') as file:
        bvl = {(row['signal_date'], row['security_id'].removeprefix('CUSIP.')) for row in csv.DictReader(file)
               if row['reconciled_open_to_cent'] == 'True'}
    both = Counter(str(row['signal_date']) for row in checks if row['status'] == 'within_one_cent'
                   and (str(row['signal_date']), row['cusip']) in bvl)
    monthly_rows = [{'signal_date': day, 'total': sum(status.values()),
                     **{key: status[key] for key in counts}} for day, status in sorted(monthly.items())]
    outputs = {'monthly_coverage.csv': monthly_rows,
               'mark_coverage.csv': checks,
               'terminal_observations.csv': terminal}
    for name, rows in outputs.items():
        csv_output(OUT / name, rows)
    result = {'conditional_marks': len(marks), 'strict_openings_before_and_after': 0,
              'archives': list(archives.values()), 'mark_comparison': counts, 'terminal_values': values,
              'sec_close_and_bvl_open_matches_by_signal': dict(sorted(both.items())),
              'matches_unique_issues': len({row['cusip'] for row in checks if row['status'] == 'within_one_cent'}),
              'matches_unique_signals': len({row['signal_date'] for row in checks if row['status'] == 'within_one_cent'}),
              'inputs': {path.relative_to(ROOT).as_posix(): sha(path.read_bytes())
                         for path in (MARKS, OPENS, BVL, EARLY_SESSIONS, OUT / 'protocol.json')},
              'outputs': {name: sha((OUT / name).read_bytes()) for name in outputs}}
    result_file.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('mark_comparison', 'terminal_values')}, indent=2))


if __name__ == '__main__':
    main()
