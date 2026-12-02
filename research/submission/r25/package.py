"""Собрать и проверить комплект ВКР R25 поверх R24."""

from argparse import ArgumentParser
from hashlib import file_digest
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r25_build'
OVERLAY = 'checks/post_r25'
DOCS = ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py', 'render.cjs')
CURRENT = {
    'research/submission/M09_MANUSCRIPT.md': 'M09_MANUSCRIPT.md',
    'research/submission/defense/DEFENSE_QA.md': 'defense/DEFENSE_QA.md',
    'research/submission/defense/VKR_DEFENSE.pptx': 'defense/VKR_DEFENSE.pptx',
    'research/submission/formal/README.md': 'formal/README.md',
}


def tools():
    sibling = 'r24_build' if HERE.parent.name == 'checks' else 'r24'
    spec = importlib.util.spec_from_file_location('vkr_r24_builder', HERE.parent / sibling / 'package.py')
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    renderer, source, archive = previous.tools()
    renderer.LAYERS = (previous.OVERLAY, *renderer.LAYERS)
    renderer.OVERLAY = OVERLAY
    return renderer, source, archive


def receipt(path):
    with path.open('rb') as stream:
        return {'bytes': path.stat().st_size, 'sha256': file_digest(stream, 'sha256').hexdigest()}


def build(base, repository, pdf, output, manifest):
    if output.exists():
        raise ValueError(f'Выходной архив уже существует: {output}')
    if receipt(pdf) != manifest['pdf']['file']:
        raise ValueError('PDF отличается от проверенного рендера')
    renderer, source, archive = tools()
    payload = archive.read_base(base, manifest['base_archive'])
    additions = {}
    for name, fingerprint in manifest['source_files'].items():
        original = source.source(repository, name, fingerprint)
        content = original
        if name.endswith('.md'):
            additions[f'{BUILD}/original/{name}'] = original
            content = renderer.render_markdown(original.decode(), name, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{name}'] = content
        if name in CURRENT:
            payload[CURRENT[name]] = original
    additions.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in DOCS})
    if payload.keys() & additions.keys():
        raise ValueError('Пути R25 пересекаются с базовым архивом')
    payload.update(additions)
    payload['VKR.pdf'] = pdf.read_bytes()
    front = {'README.md': f'[Состав и повтор R25]({BUILD}/README.md)',
             'STAGE_UPDATE.md': f'[Текущий срез]({OVERLAY}/research/submission/STAGE_UPDATE.md)',
             'EXTERNAL_INPUTS.md': f'[Внешние входы R25]({BUILD}/EXTERNAL.md)'}
    for name, link in front.items():
        payload[name] = f'# Редакция R25 от 2 декабря 2026 года\n\n{link}\n\n'.encode() + payload[name]
    archive.write_archive(output, payload)
    print(json.dumps({'files': len(payload), **receipt(output)}))


def evidence_status(root):
    evidence = root / OVERLAY / 'research'
    palm = json.loads((evidence / 's04_calendar_addendum/palm_beach_settlement_2013/result.json').read_bytes())
    cta = json.loads((evidence / 'algorithm_growth/annual_market_marks/cta_result.json').read_bytes())
    december = json.loads((evidence / 'algorithm_growth/auction_schedule_december/result.json').read_bytes())
    if palm['calendar_matches_by_model'] != {'frozen_candidate': 24, 'xnys_only': 22}:
        raise ValueError('Изменилась проверка календаря S04')
    if (cta['calendar_sessions'], cta['completed_transitions'], cta['primary_rows']) != (231, 230, 73504):
        raise ValueError('Изменилась сводка CTA')
    if (december['scheduled_sessions_with_nasdaq_reports'], december['scheduled_sessions_in_protocol'],
        december['nyse_and_cta']['nyse_requests'], december['nyse_and_cta']['nyse_price_equals_cta'],
        december['annual_risk_evaluated']) != (12, 13, 301, 271, False):
        raise ValueError('Изменилась проверка декабрьских аукционов')
    return {'palm_beach': palm['calendar_matches_by_model'], 'cta_primary_marks': cta['primary_rows'],
            'december_nyse_matches': 271, 'annual_risk_evaluated': False}


