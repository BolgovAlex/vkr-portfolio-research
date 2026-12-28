"""Extend the fixed 2020 S09 replay with public intramonth volume and halt evidence."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
import csv
import io
import subprocess
from unittest.mock import patch

import pandas as pd

from tools.s09 import intramonth_guard as original
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s09/intramonth_guard_finra'
PROTOCOL = OUT / 'protocol.json'
CACHE = ROOT / '.research_work/s09_intramonth_guard_finra'
MATCHES = OUT / 'matches.csv.gz'
RECEIPT = OUT / 'source_receipt.json'
FINRA = 'https://cdn.finra.org/equity/regsho/daily'
LULD = 'https://ftp.nyse.com/NYSEGroupLULDCircuitBreakers'


def download(day, kind, offline):
    compact = day.strftime('%Y%m%d')
    label = 'NYSEGroupLULDCircuitBreakers'
    url = (f'{FINRA}/CNMSshvol{compact}.txt' if kind == 'volume' else
           f'{LULD}/{label}{compact[:4]}/{label}{compact[:6]}/{label}{compact}.xls')
    file = CACHE / f'{kind}-{day}.bin'
    if not file.exists() and not offline:
        request = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '1',
                                  '--max-time', '15', url], capture_output=True, check=False)
        if request.returncode == 0:
            file.write_bytes(request.stdout)
    raw = file.read_bytes() if file.exists() else None
    return raw, {'date': str(day), 'kind': kind, 'url': url, 'available': raw is not None,
                 'bytes': len(raw) if raw else 0, 'sha256': sha256(raw).hexdigest() if raw else None}


def volume_rows(raw, date_key):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), delimiter='|')
    assert {'Date', 'Symbol', 'TotalVolume', 'Market'} <= set(reader.fieldnames)
    volume = {}
    for row in reader:
        if len(row['Date']) != 8:
            continue
        assert row['Date'] == date_key
        symbol = row['Symbol'].strip()
        assert symbol not in volume
        volume[symbol] = (int(row['TotalVolume']), row['Market'])
    assert volume
    return volume


def halt_rows(raw, day, close):
    import xlrd

    sheet = xlrd.open_workbook(file_contents=raw).sheet_by_index(0)
    halted = set()
    for index in range(sheet.nrows):
        row = sheet.row_values(index)
        if not row or not isinstance(row[0], str) or '/' not in row[0]:
            continue
        assert datetime.strptime(row[0].strip(), '%m/%d/%Y').date() == day
        start = pd.to_datetime(f'{day} {str(row[4]).strip()}', format='mixed', errors='coerce')
        resume = pd.to_datetime(f'{day} {str(row[5]).strip()}', format='mixed', errors='coerce')
        if pd.isna(start) or (start <= close and (pd.isna(resume) or resume <= start or close < resume)):
            halted.add(str(row[2]).strip())
    return halted


def sources(inputs, settings, offline):
    CACHE.mkdir(parents=True, exist_ok=True)
    marks, _, signals, clocks, *_ = inputs
    window, = settings['windows']
    start = date.fromisoformat(window['first_session'])
    end = date.fromisoformat(window['last_session'])
    sessions = [day for day in clocks if start < day <= end]
    calendar_fills = {frame.next_scheduled_session.iloc[0].date() for day, frame in signals.items() if start <= day < end}
    dates = [day for day in sessions if day not in calendar_fills]
    pd_marks = marks.loc[pd.IndexSlice[pd.Timestamp(dates[0]):pd.Timestamp(dates[-1]), :], :].reset_index()
    pd_marks = pd_marks.loc[pd_marks.date.isin(pd.to_datetime(dates)) & pd_marks[original.baseline.joint.MARK].gt(0)]
    anchors = pd.concat(signals.values(), ignore_index=True)[['signal_date', 'security_id', 'source_symbol']]
    candidates = pd_marks[['date', 'signal_date', 'security_id']].merge(
        anchors, how='left', on=['signal_date', 'security_id'], validate='many_to_one')
    candidates = candidates.loc[candidates.source_symbol.notna() &
                                ~candidates.duplicated(['date', 'source_symbol'], keep=False)]
    assert not candidates.duplicated(['date', 'security_id']).any()

    with ThreadPoolExecutor(max_workers=12) as pool:
        tasks = {(day, kind): pool.submit(download, day, kind, offline)
                 for day in sessions for kind in ('volume', 'halt')}
        files = {key: task.result() for key, task in tasks.items()}
    records, coverage = [], []
    groups = {day.date(): frame for day, frame in candidates.groupby('date')}
    for day in sessions:
        volume, vol_meta = files[day, 'volume']
        luld, luld_meta = files[day, 'halt']
        coverage.append({'date': str(day), 'calendar_fill': day in calendar_fills,
                         'volume_report': vol_meta['available'], 'halt_report': luld_meta['available']})
        if day in calendar_fills or volume is None or luld is None:
            continue
        timely = volume_rows(volume, day.strftime('%Y%m%d'))
        close = clocks[day].tz_convert('America/New_York').tz_localize(None)
        halted = halt_rows(luld, day, close)
        for row in groups[day].itertuples(index=False):
            total, reported_at = timely.get(row.source_symbol, (0, ''))
            if total > 0 or row.source_symbol in halted:
                records.append({'date': day, 'anchor_date': row.signal_date.date(), 'security_id': row.security_id,
                                'source_symbol': row.source_symbol, 'finra_regular_total_volume': total,
                                'finra_reporting_venues': reported_at, 'luld_at_close': row.source_symbol in halted})
    field_order = ['date', 'anchor_date', 'security_id', 'source_symbol', 'finra_regular_total_volume',
                   'finra_reporting_venues', 'luld_at_close']
    result = pd.DataFrame(records, columns=field_order).sort_values(['date', 'security_id'])
    assert len(result) > 0
    result.to_csv(MATCHES, index=False, lineterminator='\n', compression={'method': 'gzip', 'mtime': 0})
    save_json(RECEIPT, {'protocol': file_info(PROTOCOL), 'code': file_info(Path(__file__)), 'matches': file_info(MATCHES),
                        'candidate_date_security_keys': len(candidates), 'positive_volume_keys': int(result.finra_regular_total_volume.gt(0).sum()),
                        'halt_keys': int(result.luld_at_close.sum()), 'coverage': coverage,
                        'files': [receipt for _, receipt in files.values()]})


def extended_inputs(inputs, witnesses):
    receipt = load_json(RECEIPT)
    assert receipt['matches'] == file_info(MATCHES) and receipt['protocol'] == file_info(PROTOCOL)
    marks = pd.read_csv(MATCHES, parse_dates=['date', 'anchor_date'])
    assert not marks.duplicated(['date', 'security_id']).any()
    assert marks.anchor_date.lt(marks.date).all() and marks.date.dt.year.eq(2020).all()
    receipts = [*witnesses, MATCHES, RECEIPT, original.PROTOCOL, original.OUT / 'summary.csv']
    volume = {(row.date.date(), row.security_id) for row in marks.itertuples(index=False)
              if row.finra_regular_total_volume > 0}
    halts = {(row.date.date(), row.security_id) for row in marks.itertuples(index=False) if row.luld_at_close}
    return (*inputs[:6], inputs[6] | halts, inputs[7] | volume, *inputs[8:]), receipts


def check_calendars():
    columns = ['method', 'date', 'nav_usd', 'settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd',
               'marked_positions_usd', 'position_count', 'receivable_count']
    raw = pd.read_csv(original.OUT / 'daily.csv', dtype=str)
    finra = pd.read_csv(OUT / 'daily.csv', dtype=str)
    pd.testing.assert_frame_equal(raw.query('window == "2020" and monitoring == "calendar"')[columns].reset_index(drop=True),
                                  finra.query('monitoring == "calendar"')[columns].reset_index(drop=True))
    raw = pd.read_csv(original.OUT / 'orders.csv', dtype=str)
    finra = pd.read_csv(OUT / 'orders.csv', dtype=str)
    pd.testing.assert_frame_equal(raw.query('window == "2020" and monitoring == "calendar"').reset_index(drop=True),
                                  finra.query('monitoring == "calendar"').reset_index(drop=True))
    print('Calendar NAV and all order outcomes match the original experiment', flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--collect', action='store_true', help='Fetch and match public inputs before replay')
    parser.add_argument('--offline', action='store_true', help='Recompile matched receipts from saved original files')
    parser.add_argument('--check', action='store_true', help='Re-run against saved pilot artifacts')
    options = parser.parse_args()
    amendment = load_json(PROTOCOL)
    base = load_json(ROOT / amendment['base_protocol'])
    settings = {**base, **amendment}
    inputs, witnesses = original.nominal_inputs()
    if options.collect or options.offline:
        sources(inputs, settings, options.offline)
    patched = extended_inputs(inputs, witnesses)
    with patch.object(original, 'nominal_inputs', return_value=patched), patch.object(original, 'OUT', OUT), \
            patch.object(original, 'PROTOCOL', PROTOCOL):
        original.run(settings, options.check, datetime.now(timezone.utc).isoformat())
    check_calendars()


if __name__ == '__main__':
    main()
