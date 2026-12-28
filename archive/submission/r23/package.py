"""Собрать R23 из проверенного R22 и повторить доступные контрольные расчеты."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r23_build'
OVERLAY = 'checks/post_r23'
INSTRUCTIONS = ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py')


def tools():
    folder = HERE.parent / ('r22_build' if HERE.parent.name == 'checks' else 'r22')
    spec = importlib.util.spec_from_file_location('vkr_r22_builder', folder / 'package.py')
    r22 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r22)
    renderer, source, archive = r22.supporting_tools()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = ('checks/post_r22', *renderer.LAYERS)
    return renderer, source, archive


def build(base, repository, output, manifest):
    if base.resolve() == output.resolve():
        raise ValueError('Для R23 нужен отдельный путь')
    renderer, source, archive = tools()
    payload = archive.read_base(base, manifest['base_archive'])
    additions = {}
    for name, digest in manifest['source_files'].items():
        data = source.source(repository, name, digest)
        if name.endswith('.md'):
            additions[f'{BUILD}/original/{name}'] = data
            data = renderer.render_markdown(data.decode(), name, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{name}'] = data
    additions.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in INSTRUCTIONS})
    if payload.keys() & additions.keys():
        raise ValueError('Файлы R23 пересекаются с R22')
    payload.update(additions)
    notes = {
        'README.md': f'[Состав и повтор R23]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Последние проверенные сведения]({BUILD}/README.md#результаты-в-комплекте)',
        'EXTERNAL_INPUTS.md': f'[Внешние входы R23]({BUILD}/EXTERNAL.md)',
    }
    for name, note in notes.items():
        payload[name] = f'# Редакция R23 от 30 ноября 2026 года\n\n{note}\n\n'.encode() + payload[name]
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {sha256(output.read_bytes()).hexdigest()}')


def evidence_status(root, workspace):
    strict = root / 'checks/post_r22/research/completion/m06_reserved_release_review/by_month.csv'
    with strict.open(newline='') as stream:
        months = list(csv.DictReader(stream))
    width = workspace / 'research/s02_reconciled_coverage/calendar_coverage.csv'
    with width.open(newline='') as stream:
        early = [r for r in csv.DictReader(stream) if r['early_candle_after_eodhd']]
    aapl = json.loads((workspace / 'research/s02_extension_1990/eodhd_aapl/result.json').read_text())
    venues = json.loads((workspace / 'research/completion/s01_nyse_historical_halts/evidence.json').read_text())
    s06 = json.loads((workspace / 'research/frozen_market_replay/s06_numeric_environment/result.json').read_text())
    gates = json.loads((workspace / 'research/algorithm_growth/round6/fractional_right_terms/result.json').read_text())
    admitted_s01 = sum(int(row['strict_execution_cash_paths']) > 0 for row in months)
    admitted_s02 = sum(int(row['early_candle_after_eodhd']) >= aapl['minimum_names'] for row in early)
    matching_npz = sum(record['windows_zip_matches_original'] for item in s06['examples'].values()
                       for record in item['archives'].values())
    if (len(months), admitted_s01, len(early), admitted_s02) != (48, 0, 120, aapl['admitted_months_after']):
        raise ValueError('Сводка допуска отличается от закрепленных календарей')
    if sha256(strict.read_bytes()).hexdigest() != venues['strict_reference_sha256']:
        raise ValueError('Сверка остановок относится к другому выпуску S01')
    return {'strict_s01': [admitted_s01, len(months)], 'early_s02': [admitted_s02, len(early)],
            'new_aapl_issue_months': aapl['added_issue_months'],
            'S06_byte_equal_scores': s06['development_score_rows_identical'],
            'S06_matching_legacy_archives': matching_npz,
            'strict_s09': [gates['existing_coverage']['fully_admitted_windows'], gates['existing_coverage']['total_windows']]}


def verify(root, manifest, settlement_pdfs):
    renderer, source, archive = tools()
    subprocess.run([sys.executable, '-B', 'checks/r22_build/package.py', 'verify'], cwd=root, check=True)
    inherited = {path.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for path in (root / layer).rglob('*') if path.is_file()}
    docs = [HERE / name for name in ('README.md', 'EXTERNAL.md')]
    for name, digest in manifest['source_files'].items():
        if name.endswith('.md'):
            original = source.source(HERE / 'original', name, digest)
            expected = renderer.render_markdown(original.decode(), name, manifest, inherited, archive).encode()
            document = root / OVERLAY / name
            if document.read_bytes() != expected:
                raise ValueError(f'Текст в комплекте отличается: {name}')
            docs.append(document)
        else:
            source.source(root / OVERLAY, name, digest)
    for document in docs:
        for match in archive.LINK.finditer(document.read_text()):
            link = urlparse(match.group(1))
            if not link.scheme and link.path:
                target = (document.parent / unquote(link.path)).resolve()
                if not target.is_relative_to(root) or not target.exists():
                    raise ValueError(f'Нет цели ссылки: {document.relative_to(root)} → {link.path}')

    workspace = root / OVERLAY
    fractional = 'research.algorithm_growth.round6.fractional_right_terms.run'
    subprocess.run([sys.executable, '-B', '-m', fractional, '--check'], cwd=workspace, check=True)
    if settlement_pdfs:
        settlement = 'research.s04_calendar_addendum.trade_settlement_statements.audit'
        subprocess.run([sys.executable, '-B', '-m', settlement, '--raw', str(settlement_pdfs.resolve()), '--check'],
                       cwd=workspace, check=True)
    print(json.dumps(evidence_status(root, workspace), ensure_ascii=False))
    print(f'R23 - {len(manifest["source_files"])} исходников на {manifest["source_revision"][:7]}')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--settlement-pdfs', type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.output, manifest)
    else:
        verify(HERE.parents[1], manifest, args.settlement_pdfs)