def verify(root, manifest, public_inputs):
    from pypdf import PdfReader

    renderer, source, archive = tools()
    subprocess.run([sys.executable, '-B', 'checks/r24_build/package.py', 'verify'], cwd=root, check=True)
    inherited = {file.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for file in (root / layer).rglob('*') if file.is_file()}
    docs = [HERE / name for name in ('README.md', 'EXTERNAL.md')]
    for name, fingerprint in manifest['source_files'].items():
        path = root / OVERLAY / name
        if name.endswith('.md'):
            original = source.source(HERE / 'original', name, fingerprint)
            rendered = renderer.render_markdown(original.decode(), name, manifest, inherited, archive).encode()
            if path.read_bytes() != rendered:
                raise ValueError(f'Отличается текст в архиве: {name}')
            docs.append(path)
        else:
            source.source(root / OVERLAY, name, fingerprint)
        if name in CURRENT:
            source.source(root, CURRENT[name], fingerprint)
    docs.extend(root / path for path in CURRENT.values() if path.endswith('.md'))
    for document in docs:
        for match in archive.LINK.finditer(document.read_text()):
            url = urlparse(match.group(1))
            if not url.scheme and url.path:
                target = (document.parent / unquote(url.path)).resolve()
                if not target.is_relative_to(root) or not target.exists():
                    raise ValueError(f'Нет цели ссылки в {document.name}: {url.path}')
    pdf = root / 'VKR.pdf'
    if receipt(pdf) != manifest['pdf']['file']:
        raise ValueError('Изменился PDF')
    pages = PdfReader(pdf).pages
    text = ' '.join(' '.join(page.extract_text() for page in pages).split())
    markers = ('24 операций', '22 из 24', '230 из 252', '73 504', '327 из 478',
               '301 ответ NYSE', '271 положительная', 'Описание применения генеративной модели')
    if len(pages) != manifest['pdf']['pages'] or not all(mark in text for mark in markers):
        raise ValueError('Результаты или раздел об ИИ не найдены в PDF')
    verify_slides(root / 'defense/VKR_DEFENSE.pptx')
    if public_inputs:
        verify_public_inputs(public_inputs, manifest)
    print(json.dumps({**evidence_status(root), 'pdf_pages': len(pages),
                      'source_files': len(manifest['source_files'])}, ensure_ascii=False))


def verify_slides(path):
    from xml.etree import ElementTree
    from zipfile import ZipFile

    with ZipFile(path) as archive:
        slides = [f'ppt/slides/slide{i}.xml' for i in range(1, 11)]
        if not set(slides).issubset(archive.namelist()):
            raise ValueError('Не найдены слайды защиты')
        slide = ElementTree.fromstring(archive.read(slides[-1]))
    names = {'a': 'http://schemas.openxmlformats.org/drawingml/2006/main'}
    text = ' '.join(element.text or '' for element in slide.findall('.//a:t', names))
    if '227 из 252' in text or not all(mark in text for mark in ('01.12.2026', '230 из 252')):
        raise ValueError('На слайде 10 устарел срез годового окна')


def verify_public_inputs(directory, manifest):
    import csv
    import gzip
    from io import TextIOWrapper
    from zipfile import ZipFile

    for name, expected in manifest['public_source_archives'].items():
        if receipt(directory / name) != expected:
            raise ValueError(f'Отличается внешний архив {name}')
    with ZipFile(directory / manifest['cta_source_archive']) as archive:
        with archive.open('result/cta_marks.csv.gz') as member:
            with TextIOWrapper(gzip.GzipFile(fileobj=member), encoding='utf-8') as stream:
                rows = [(row['symbol'], row['primary_close_usd']) for row in csv.DictReader(stream)]
    primary_symbols = {symbol for symbol, price in rows if price}
    if len(primary_symbols) != 327 or sum(bool(price) for _, price in rows) != 73504:
        raise ValueError('Изменилось покрытие положительных цен CTA')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--pdf', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--public-inputs', type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.pdf, args.output, manifest)
    else:
        verify(HERE.parents[1], manifest, args.public_inputs)
