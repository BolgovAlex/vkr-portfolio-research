"""Воспроизвести аудит A19 по закрепленным источникам без торговых прогонов."""

import argparse
import base64
import csv
import hashlib
import importlib.util
import io
import json
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zipfile import ZipFile

import pyarrow.parquet as pq
from pypdf import PdfReader

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2]
PRIVATE = Path(__file__).resolve().parents[4] / 'private'
MANIFEST_SHA = '52a220ed0bbf1d6d9e8d1735a625e24b0c4c4ea0f6a877663f9ed3911d6a9dea'
CORE_SHA = '965aeb43e47f0bf3a682f8f0637bf80bb4e40fcf2a2596608e3681bbc46cdcdb'
ARCHIVE_JSON = 'research/algorithm_growth/round6/nasdaq_exit_volume/sources.json'
ARCHIVE_ZIP = 'research/algorithm_growth/round6/nasdaq_exit_volume/VKR_S09_NASDAQ_CROSSSTATS_52_SOURCES_2026-11-29.zip'
TRANSITIONS = 'research/mop_dynamic_policy/transfer_identity_events_2019/result.json'
A20 = 'a20_snapshot/research/mop_dynamic_policy/a20_r14b/'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(path, expected):
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError(f'не совпал SHA-256: {path}')
    return raw


def read_csv(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding='utf-8-sig'), newline='')))


def load_inputs(base, private):
    manifest = json.loads(checked(HERE / 'inputs.json', MANIFEST_SHA))
    revisions = (manifest['base_revision'], manifest['hq_revision'], manifest['a20_revision'])
    if revisions != ('f434111fe22c259a61ba0f2f3e01042a452af96c',
                     '78e5de4f44c82cf5c8ff9593cb0a8e5240b2eaf0',
                     'e2f262eb06950716b1ba16e46884025a7a41e7ff'):
        raise ValueError('подменены ревизии')
    for path, digest in manifest['base'].items():
        checked(base / path, digest)
    for path, digest in manifest['private'].items():
        checked(private / path, digest)
    checked(HERE / 'a20_core.py', CORE_SHA)
    spec = importlib.util.spec_from_file_location('a19_core', HERE / 'a20_core.py')
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    return manifest, core


def load_queue(base, private, core):
    rows = read_csv(private / 'inputs/terra_a_2019.csv')
    if len(rows) != 218 or len({(r['signal'], r['security_id']) for r in rows}) != 218:
        raise ValueError('неверная очередь')
    sessions = read_csv(base / 'data/release_v1/market_inputs/sessions.csv')
    days = [r['session_date'] for r in sessions]
    if days != sorted(set(days)):
        raise ValueError('неверный календарь')
    lookup = {d: i for i, d in enumerate(days)}
    lagdays, ids = {r['lag'] for r in rows}, {r['security_id'] for r in rows}
    if len(lagdays) != 12 or len(ids) != 46:
        raise ValueError('неверное покрытие очереди')
    for r in rows:
        i = lookup[r['signal']]
        if (i == 0 or i + 1 == len(days) or days[i - 1] != r['lag']
                or days[i + 1] != r['execution']
                or core.time(sessions[i]['monthly_signal_at_utc']) != core.time(r['signal_at_utc'])
                or not r['lag'] < r['signal'] < r['execution'] < '2022-01-01'):
            raise ValueError('будущая или несопоставимая сессия')
    marks = {}
    columns = ['signal_date', 'security_id', 'source_symbol', 'nominal_mark_admitted']
    for batch in pq.ParquetFile(base / core.MARKS).iter_batches(columns=columns):
        for r in batch.to_pylist():
            if r['security_id'] not in ids or not r['nominal_mark_admitted'] or not r['source_symbol']:
                continue
            key = (r['signal_date'].date().isoformat(), r['security_id'])
            if key in marks:
                raise ValueError('неоднозначный якорь')
            marks[key] = r['source_symbol']
    paths = {}
    columns = ['signal_date', 'date', 'security_id', 'basis_failure']
    for batch in pq.ParquetFile(base / core.PATHS).iter_batches(columns=columns):
        for r in batch.to_pylist():
            day, signal = r['date'].date().isoformat(), r['signal_date'].date().isoformat()
            key = (day, r['security_id'])
            if r['security_id'] not in ids or day not in lagdays or signal >= day:
                continue
            if key not in paths or signal > paths[key]['anchor']:
                paths[key] = {'anchor': signal, 'basis_failure': r['basis_failure']}
    for r in rows:
        path = paths.get((r['lag'], r['security_id']))
        r['earlier_symbol'] = marks.get((path['anchor'], r['security_id']), '') if path and not path['basis_failure'] else ''
        r['signal_symbol'] = marks.get((r['signal'], r['security_id']), '')
        r['planned_session'] = r['execution']
    return rows


