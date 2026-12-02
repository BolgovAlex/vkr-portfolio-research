"""Сверить дневные закрытия SPY в двух полях CTA EOD Summary."""

from argparse import ArgumentParser
import ast
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
import gzip
from hashlib import sha256
import io
from io import StringIO
import json
from pathlib import Path
import re
import sys
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
ARTIFACTS = ROOT / 'research/algorithm_growth/annual_market_marks'
RAW_URL = 'https://ftp.nyse.com/cts_summary_files/'
PARSER_PATH = ROOT / 'tools/data_foundation/sources_cta_summary.py'
PARSER_REVISION = '0003913b047643e3281ed69c83257378e563b2fe'
PARSER_SOURCE_SHA256 = 'd8a4b852b1e99be8941e6995b1bc5287b12cbfdd9077b9e1b6ca2b1d0c45fbc0'


def load_cta_parser():
    """Load pinned tracked parser functions, including in sparse checkouts."""
    if PARSER_PATH.is_file():
        source = PARSER_PATH.read_bytes()
    else:
        source = subprocess.check_output(
            ['git', 'show', f'{PARSER_REVISION}:tools/data_foundation/sources_cta_summary.py'], cwd=ROOT)
    if sha256(source).hexdigest() != PARSER_SOURCE_SHA256:
        raise ValueError('Изменился закрепленный парсер источника CTA')
    tree = ast.parse(source)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {'amount', 'parse_summary'}]
    if {node.name for node in functions} != {'amount', 'parse_summary'}:
        raise ValueError('Не найдены функции amount/parse_summary в источнике CTA')
    module = ast.Module(body=functions, type_ignores=[])
    namespace = {'csv': csv, 'io': io, 're': re, 'Decimal': Decimal,
                 'InvalidOperation': InvalidOperation,
                 'pd': type('PandasStub', (), {'Timestamp': staticmethod(lambda value: value)})}
    exec(compile(module, str(PARSER_PATH), 'exec'), namespace)
    return namespace['parse_summary'], PARSER_REVISION, PARSER_SOURCE_SHA256


parse_summary, PARSER_REVISION, PARSER_SHA256 = load_cta_parser()


def load_manifest(archive):
    text = archive.read('SHA256SUMS').decode('ascii')
    return {name: digest for digest, name in
            (line.split(maxsplit=1) for line in text.splitlines() if line.strip())}


