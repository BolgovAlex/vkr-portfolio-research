"""Collect the 33 confirmed CVM annual archives and audit every CSV member.

Only standard public HTTPS requests are used. No credentials or retries.
Raw ZIP files are retained unchanged. Run from this script's own directory.
"""
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone
import csv
import hashlib
import io
import json
import re
import shutil
import threading
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
RAW = ROOT / 'raw'
BUDGET = 1_500_000_000
BYTE_COUNT = 0
LOCK = threading.Lock()
STOP = threading.Event()


def now():
    return datetime.now(timezone.utc).isoformat()


def sha_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def download(item):
    global BYTE_COUNT
    r = dict(item)
    kind = r['kind']
    target = RAW / kind / r['name']
    target.parent.mkdir(parents=True, exist_ok=True)
    r.update({'started_at_utc': now(), 'relative_path': str(target.relative_to(ROOT)),
              'status': 'pending', 'original_bytes_unmodified': True,
              'year_is_incomplete': r['year'] == 2026})
    if STOP.is_set():
        r['status'] = 'skipped_budget_limit'
        return r
    part = target.with_suffix('.zip.part')
    try:
        if kind == 'DFP' and r['year'] == 2010:
            src = ROOT.parent / 'global_fundamentals_samples' / 'cvm_dfp_2010.zip'
            expected = 'c6a9c95c2510e8a71bb583084492e9c52c3f423a3be56f1c5d2dd4f6960677ff'
            if sha_file(src) != expected:
                raise ValueError('Existing DFP 2010 sample hash mismatch')
            shutil.copyfile(src, target)
            r.update({'http_status': 200, 'acquisition_mode': 'copied_unchanged_verified_sample',
                      'original_download_started_at_utc': '2026-11-13T16:08:05.106111+00:00',
                      'original_sample_saved_at_utc': '2026-11-13T16:08:13.749815+00:00',
                      'bytes': target.stat().st_size, 'sha256': sha_file(target)})
            with LOCK:
                BYTE_COUNT += r['bytes']
        else:
            req = urllib.request.Request(r['url'], headers={
                'User-Agent': 'Academic research CVM open-data collection; standard public download'})
            h = hashlib.sha256()
            count = 0
            with urllib.request.urlopen(req, timeout=60) as response:
                r.update({'http_status': response.status,
                          'content_type': response.headers.get('Content-Type'),
                          'content_length': response.headers.get('Content-Length'),
                          'last_modified': response.headers.get('Last-Modified'),
                          'etag': response.headers.get('ETag'),
                          'final_url': response.url,
                          'acquisition_mode': 'public_https_download'})
                if response.status != 200:
                    raise RuntimeError(f'Unexpected HTTP status: {response.status}')
                if r['content_length'] and int(r['content_length']) > 150_000_000:
                    raise RuntimeError('Unexpected per-file size above 150 MB')
                with part.open('wb') as f:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        with LOCK:
                            if BYTE_COUNT + len(chunk) > BUDGET:
                                STOP.set()
                                raise RuntimeError('Total download budget reached')
                            BYTE_COUNT += len(chunk)
                        count += len(chunk)
                        if count > 150_000_000:
                            raise RuntimeError('Unexpected per-file size above 150 MB')
                        f.write(chunk)
                        h.update(chunk)
            if r['content_length'] and count != int(r['content_length']):
                raise RuntimeError('Content-Length mismatch')
            part.replace(target)
            r.update({'bytes': count, 'sha256': h.hexdigest()})
        r['status'] = 'downloaded_pending_audit'
    except Exception as e:
        r['status'] = 'download_failed'
        r['error'] = f'{type(e).__name__}: {e}'
        if part.exists():
            r['partial_bytes_not_packaged'] = part.stat().st_size
    r['download_finished_at_utc'] = now()
    return r


def csv_audit(z, info):
    csv.field_size_limit(64 * 1024 * 1024)
    result = {'name': info.filename, 'compressed_bytes': info.compress_size,
              'uncompressed_bytes': info.file_size, 'zip_crc32': f'{info.CRC:08x}'}
    cnpjs = set()
    versions = set()
    pairs = defaultdict(set)
    date_ranges = {}
    currencies = set()
    scales = set()
    count = 0
    with z.open(info) as binary:
        with io.TextIOWrapper(binary, encoding='latin1', newline='') as text:
            reader = csv.DictReader(text, delimiter=';')
            fields = reader.fieldnames or []
            result['columns'] = fields
            result['encoding_for_audit'] = 'ISO-8859-1'
            date_keys = [k for k in ['DT_REFER', 'DT_RECEB', 'DT_INI_EXERC', 'DT_FIM_EXERC'] if k in fields]
            date_ranges = {k: [None, None] for k in date_keys}
            for row in reader:
                count += 1
                cnpj = row.get('CNPJ_CIA', '')
                if cnpj:
                    cnpjs.add(cnpj)
                version = row.get('VERSAO', '')
                if version:
                    versions.add(version)
                if cnpj and row.get('DT_REFER') and version:
                    pairs[(cnpj, row['DT_REFER'])].add(version)
                for key in date_keys:
                    v = row.get(key)
                    if v:
                        lo, hi = date_ranges[key]
                        date_ranges[key] = [min(lo, v) if lo else v, max(hi, v) if hi else v]
                if row.get('MOEDA'):
                    currencies.add(row['MOEDA'])
                if row.get('ESCALA_MOEDA'):
                    scales.add(row['ESCALA_MOEDA'])
    result.update({'rows': count, 'unique_cnpj_count': len(cnpjs),
                   'versions_observed': sorted(versions, key=lambda x: int(x) if x.isdigit() else 9999),
                   'date_ranges': date_ranges,
                   'issuer_period_pairs': len(pairs),
                   'issuer_period_pairs_with_multiple_versions': sum(len(v) > 1 for v in pairs.values()),
                   'crc_verified_by_reading_entire_member': True})
    if currencies:
        result['currencies'] = sorted(currencies)
    if scales:
        result['scales'] = sorted(scales)
    return result, cnpjs, pairs