def reports(private, core):
    all_records = []
    for name in ('receipts.json', 'receipts_signal_controls.json'):
        all_records.extend(json.loads((private / 'crossstats' / name).read_bytes()))
    result = {}
    for r in all_records:
        day, filename = r['day'], r['filename']
        ftp, http = r['ftp'], r['https']
        raw = (private / 'crossstats' / filename).read_bytes()
        ftp_raw = (private / 'crossstats_ftp' / filename).read_bytes()
        if (day in result or filename != 'CrossStats' + day.replace('-', '') + '.txt'
                or raw != ftp_raw or len(raw) != ftp['bytes'] or len(raw) != http['bytes']
                or sha(raw) != ftp['sha256'] or sha(raw) != http['sha256']
                or not ftp['response'].startswith('226') or http['status'] != 200
                or ftp['mdtm_before'] != ftp['mdtm_after']):
            raise ValueError(f'источники FTP и HTTPS расходятся: {day}')
        stamp = datetime.strptime(ftp['mdtm_after'], '213 %Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
        headers = {key.lower(): value for key, value in http['headers']}
        if parsedate_to_datetime(headers['last-modified']).astimezone(timezone.utc) != stamp:
            raise ValueError(f'MDTM и Last-Modified расходятся: {day}')
        entries, stats = core.cross_report(raw, day)
        result[day] = {'receipt': r, 'entries': entries, 'stats': stats,
                       'ftp_mdtm_utc': core.iso(stamp), 'sha256': sha(raw)}
    if len(result) != 14:
        raise ValueError('неполный набор lag и сигнальных отчетов')
    return result


def archive_reports(base, wanted, core):
    records = json.loads((base / ARCHIVE_JSON).read_bytes())
    chosen = {}
    with ZipFile(base / ARCHIVE_ZIP) as archive:
        for day in sorted(wanted):
            matches = [r for r in records if r['date'] == day]
            if len(matches) != 1:
                raise ValueError(f'нет единственного архивного исполнения: {day}')
            r = matches[0]
            raw = archive.read(r['file'])
            if len(raw) != r['bytes'] or sha(raw) != r['sha256']:
                raise ValueError(f'не совпал архивный файл: {day}')
            entries, stats = core.cross_report(raw, day)
            chosen[day] = {'record': r, 'entries': entries, 'stats': stats}
    return records, chosen


def source_evidence(private, core):
    root = private / 'source_checks'
    current = (root / 'nasdaq_cross_fact_2012.pdf').read_bytes()
    archived = (root / 'tplus1_wayback_2013.pdf').read_bytes()
    cdx = json.loads((root / 'tplus1_cdx_2013.json').read_bytes())
    digest = base64.b32encode(hashlib.sha1(current).digest()).decode()
    if (current != archived or len(cdx) < 2 or cdx[1][0] != '20130117153857'
            or cdx[1][2] != '200' or cdx[1][3] != digest):
        raise ValueError('не совпала архивная версия инструкции Nasdaq')
    pdf = PdfReader(io.BytesIO(current))
    text = ' '.join(pdf.pages[3].extract_text().split()).lower()
    if 'share volume' not in text or 'closing cross' not in text or 't+1 basis' not in text:
        raise ValueError('не подтверждена формулировка T+1')
    usaa = PdfReader(root / 'usaa_20190930.pdf')
    if 'As of September 30, 2019' not in usaa.pages[0].extract_text():
        raise ValueError('неверная дата отчета USAA')
    hints = [
        ('CUSIP.023608102', 'AEE', 1), ('CUSIP.30034W106', 'EVRG', 7),
        ('CUSIP.001055102', 'AFL', 1), ('CUSIP.744573106', 'PEG', 14),
        ('CUSIP.049560105', 'ATO', 2), ('CUSIP.302130109', 'EXPD', 7),
        ('CUSIP.609207105', 'MDLZ', 12),
    ]
    for sid, ticker, page in hints:
        lines = usaa.pages[page - 1].extract_text().splitlines()
        if not any(sid.split('.')[1] in line and ticker in line.split() for line in lines):
            raise ValueError(f'не найдена строка USAA: {sid}')
    issuer = ' '.join(PdfReader(root / 'expd_8k_20200520.pdf').pages[0].extract_text().replace('\xa0', ' ').split())
    if not all(term in issuer for term in ('May 20, 2020', 'EXPD', 'Common Stock', 'NASDAQ Global Select Market')):
        raise ValueError('не найдена запись эмитента EXPD')
    if json.loads((root / 'wayback_cdx_20201127.json').read_bytes()) != []:
        raise ValueError('изменился ответ CDX')
    if json.loads((root / 'wayback_availability_20201127.json').read_bytes())['archived_snapshots'] != {}:
        raise ValueError('изменился ответ availability')
    if json.loads((root / 'arquivo_20201127.json').read_bytes())['estimated_nr_results'] != 0:
        raise ValueError('изменился ответ Arquivo')
    evidence = [{'target_security_id': sid, 'observed_security_id': sid, 'observed_symbol': ticker, 'observed_date': '2019-09-30',
                 'source': 'USAA fund holdings', 'page': page, 'class': 'not_indicated',
                 'historical_publication': 'unknown', 'role': 'earlier_hint_not_lag_identity',
                 'sha256': sha((root / 'usaa_20190930.pdf').read_bytes())}
                for sid, ticker, page in hints]
    evidence.append({'target_security_id': 'CUSIP.302130109', 'observed_security_id': '', 'observed_symbol': 'EXPD',
                     'observed_date': '2020-05-20', 'source': 'issuer 8-K', 'page': 1,
                     'class': 'Common Stock, par value USD 0.01', 'historical_publication': 'unknown',
                     'role': 'Nasdaq Global Select on report date; CUSIP not in cited field',
                     'sha256': sha((root / 'expd_8k_20200520.pdf').read_bytes())})
    return evidence


def build_dates(queue, reports_by_day, archived, archive_index, core):
    lagdays = {r['lag'] for r in queue}
    if lagdays & {r['date'] for r in archive_index}:
        raise ValueError('ранняя сессия неожиданно найдена в архиве исполнений')
    result = []
    for day in sorted(lagdays):
        members = [r for r in queue if r['lag'] == day]
        windows = {(r['signal'], r['signal_at_utc'], r['execution']) for r in members}
        if len(windows) != 1:
            raise ValueError('неоднозначное окно')
        signal, cutoff, execution = next(iter(windows))
        report, entry = reports_by_day[day], archived[execution]
        ftp, http = report['receipt']['ftp'], report['receipt']['https']
        strict, assumed = core.availability(report, cutoff)
        result.append({
            'lag': day, 'signal': signal, 'signal_at_utc': cutoff, 'execution': execution,
            'rows_in_queue': len(members), 'filename': report['receipt']['filename'],
            'ftp_url': report['receipt']['ftp_url'], 'https_url': report['receipt']['https_url'],
            'ftp_received_at_utc': ftp['received_at_utc'], 'https_received_at_utc': http['received_at_utc'],
            'bytes': ftp['bytes'], 'sha256': report['sha256'], 'ftp_mdtm_utc': report['ftp_mdtm_utc'],
            'https_last_modified_utc': report['ftp_mdtm_utc'], 'file_date': report['stats']['file_date'],
            'file_rows': report['stats']['rows'], 'opening_total': report['stats']['opening_total'],
            'closing_total': report['stats']['closing_total'], 'intraday_total': report['stats']['intraday_total'],
            'first_publication_utc': '', 'first_publication_basis': 'not_observed',
            'version_or_correction': 'historical_versions_not_established',
            'strict_availability': strict, 'next_session_assumption': assumed,
            'execution_file_diagnostic': entry['record']['file'],
            'execution_file_sha256': entry['record']['sha256'],
        })
    return result


def build_rows(queue, base, private, reports_by_day, archived, core):
    identities = core.identity_checks(queue, base)
    transitions = json.loads((base / TRANSITIONS).read_bytes())['transitions']
    nyse_receipts = json.loads((private / 'source_checks/nyse_2019_receipts.json').read_bytes())
    nyse = {r['name']: r for r in nyse_receipts}
    if len(nyse) != 11:
        raise ValueError('неполный поиск NYSE')
    result = []
    for q in queue:
        ident = identities[(q['signal'], q['security_id'])]
        ident['identity_limitation'] = 'prior_anchor_and_later_execution_diagnostic_not_independent_dated_exchange_master'
        transition = []
        for ticker, event in transitions.items():
            if q['security_id'] == event['old'] and q['lag'] >= event['first_new_close']:
                ident['identity_status'] = 'known_stale_id_after_transition'
                transition.append(f'{ticker}:old_id_after_{event["first_new_close"]}')
            elif q['security_id'] == event['current']:
                if q['lag'] < event['first_new_close']:
                    ident['identity_status'] = 'current_id_before_transition'
                transition.append(f'{ticker}:current_id_after_{event["first_new_close"]}')
        report = reports_by_day[q['lag']]
        decision = core.classify(q['earlier_symbol'], '2019_distinct_key', ident['identity_status'],
                                 report, q['signal_at_utc'], report['entries'])
        diagnostic = archived[q['execution']]['entries'].get(ident['execution_symbol'])
        primary_id, primary_status = '', 'primary_auction_not_established'
        if decision['reported_listing_market'] == 'N':
            primary_id = 'nyse_' + q['lag'].replace('-', '') + '_' + q['earlier_symbol'] + '.json'
            receipt = nyse.get(primary_id)
            payload = (private / 'source_checks' / primary_id).read_bytes()
            if not receipt or receipt['status'] != 200 or sha(payload) != receipt['sha256'] or json.loads(payload) != []:
                raise ValueError('изменился ответ NYSE по выпуску')
            primary_status = 'nyse_chart_empty_not_zero_primary_volume_unknown'
        output = {key: q[key] for key in ('lag', 'signal', 'signal_at_utc', 'execution', 'security_id',
                                         'earlier_symbol', 'signal_symbol')}
        output.update(ident)
        output.update(decision)
        output.update({
            'transition_review': ';'.join(transition) if transition else 'no_known_transition_for_id',
            'first_publication_utc': '', 'ftp_mdtm_utc': report['ftp_mdtm_utc'],
            'source_file': report['receipt']['filename'], 'source_sha256': report['sha256'],
            'primary_auction_volume': '', 'primary_auction_status': primary_status,
            'primary_auction_source_id': primary_id,
            'execution_file_diagnostic': archived[q['execution']]['record']['file'],
            'execution_reported_listing_diagnostic': diagnostic[0] if diagnostic else '',
            'execution_nasdaq_shares_diagnostic': str(diagnostic[1]) if diagnostic else '',
            'execution_file_sha256': archived[q['execution']]['record']['sha256'],
        })
        result.append(output)
    return result


def old_reports(private, core):
    source = private / (A20 + 'dates.csv')
    dates = {r['lag']: r for r in read_csv(source) if r['cohort'] == '2020'}
    ftp_receipts = {r['day']: r for r in json.loads((private / 'r14_sources/crossstats_ftp/receipts.json').read_bytes())}
    stamps = {r['day']: r for r in json.loads((private / 'r14_sources/crossstats/ftp_mdtm.json').read_bytes())}
    selected = ('2020-04-29', '2020-07-30', '2020-08-28', '2020-09-29', '2020-11-27')
    result = {}
    for day in selected:
        d, receipt, stamp = dates[day], ftp_receipts[day], stamps[day]
        filename = d['filename']
        raw = (private / 'r14_sources/crossstats' / filename).read_bytes()
        other = (private / 'r14_sources/crossstats_ftp' / filename).read_bytes()
        headers = (private / 'r14_sources/crossstats' / filename.replace('.txt', '.headers')).read_text(encoding='iso-8859-1')
        modified = [x.split(':', 1)[1].strip() for x in headers.splitlines() if x.lower().startswith('last-modified:')]
        time = datetime.strptime(stamp['ftp_mdtm_response'], '213 %Y%m%d%H%M%S').replace(tzinfo=timezone.utc)
        if (raw != other or sha(raw) != d['sha256'] or sha(raw) != receipt['sha256']
                or len(raw) != int(d['bytes']) or not receipt['ftp_response'].startswith('226')
                or core.iso(time) != d['ftp_mdtm_utc']
                or not modified or parsedate_to_datetime(modified[-1]).astimezone(timezone.utc) != time):
            raise ValueError(f'не совпал источник A20: {day}')
        entries, stats = core.cross_report(raw, day)
        result[day] = {'date': d, 'receipt': receipt, 'entries': entries, 'stats': stats,
                       'ftp_mdtm_utc': core.iso(time), 'sha256': sha(raw)}
    return result


def build_disputed(private, previous, reports_by_day, archived, core):
    selected = {
        ('2020-04-29', 'CUSIP.302130109'), ('2020-07-30', 'CUSIP.302130109'),
        ('2020-08-28', 'CUSIP.049560105'), ('2020-09-29', 'CUSIP.609207105'),
        ('2020-11-27', 'CUSIP.025537101'), ('2020-11-27', 'CUSIP.375558103'),
        ('2020-11-27', 'CUSIP.609207105'), ('2020-11-27', 'CUSIP.713448108'),
    }
    original = read_csv(private / (A20 + 'lag_2020.csv'))
    rows = [r for r in original if (r['lag'], r['security_id']) in selected]
    if len(rows) != len(selected) or {(r['lag'], r['security_id']) for r in rows} != selected:
        raise ValueError('неполный набор спорных строк A20')
    result = []
    for r in rows:
        old = previous[r['lag']]
        event = old['entries'].get(r['earlier_symbol']) if r['earlier_symbol'] else None
        if r['source_sha256'] != old['sha256']:
            raise ValueError('не совпал источник спорной строки')
        if r['earlier_symbol'] and (not event or event[0] != r['reported_listing_market']
                                    or str(event[1]) != r['nasdaq_q_closing_shares']):
            raise ValueError('не совпал объем спорной строки')
        if not r['earlier_symbol'] and (r['reported_listing_market'] or r['nasdaq_q_closing_shares']):
            raise ValueError('ранний тикер заполнен будущей информацией')
        out = {k: r[k] for k in ('lag', 'signal', 'signal_at_utc', 'security_id', 'earlier_symbol',
                                 'signal_symbol', 'execution_symbol', 'identity_status', 'class_status',
                                 'share_basis_status', 'reported_listing_market', 'nasdaq_q_closing_shares',
                                 'first_publication_utc', 'ftp_mdtm_utc', 'strict_availability',
                                 'next_session_assumption', 'source_file', 'source_sha256', 'missing_reason')}
        out['execution'] = r['planned_session']
        out.update({'signal_file_diagnostic': '', 'signal_reported_listing_diagnostic': '',
                    'signal_nasdaq_shares_diagnostic': '', 'signal_file_sha256': '',
                    'signal_file_mdtm_utc': '', 'signal_file_status': '', 'execution_file_diagnostic': '',
                    'execution_reported_listing_diagnostic': '', 'execution_nasdaq_shares_diagnostic': '',
                    'execution_file_sha256': ''})
        if r['security_id'] == 'CUSIP.302130109':
            signal = reports_by_day[r['signal']]
            exec_report = archived[r['planned_session']]
            sig_event = signal['entries'].get('EXPD')
            exec_event = exec_report['entries'].get('EXPD')
            if not sig_event or not exec_event:
                raise ValueError('нет контрольной строки EXPD')
            out.update({'signal_file_diagnostic': signal['receipt']['filename'],
                        'signal_reported_listing_diagnostic': sig_event[0],
                        'signal_nasdaq_shares_diagnostic': str(sig_event[1]),
                        'signal_file_sha256': signal['sha256'], 'signal_file_mdtm_utc': signal['ftp_mdtm_utc'],
                        'signal_file_status': 'current_version_modified_after_signal',
                        'execution_file_diagnostic': exec_report['record']['file'],
                        'execution_reported_listing_diagnostic': exec_event[0],
                        'execution_nasdaq_shares_diagnostic': str(exec_event[1]),
                        'execution_file_sha256': exec_report['record']['sha256']})
            if core.time(signal['ftp_mdtm_utc']) <= core.time(r['signal_at_utc']):
                raise ValueError('неожиданное время сигнальной версии EXPD')
        result.append(out)
    expd = {r['lag']: r for r in result if r['security_id'] == 'CUSIP.302130109'}
    for day, lag, signal, execution in (('2020-04-29', '107015', '893073', '136629'),
                                        ('2020-07-30', '75474', '273907', '124822')):
        r = expd[day]
        if (r['nasdaq_q_closing_shares'], r['signal_nasdaq_shares_diagnostic'],
                r['execution_nasdaq_shares_diagnostic']) != (lag, signal, execution):
            raise ValueError('перепутаны сессии EXPD')
    return result


def build_registry(private, report_map, archived, previous):
    result = []
    for day, report in sorted(report_map.items()):
        receipt = report['receipt']
        for venue in ('ftp', 'https'):
            record = receipt[venue]
            result.append({'id': 'nasdaq_' + day + '_' + venue,
                           'url': receipt[venue + '_url'], 'received_at_utc': record['received_at_utc'],
                           'status': record.get('response', record.get('status')), 'bytes': record['bytes'],
                           'sha256': record['sha256'],
                           'scope': 'current_copy_first_publication_and_versions_unknown'})
    for day, report in sorted(archived.items()):
        record = report['record']
        result.append({'id': 'execution_archive_' + day, 'url': record['url'], 'received_at_utc': '',
                       'status': record.get('transfer_status', ''), 'bytes': record['bytes'],
                       'sha256': record['sha256'],
                       'scope': 'archived_execution_day_diagnostic_not_lag'})
    for day, report in sorted(previous.items()):
        d, receipt = report['date'], report['receipt']
        result.append({'id': 'a20_' + day + '_ftp', 'url': d['ftp_url'],
                       'received_at_utc': receipt['received_at_utc'], 'status': receipt['ftp_response'],
                       'bytes': d['bytes'], 'sha256': d['sha256'],
                       'scope': 'previously_saved_current_copy_historical_version_unknown'})
        result.append({'id': 'a20_' + day + '_https', 'url': d['https_url'],
                       'received_at_utc': '', 'status': 'http_200_saved_in_a20',
                       'bytes': d['bytes'], 'sha256': d['sha256'],
                       'scope': 'previously_saved_mirror_local_receipt_time_not_recorded'})
    root = private / 'source_checks'
    records = json.loads((root / 'receipts.json').read_bytes())
    records += json.loads((root / 'tplus1_receipts.json').read_bytes())
    records += [json.loads((root / 'nasdaq_cross_fact_2012.json').read_bytes()) | {'name': 'nasdaq_cross_fact_2012.pdf'}]
    scopes = {
        'expd_8k_20200520.pdf': 'issuer_report_date_2020_05_20_symbol_class_market_no_cusip',
        'usaa_20190930.pdf': 'holdings_as_of_2019_09_30_not_dated_lag_or_publication',
        'wayback_cdx_20201127.json': 'empty_index_for_exact_address_not_proof_no_earlier_copy',
        'wayback_availability_20201127.json': 'empty_snapshots_for_exact_address_and_date',
        'arquivo_20201127.json': 'zero_index_results_for_exact_address',
        'sec_2019_npx.txt': 'http_403_response_body_not_document',
        'tplus1_cdx_2013.json': 'archived_official_document_capture_2013_01_17',
        'tplus1_wayback_2013.pdf': 'official_nasdaq_document_archived_2013_not_daily_file',
        'nasdaq_cross_fact_2012.pdf': 'official_share_volume_t_plus_one_no_hour_or_version_guarantee',
    }
    for r in records:
        name = r['name']
        path = root / name
        if not path.is_file() or len(path.read_bytes()) != r['bytes'] or sha(path.read_bytes()) != r['sha256']:
            raise ValueError(f'не совпал внешний источник: {name}')
        expected = 403 if name == 'sec_2019_npx.txt' else 200
        if r['status'] != expected:
            raise ValueError(f'не совпал HTTP статус: {name}')
        result.append({'id': name, 'url': r['url'], 'received_at_utc': r['received_at_utc'],
                       'status': 'http_' + str(r['status']), 'bytes': r['bytes'],
                       'sha256': r['sha256'], 'scope': scopes[name]})
    old_evidence = read_csv(private / (A20 + 'evidence.csv'))
    for r in old_evidence:
        if not r['id'].startswith('sec_'):
            continue
        name = r['id'][4:] + '.headers'
        raw = (private / 'r14_sources/identity' / name).read_bytes()
        if sha(raw) != r['sha256'] or ' 403 ' not in raw.decode('iso-8859-1'):
            raise ValueError('не совпал отказ SEC из A20')
        result.append({'id': 'a20_' + r['id'], 'url': r['url'], 'received_at_utc': '',
                       'status': r['status'], 'bytes': len(raw), 'sha256': sha(raw),
                       'scope': 'response_header_not_document_bytes_no_lag_identity'})
    nyse_receipts = json.loads((root / 'nyse_2019_receipts.json').read_bytes())
    for r in nyse_receipts:
        raw = (root / r['name']).read_bytes()
        if r['status'] != 200 or sha(raw) != r['sha256'] or json.loads(raw) != []:
            raise ValueError('изменился ответ NYSE')
        result.append({'id': r['name'], 'url': r['url'], 'received_at_utc': r['received_at_utc'],
                       'status': 'http_200_empty_array', 'bytes': len(raw), 'sha256': sha(raw),
                       'scope': 'empty_chart_not_zero_or_proof_no_auction'})
    for key, name, url, scope in [
        ('nyse_chart_scope', 'nyse_chart_scope.html',
         'https://www.nyse.com/data-insights/nyse-introduces-closing-auction-imbalance-analysis-tool',
         'rolling_three_months_top_1000_not_complete_historical_archive'),
        ('nyse_integrated_feed', 'nyse_integrated_feed.html',
         'https://www.nyse.com/market-data/historical/taq-integrated-feed',
         'nyse_history_from_2015_product_purchase_link_not_free_access'),
        ('nyse_taq_xdp_v23c', 'nyse_taq_xdp_v23c.pdf',
         'https://www.nyse.com/publicdocs/nyse/data/TAQ_XDP_Products_Client_Spec_v2.3c.pdf',
         'cross_trade_111_type_6_and_corrections_not_auction_data'),
    ]:
        raw = (private / 'r14_sources/nyse' / name).read_bytes()
        old = [r for r in old_evidence if r['id'] == key]
        if len(old) != 1 or old[0]['sha256'] != sha(raw):
            raise ValueError(f'не совпал источник NYSE из A20: {key}')
        result.append({'id': 'a20_' + key, 'url': url, 'received_at_utc': '',
                       'status': old[0]['status'], 'bytes': len(raw), 'sha256': sha(raw), 'scope': scope})
    return result


def csv_output(rows):
    if not rows:
        raise ValueError('пустая таблица')
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode('utf-8')


def selftest(core):
    before = {'ftp_mdtm_utc': '2020-11-30T22:59:59Z'}
    late = {'ftp_mdtm_utc': '2020-11-30T23:04:16Z'}
    entries = {'X': ('Q', 7), 'N': ('N', 8), 'Z': ('Q', 0)}
    cutoff = '2020-11-30T23:00:00Z'
    assert core.classify('X', '', 's04_three_point_model_consistent', late, cutoff, entries)['next_session_assumption'] == 'blocked_current_version_after_signal'
    assert core.classify('', '', 'missing_prior_anchor', before, cutoff, {'ATO': ('Q', 9)})['volume_status'] == 'unknown_missing_prior_symbol'
    assert core.classify('X', '', 'known_stale_id_after_transition', before, cutoff, entries)['volume_status'] == 'unknown_identity_or_basis'
    assert core.classify('missing', '', 's04_three_point_model_consistent', before, cutoff, entries)['volume_status'] == 'no_nasdaq_row'
    assert core.classify('Z', '', 's04_three_point_model_consistent', before, cutoff, entries)['volume_status'] == 'Q_zero'
    assert core.classify('N', '', 's04_three_point_model_consistent', before, cutoff, entries)['nasdaq_q_closing_shares'] == ''


def calculate(base, private):
    manifest, core = load_inputs(base, private)
    selftest(core)
    queue = load_queue(base, private, core)
    report_map = reports(private, core)
    wanted = {r['execution'] for r in queue} | {'2020-05-01', '2020-08-03'}
    archive_index, archived = archive_reports(base, wanted, core)
    identities = source_evidence(private, core)
    dates = build_dates(queue, report_map, archived, archive_index, core)
    rows = build_rows(queue, base, private, report_map, archived, core)
    previous = old_reports(private, core)
    disputed = build_disputed(private, previous, report_map, archived, core)
    evidence = build_registry(private, report_map, archived, previous)
    return manifest, dates, rows, disputed, identities, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--private', type=Path, default=PRIVATE)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--write', action='store_true')
    args = parser.parse_args()
    manifest, dates, rows, disputed, identities, evidence = calculate(args.base, args.private)
    tables = {'dates.csv': dates, 'lag_2019.csv': rows, 'disputed_2020.csv': disputed,
              'identity_evidence.csv': identities, 'evidence.csv': evidence}
    for name, table in tables.items():
        raw = csv_output(table)
        path = HERE / name
        if args.check and path.read_bytes() != raw:
            raise ValueError(f'выход отличается: {name}')
        if args.write:
            path.write_bytes(raw)
        print(name, 'строк', len(table), 'SHA-256', sha(raw))
    print('входы BASE', len(manifest['base']), 'личные', len(manifest['private']))
    print('2019 идентичность', dict(Counter(r['identity_status'] for r in rows)))
    print('2019 объемы', dict(Counter(r['volume_status'] for r in rows)))
    print('2019 условная доступность', dict(Counter(r['next_session_assumption'] for r in rows)))
    print('EXPD lag / signal / execution: 107015 / 893073 / 136629; 75474 / 273907 / 124822')
    print('подмены: поздний файл, пустой якорь, смена выпуска, ноль/пропуск, площадка вне Q - отклонены')


if __name__ == '__main__':
    main()
