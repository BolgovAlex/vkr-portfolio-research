"""Собрать R24 из принятого R23 и сверить обновленные свидетельства S01."""

from argparse import ArgumentParser
from collections import Counter
import csv
from hashlib import file_digest
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r24_build'
OVERLAY = 'checks/post_r24'
INSTRUCTIONS = ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py')


def tools():
    sibling = 'r23_build' if HERE.parent.name == 'checks' else 'r23'
    spec = importlib.util.spec_from_file_location('vkr_r23_builder', HERE.parent / sibling / 'package.py')
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    renderer, source, archive = previous.tools()
    renderer.LAYERS = (previous.OVERLAY, *renderer.LAYERS)
    renderer.OVERLAY = OVERLAY
    return renderer, source, archive


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def build(base, repository, output, manifest):
    if base.resolve() == output.resolve():
        raise ValueError('Для R24 нужен отдельный путь')
    renderer, source, archive = tools()
    payload = archive.read_base(base, manifest['base_archive'])
    additions = {}
    for name, hash_ in manifest['source_files'].items():
        data = source.source(repository, name, hash_)
        if name.endswith('.md'):
            additions[f'{BUILD}/original/{name}'] = data
            data = renderer.render_markdown(data.decode(), name, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{name}'] = data
    additions.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in INSTRUCTIONS})
    if payload.keys() & additions.keys():
        raise ValueError('Пересекаются имена исходников и основного комплекта')
    payload.update(additions)
    notes = {
        'README.md': f'[Состав и проверка R24]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Новые свидетельства S01]({BUILD}/README.md#свидетельства-s01)',
        'EXTERNAL_INPUTS.md': f'[Закрепленные внешние входы R24]({BUILD}/EXTERNAL.md)',
    }
    for name, note in notes.items():
        payload[name] = f'# Редакция R24 от 30 ноября 2026 года\n\n{note}\n\n'.encode() + payload[name]
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {digest(output)}')


def read_rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def check_evidence(root):
    completion = root / OVERLAY / 'research/completion'
    anchor = completion / 's01_krs_quarterly_anchors'
    funds = completion / 's01_oct23_fund_prices'
    cross = completion / 's01_cross_volume_price_checks'
    anchors = read_rows(anchor / 'by_issue.csv')
    anchor_status = Counter(r['status'] for r in anchors)
    anchor_result = json.loads((anchor / 'result.json').read_bytes())
    if len(anchors) != anchor_result['issue_signal_rows'] or anchor_status != anchor_result['issues_by_observed_price_status']:
        raise ValueError('Разошлись квартальные строки и итог по ним')
    pilot = json.loads((funds / 'result.json').read_bytes())['pilot']
    sessions = read_rows(funds / 'by_session.csv')
    if (len(sessions), sum(int(r['ivv_cta_equal']) for r in sessions)) != (24, pilot['counts']['ivv_cta_equal']):
        raise ValueError('Разошлись дневные строки и итог октября 2023')
    priced = read_rows(cross / 'by_issue_date.csv')
    priced_result = json.loads((cross / 'result.json').read_bytes())
    official = [r for r in priced if r['no_cp_usd']]
    mismatch = [r for r in official if r['funds_equal_to_no_cp'] == 'False']
    if (len(priced), len({(r['session'], r['security_id']) for r in priced}), len(official), len(mismatch)) != (
            priced_result['dated_issues_with_positive_cross']['positive_volume'],
            priced_result['dated_issues_with_positive_cross']['positive_volume'],
            priced_result['dated_issues_with_positive_cross']['official_no_cp'],
            len(priced_result['fund_no_cp_differences'])):
        raise ValueError('Разошлись датированное сопоставление объема и цен и итог по нему')
    strict = read_rows(root / 'checks/post_r22/research/completion/m06_reserved_release_review/by_month.csv')
    admitted = sum(int(row['strict_execution_cash_paths']) > 0 for row in strict)
    if (admitted, len(strict), priced_result['model_postings_added']) != (0, 48, 0):
        raise ValueError('Новые проверки не должны менять базовый допуск или проводки')
    return {'strict_S01': [admitted, len(strict)], 'quarterly_anchors': len(anchors),
            'exact_KRS_CTA': anchor_status['exact_price_match'], 'oct23_diagnostic_paths': pilot['by_issue_path'],
            'positive_cross_pairs': len(priced), 'official_NOCP_pairs': len(official),
            'different_fund_NOCP_pairs': len(mismatch)}


def verify(root, manifest, public_inputs):
    renderer, source, archive = tools()
    subprocess.run([sys.executable, '-B', 'checks/r23_build/package.py', 'verify'], cwd=root, check=True)
    inherited = {path.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for path in (root / layer).rglob('*') if path.is_file()}
    docs = [HERE / 'README.md', HERE / 'EXTERNAL.md']
    for name, hash_ in manifest['source_files'].items():
        path = root / OVERLAY / name
        if name.endswith('.md'):
            original = source.source(HERE / 'original', name, hash_)
            rendered = renderer.render_markdown(original.decode(), name, manifest, inherited, archive).encode()
            if path.read_bytes() != rendered:
                raise ValueError(f'Текст в комплекте отличается: {name}')
            docs.append(path)
        else:
            source.source(root / OVERLAY, name, hash_)
    for path in docs:
        for match in archive.LINK.finditer(path.read_text()):
            link = urlparse(match.group(1))
            if not link.scheme and link.path:
                target = (path.parent / unquote(link.path)).resolve()
                if not target.is_relative_to(root) or not target.exists():
                    raise ValueError(f'Нет цели ссылки: {path.relative_to(root)} → {link.path}')
    if public_inputs:
        for name, receipt in manifest['public_source_archives'].items():
            path = public_inputs / name
            if (path.stat().st_size, digest(path)) != (receipt['bytes'], receipt['sha256']):
                raise ValueError(f'Отличается внешний комплект {name}')
    print(json.dumps(check_evidence(root), ensure_ascii=False))
    print(f'R24 - {len(manifest["source_files"])} исходников на {manifest["source_revision"][:7]}')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--public-inputs', type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.output, manifest)
    else:
        verify(HERE.parents[1], manifest, args.public_inputs)