def audit_archive(path_string, kind, year):
    path = Path(path_string)
    result = {'audit_started_at_utc': now(), 'zip_integrity': 'pending', 'members': []}
    meta_name = f'{kind.lower()}_cia_aberta_{year}.csv'
    meta_pairs = {}
    archive_cnpjs = set()
    financial_cnpjs = set()
    meta_cnpjs = set()
    financial_rows = 0
    try:
        with zipfile.ZipFile(path) as z:
            members = [i for i in z.infolist() if not i.is_dir()]
            members.sort(key=lambda i: (i.filename != meta_name, i.filename))
            result['member_count'] = len(members)
            result['uncompressed_bytes'] = sum(i.file_size for i in members)
            for info in members:
                if info.filename.lower().endswith('.csv'):
                    audit, cnpjs, pairs = csv_audit(z, info)
                    archive_cnpjs.update(cnpjs)
                    if info.filename == meta_name:
                        audit['role'] = 'filing_metadata'
                        meta_pairs = pairs
                        meta_cnpjs = cnpjs
                        result['metadata_rows'] = audit['rows']
                        result['metadata_unique_cnpj_count'] = len(cnpjs)
                        result['metadata_date_ranges'] = audit['date_ranges']
                        result['metadata_pairs_with_multiple_versions'] = audit['issuer_period_pairs_with_multiple_versions']
                    elif 'VL_CONTA' in audit['columns']:
                        audit['role'] = 'financial_numeric'
                        financial_cnpjs.update(cnpjs)
                        financial_rows += audit['rows']
                        matched = 0
                        unmatched = 0
                        last_only = 0
                        for pair, vs in pairs.items():
                            if pair not in meta_pairs:
                                unmatched += 1
                                continue
                            matched += 1
                            nums = [int(v) for v in meta_pairs[pair] if v.isdigit()]
                            if nums and vs == {str(max(nums))}:
                                last_only += 1
                        audit.update({'issuer_periods_matched_to_metadata': matched,
                                      'issuer_periods_unmatched_to_metadata': unmatched,
                                      'issuer_periods_with_only_latest_metadata_version': last_only})
                    else:
                        audit['role'] = 'other_csv'
                    result['members'].append(audit)
                else:
                    with z.open(info) as f:
                        while f.read(1024 * 1024):
                            pass
                    result['members'].append({'name': info.filename, 'role': 'non_csv',
                                              'uncompressed_bytes': info.file_size,
                                              'crc_verified_by_reading_entire_member': True})
        result.update({'zip_integrity': 'pass',
                       'integrity_method': 'Every member read to EOF; zipfile validates stored CRC32. Every CSV parsed with csv.DictReader, delimiter semicolon, ISO-8859-1.',
                       'financial_numeric_rows': financial_rows,
                       'financial_unique_cnpj_count': len(financial_cnpjs),
                       'archive_unique_cnpj_count': len(archive_cnpjs),
                       'metadata_cnpjs': sorted(meta_cnpjs),
                       'financial_cnpjs': sorted(financial_cnpjs)})
    except Exception as e:
        result.update({'zip_integrity': 'failed_or_incomplete',
                       'audit_error': f'{type(e).__name__}: {e}'})
    result['audit_finished_at_utc'] = now()
    return result


def save_manifest(state):
    target = ROOT / 'manifest.json'
    temp = ROOT / 'manifest.json.tmp'
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(target)


