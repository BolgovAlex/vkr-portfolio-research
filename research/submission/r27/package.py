"""Сборка отдельной редакции R27 поверх принятого комплекта R26."""

from argparse import ArgumentParser
import importlib.util
import json
from pathlib import Path
from urllib.parse import unquote


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r27_build'
OVERLAY = 'checks/post_r27'


def previous():
    sibling = 'r26_build' if HERE.parent.name == 'checks' else 'r26'
    spec = importlib.util.spec_from_file_location('vkr_r26_builder', HERE.parent / sibling / 'package.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(base, repository, pdf, output, manifest):
    if output.exists():
        raise ValueError(f'Выходной архив уже существует: {output}')
    helper = previous()
    inherited, archive = helper.previous_tools()
    payload = archive.read_base(base, manifest['base_archive'])
    current = {f'{OVERLAY}/{name}' for name in manifest['sources']}
    known = payload.keys() | current
    layers = (OVERLAY, helper.OVERLAY, *inherited)
    for name, fingerprint in manifest['sources'].items():
        if not helper.safe_relative(name):
            raise ValueError(f'Некорректный исходный путь: {name}')
        source = helper.checked_file(repository / name, fingerprint)
        destination = f'{OVERLAY}/{name}'
        if name.endswith('.md'):
            payload[f'{BUILD}/original/{name}'] = source
            content = source.decode()
            for path in (destination, helper.FRONT.get(name)):
                if path:
                    payload[path] = helper.rebased(content, name, path, manifest, known, layers, archive.REPOSITORY).encode()
        else:
            payload[destination] = source
    payload['VKR.pdf'] = helper.checked_file(pdf, manifest['pdf']['sha256'])
    for name in ('README.md', 'manifest.json', 'package.py'):
        payload[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    for name, target in (('README.md', f'{BUILD}/README.md'),
                         ('STAGE_UPDATE.md', f'{OVERLAY}/research/submission/STAGE_UPDATE.md')):
        payload[name] = f'# Редакция R27\n\n[Изменения и проверка]({target})\n\n'.encode() + payload[name]
    archive.write_archive(output, payload)
    print(json.dumps({'files': len(payload), 'sha256': helper.sha256(output.read_bytes())}))


def verify(root, manifest):
    from pypdf import PdfReader

    helper = previous()
    sums = dict(line.split('  ', 1)[::-1] for line in (root / 'SHA256SUMS').read_text().splitlines())
    for name, fingerprint in sums.items():
        if not helper.safe_relative(name):
            raise ValueError(f'Путь вне архива: {name}')
        helper.checked_file(root / name, fingerprint)
    for name, fingerprint in manifest['sources'].items():
        position = f'{BUILD}/original/{name}' if name.endswith('.md') else f'{OVERLAY}/{name}'
        if sums[position] != fingerprint:
            raise ValueError(f'Изменился исходник: {name}')
    for name, fingerprint in manifest['preserved_members'].items():
        if sums[name] != fingerprint:
            raise ValueError(f'Изменился принятый файл R26: {name}')

    if sums['VKR.pdf'] != manifest['pdf']['sha256']:
        raise ValueError('Итоговый PDF отличается')
    pages = PdfReader(root / 'VKR.pdf').pages
    words = ' '.join(' '.join(page.extract_text().split()) for page in pages)
    if len(pages) != manifest['pdf']['pages'] or not all(mark in words for mark in manifest['pdf']['markers']):
        raise ValueError('Пропало численное свидетельство или обязательный раздел PDF')
    links = {ref.get_object().get('/A', {}).get('/URI') for page in pages for ref in page.get('/Annots', [])}
    if not set(manifest['pdf']['required_links']) <= links:
        raise ValueError('В PDF отсутствуют ссылки на расчет HP')
    for name in ('M09_MANUSCRIPT.md', 'defense/DEFENSE_QA.md'):
        for match in helper.LINK.finditer((root / name).read_text()):
            link = match.group(1).partition('#')[0]
            if link and not link.startswith('mailto:') and '://' not in link:
                local = (root / Path(name).parent / unquote(link)).resolve()
                if not local.is_relative_to(root) or not local.is_file():
                    raise ValueError(f'Ссылка не разрешается: {name}, {link}')
    print(json.dumps({'files_verified': len(sums), 'pdf_pages': len(pages)}))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    assemble = commands.add_parser('build')
    for name in ('base-zip', 'repo-root', 'pdf', 'output'):
        assemble.add_argument(f'--{name}', type=Path, required=True)
    check = commands.add_parser('verify')
    check.add_argument('--root', type=Path, default=HERE.parents[1])
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.pdf, args.output, manifest)
    else:
        verify(args.root.resolve(), manifest)