def file_sha256(path):
    digest = sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def audit(archive_path, cta_result_path, only_date=None):
    archive_path = Path(archive_path)
    cta_result_path = Path(cta_result_path)
    cta_bytes = cta_result_path.read_bytes()
    cta = json.loads(cta_bytes)
    with zipfile.ZipFile(archive_path) as archive:
        manifest = load_manifest(archive)
        archive_names = archive.namelist()
        if len(archive_names) != len(set(archive_names)):
            raise ValueError('В CTA архиве есть повторяющиеся имена членов')
        names = set(archive_names)
        observations = cta['daily_source_observations']
        dates = [item['date'] for item in observations]
        if (len(dates) != 231 or dates[0] != '2025-12-31' or dates[-1] != '2026-12-01'
                or len(set(dates)) != len(dates)):
            raise ValueError('Ожидались 231 уникальная дата CTA от 2025-12-31 до 2026-12-01')
        if only_date:
            observations = [item for item in observations if item['date'] == only_date]
            if len(observations) != 1:
                raise ValueError(f'Нет единственной квитанции за {only_date}')

        rows, raw_totals = [], {'SPY_consolidated': 0, 'SPY_participant': 0}
        duplicate_keys = []
        for observation in observations:
            day = observation['date']
            stem = f"source/CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
            receipt_name, body_name = stem + '.json', stem + '.gz'
            row = {'date': day, 'status': observation['status'],
                   'raw_body_sha256': observation.get('body_sha256'),
                   'primary_listing_market': None, 'primary_close_usd': None,
                   'primary_open_usd': None, 'primary_time': None, 'primary_source_line': None,
                   'consolidated_close_usd': None, 'consolidated_time': None,
                   'consolidated_source_line': None, 'close_difference_usd': None,
                   'close_difference_bps_vs_consolidated': None,
                   'primary_sign_vs_prior': None, 'consolidated_sign_vs_prior': None,
                   'duplicate_spy_message_keys': 0, 'schema': None}
            if observation['status'] != 'verified':
                rows.append(row)
                continue
            if receipt_name not in names or body_name not in names:
                raise ValueError(f'Нет пары CTA-файлов в архиве: {day}')
            compressed = archive.read(body_name)
            if sha256(compressed).hexdigest() != manifest.get(body_name):
                raise ValueError(f'Архивный SHA256 не совпал: {body_name}')
            receipt_bytes = archive.read(receipt_name)
            if sha256(receipt_bytes).hexdigest() != manifest.get(receipt_name):
                raise ValueError(f'Архивный SHA256 не совпал: {receipt_name}')
            receipt = json.loads(receipt_bytes)
            if (receipt['day'] != day or receipt['url'] != RAW_URL + stem.rsplit('/', 1)[-1]
                    or receipt.get('body_sha256') != observation.get('body_sha256')
                    or receipt.get('body_sha256') is None):
                raise ValueError(f'Квитанция не совпала с cta_result: {day}')
            body = gzip.decompress(compressed)
            body_sha = sha256(body).hexdigest()
            if (body_sha != receipt['body_sha256'] or len(body) != receipt['file_bytes']
                    or body.count(b'\n') - 3 != receipt['messages']
                    or body.rstrip(b'\r\n').rsplit(b'\n', 1)[-1] != f"total {receipt['messages']}".encode()):
                raise ValueError(f'Сырые байты/счетчик не совпали с квитанцией: {day}')
            normalized = body.replace(b'\nFractionalConsolidatedEODSummary,', b'\nConsolidatedEODSummary,')
            normalized = normalized.replace(b'\nFractionalParticipantEODSummary,', b'\nParticipantEODSummary,')
            parsed, _, _, schema = parse_summary(normalized, {'SPY'}, date.fromisoformat(day))
            if len(parsed) != 1 or parsed[0]['source_symbol'] != 'SPY':
                raise ValueError(f'Парсер не вернул ровно одну строку SPY: {day}')
            mark = parsed[0]
            row.update({'status': 'verified', 'schema': schema,
                        'primary_listing_market': mark['cta_primary_listing_market'],
                        'primary_close_usd': mark['cta_primary_close_usd'],
                        'primary_open_usd': mark['cta_primary_open_usd'],
                        'primary_time': mark['cta_primary_time'],
                        'primary_source_line': mark['cta_primary_source_line'],
                        'consolidated_close_usd': mark['cta_consolidated_close_usd'],
                        'consolidated_time': mark['cta_consolidated_time'],
                        'consolidated_source_line': mark['cta_consolidated_source_line']})
            # Дубликат здесь - два сообщения одного вида, рынка и времени в однодневном срезе.
            duplicate_count, kinds = count_spy_keys(normalized)
            row['duplicate_spy_message_keys'] = duplicate_count
            raw_totals['SPY_consolidated'] += kinds['consolidated']
            raw_totals['SPY_participant'] += kinds['participant']
            if duplicate_count:
                duplicate_keys.append({'date': day, 'duplicate_key_count': duplicate_count})
            rows.append(row)

    # Знак доходности требует предыдущего календарного наблюдения того же поля.
    previous_primary = previous_consolidated = None
    transitions = []
    for row in rows:
        primary, consolidated = row['primary_close_usd'], row['consolidated_close_usd']
        if primary is not None and consolidated is not None:
            row['close_difference_usd'] = round(primary - consolidated, 8)
            row['close_difference_bps_vs_consolidated'] = round(
                (primary / consolidated - 1) * 10000, 8)
        if None not in (previous_primary, previous_consolidated, primary, consolidated):
            row['primary_sign_vs_prior'] = sign(primary - previous_primary)
            row['consolidated_sign_vs_prior'] = sign(consolidated - previous_consolidated)
            transitions.append({'date': row['date'], 'primary_sign': row['primary_sign_vs_prior'],
                                'consolidated_sign': row['consolidated_sign_vs_prior'],
                                'same_sign': row['primary_sign_vs_prior'] == row['consolidated_sign_vs_prior']})
        previous_primary, previous_consolidated = primary, consolidated

    paired = [r for r in rows if r['primary_close_usd'] is not None and r['consolidated_close_usd'] is not None]
    differences = [r for r in paired if r['primary_close_usd'] != r['consolidated_close_usd']]
    max_abs_bps = max((abs(r['close_difference_bps_vs_consolidated']) for r in paired), default=None)
    summary = {
        'dataset': 'VKR_S08_ANNUAL_CTA_2026-12-02', 'dataset_archive_sha256': file_sha256(archive_path),
        'cta_result_sha256': sha256(cta_bytes).hexdigest(),
        'parser_revision': PARSER_REVISION, 'parser_source_sha256': PARSER_SHA256,
        'archive_raw_member_hashes_verified': len([r for r in rows if r['status'] == 'verified']),
        'sessions': len(rows), 'first_session': rows[0]['date'], 'last_session': rows[-1]['date'],
        'paired_positive_closes': len(paired),
        'missing_primary_or_consolidated_dates': [r['date'] for r in rows if r not in paired],
        'duplicate_definition': 'Повтор ключа (тип сообщения, рынок, время) для SPY в одном дне',
        'duplicate_days': duplicate_keys,
        'spy_raw_message_counts': raw_totals,
        'different_close_dates': [r['date'] for r in differences],
        'max_abs_close_difference_bps': max_abs_bps,
        'adjacent_completed_transitions': len(transitions),
        'same_direction_transitions': sum(t['same_sign'] for t in transitions),
        'different_direction_transitions': [t for t in transitions if not t['same_sign']],
        'price_available_before_decision_proven': False,
        'three_scenario_calibration_performed': False,
    }
    return summary, rows