def main():
    preflight = json.loads((ROOT / 'preflight.json').read_text())
    items = []
    upper = 0
    for group in preflight:
        expected = set(range(2010 if group['kind'] == 'DFP' else 2011, 2027))
        found = {f['year'] for f in group['files']}
        if not expected.issubset(found):
            raise RuntimeError(f'Missing directory-confirmed years: {group["kind"]}: {expected - found}')
        for file in group['files']:
            if file['year'] in expected:
                item = dict(file, kind=group['kind'])
                items.append(item)
                upper += item['directory_size_conservative_upper_bytes']
    if upper > BUDGET:
        raise RuntimeError('Preflight upper size exceeds 1.5 GB')
    state = {
        'created_at_utc': now(), 'status': 'in_progress', 'provider': 'Comissão de Valores Mobiliários (CVM), SEP',
        'license': 'Open Data Commons Open Database License (ODbL) v1.0',
        'license_uri': 'https://opendatacommons.org/licenses/odbl/1-0/',
        'dataset_pages': ['https://dados.cvm.gov.br/dataset/cia_aberta-doc-dfp', 'https://dados.cvm.gov.br/dataset/cia_aberta-doc-itr'],
        'requested_years': {'DFP': list(range(2010, 2027)), 'ITR': list(range(2011, 2027))},
        'expected_archive_count': len(items), 'preflight_conservative_upper_bytes': upper,
        'download_budget_bytes': BUDGET, 'download_concurrency': 4, 'audit_processes': 2,
        'timeout_seconds': 60, 'automatic_retries': 0,
        'pit_warning_ru': 'Архивы представляют состояние сервера на дату загрузки. Числовые CSV могут содержать только последние исправленные версии; это не готовая PIT-база. DT_REFER и сравнительные прошлые периоды не означают доступность в прошлом. Использовать DT_RECEB соответствующей версии и оригинальные более ранние подачи при восстановлении as-of.',
        'year_2026_warning_ru': '2026 год не завершён. DFP и ITR за 2026 содержат только доступные на дату загрузки формы и не являются полным годовым покрытием.',
        'universe_warning_ru': 'CNPJ — идентификатор юридического лица/эмитента. Число CNPJ не равно числу биржевых акций; консолидированные и индивидуальные формы, сравнительные периоды и версии создают дополнительные строки.',
        'archives': []
    }
    save_manifest(state)
    record_by_id = {}
    with ProcessPoolExecutor(max_workers=2) as auditor:
        audit_futures = {}
        with ThreadPoolExecutor(max_workers=4) as downloader:
            futures = {downloader.submit(download, item): (item['kind'], item['year']) for item in items}
            for f in as_completed(futures):
                rec = f.result()
                rid = (rec['kind'], rec['year'])
                record_by_id[rid] = rec
                state['archives'] = [record_by_id[k] for k in sorted(record_by_id)]
                save_manifest(state)
                print(json.dumps({'event': 'download', 'kind': rec['kind'], 'year': rec['year'],
                                  'status': rec['status'], 'bytes': rec.get('bytes'), 'error': rec.get('error')}, ensure_ascii=False), flush=True)
                if rec['status'] == 'downloaded_pending_audit':
                    af = auditor.submit(audit_archive, str(ROOT / rec['relative_path']), rec['kind'], rec['year'])
                    audit_futures[af] = rid
        for f in as_completed(audit_futures):
            rid = audit_futures[f]
            rec = record_by_id[rid]
            try:
                rec['audit'] = f.result()
                rec['status'] = 'verified' if rec['audit']['zip_integrity'] == 'pass' else 'downloaded_audit_failed'
            except Exception as e:
                rec['status'] = 'downloaded_audit_failed'
                rec['audit_error'] = f'{type(e).__name__}: {e}'
            state['archives'] = [record_by_id[k] for k in sorted(record_by_id)]
            save_manifest(state)
            print(json.dumps({'event': 'audit', 'kind': rec['kind'], 'year': rec['year'], 'status': rec['status'],
                              'metadata_rows': rec.get('audit', {}).get('metadata_rows'),
                              'financial_rows': rec.get('audit', {}).get('financial_numeric_rows')}, ensure_ascii=False), flush=True)
    verified = [r for r in state['archives'] if r['status'] == 'verified']
    all_meta_cnpjs = set()
    all_fin_cnpjs = set()
    for r in verified:
        all_meta_cnpjs.update(r['audit'].get('metadata_cnpjs', []))
        all_fin_cnpjs.update(r['audit'].get('financial_cnpjs', []))
    state['summary'] = {
        'verified_archives': len(verified),
        'failed_or_unverified_archives': len(items) - len(verified),
        'raw_zip_bytes': sum(r.get('bytes', 0) for r in verified),
        'uncompressed_member_bytes': sum(r['audit']['uncompressed_bytes'] for r in verified),
        'member_count': sum(r['audit']['member_count'] for r in verified),
        'metadata_rows': sum(r['audit'].get('metadata_rows', 0) for r in verified),
        'financial_numeric_rows': sum(r['audit'].get('financial_numeric_rows', 0) for r in verified),
        'distinct_metadata_cnpjs_across_all_archives': len(all_meta_cnpjs),
        'distinct_financial_cnpjs_across_all_archives': len(all_fin_cnpjs),
        'available_verified_years': {kind: [r['year'] for r in verified if r['kind'] == kind] for kind in ['DFP', 'ITR']},
        'year_2026_complete': False
    }
    state['status'] = 'complete' if len(verified) == len(items) else 'partial'
    state['finished_at_utc'] = now()
    save_manifest(state)
    print(json.dumps({'event': 'finished', 'status': state['status'], 'summary': state['summary']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