def sign(value):
    return 1 if value > 0 else -1 if value < 0 else 0


def count_spy_keys(body):
    import csv
    from collections import Counter
    from io import BytesIO
    source = BytesIO(body)
    banner, header = source.readline(), source.readline()
    names = next(csv.reader([header.decode('ascii')]))
    col = {name: names.index(name) for name in names}
    counts, kinds = Counter(), Counter()
    for line in source:
        if b',SPY,' not in line:
            continue
        f = next(csv.reader([line.decode('ascii')]))
        kind = f[col['Msg Cat/Type']]
        if f[col['instrumentType']] != 'Equity' or kind not in {
                'ConsolidatedEODSummary', 'FractionalConsolidatedEODSummary',
                'ParticipantEODSummary', 'FractionalParticipantEODSummary'}:
            continue
        kind = 'consolidated' if 'Consolidated' in kind else 'participant'
        market, when = f[col['partiId']], f[col['TransTime']]
        counts[(kind, market, when)] += 1
        kinds[kind] += 1
    return sum(n - 1 for n in counts.values() if n > 1), kinds


def render(summary, rows):
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    csv_bytes = table.getvalue().encode()
    summary['csv_sha256'] = sha256(csv_bytes).hexdigest()
    return {'result.json': (json.dumps(summary, indent=2, ensure_ascii=False) + '\n').encode(),
            'marks.csv': csv_bytes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--cta-result', type=Path, default=ARTIFACTS / 'cta_result.json')
    parser.add_argument('--out', type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--date', help='Проверить только одну дату для узкого прогона')
    args = parser.parse_args()
    summary, rows = audit(args.archive, args.cta_result, args.date)
    rendered = render(summary, rows)
    if not args.check:
        args.out.mkdir(parents=True, exist_ok=True)
    for name, content in rendered.items():
        path = args.out / name
        if args.check:
            if path.read_bytes() != content:
                raise ValueError(f'Расчет не воспроизводится: {path}')
        else:
            path.write_bytes(content)
    print(json.dumps({k: summary[k] for k in ('sessions', 'paired_positive_closes',
          'different_close_dates', 'max_abs_close_difference_bps', 'adjacent_completed_transitions',
          'same_direction_transitions', 'different_direction_transitions', 'duplicate_days')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
