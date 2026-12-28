"""Сборка комплекта ВКР и проверка его источников и приложений."""

from argparse import ArgumentParser
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from urllib.parse import quote, unquote
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r26_build'
OVERLAY = 'checks/post_r26'
SCIENCE = 'research/algorithm_growth/annual_joint_caps/information_series'
FRONT = {
    'research/submission/M09_MANUSCRIPT.md': 'M09_MANUSCRIPT.md',
    'research/submission/defense/DEFENSE_QA.md': 'defense/DEFENSE_QA.md',
    'research/submission/defense/VKR_DEFENSE.pptx': 'defense/VKR_DEFENSE.pptx',
    'research/submission/formal/README.md': 'formal/README.md',
}
LINK = re.compile(r'\]\(([^)]+)\)')


def previous_tools():
    sibling = 'r25_build' if HERE.parent.name == 'checks' else 'r25'
    spec = importlib.util.spec_from_file_location('vkr_r25_builder', HERE.parent / sibling / 'package.py')
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    renderer, _, archive = previous.tools()
    return (previous.OVERLAY, *renderer.LAYERS), archive


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def safe_relative(name):
    path = PurePosixPath(name)
    return name and '\\' not in name and not path.is_absolute() and '..' not in path.parts and path.as_posix() == name


def checked_file(path, fingerprint):
    data = path.read_bytes()
    if sha256(data) != fingerprint:
        raise ValueError(f'Отпечаток отличается: {path}')
    return data


def rebased(text, source, destination, manifest, archive_paths, layers, repository):
    def replace(match):
        relative, separator, fragment = match.group(1).partition('#')
        if not relative or relative.startswith('mailto:') or '://' in relative:
            return match.group(0)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(relative)))
        if not safe_relative(target):
            raise ValueError(f'Путь выходит за корень репозитория: {source}, {relative}')
        matches = [FRONT.get(target), f'{OVERLAY}/{target}', *(f'{layer}/{target}' for layer in layers)]
        if target == 'research/submission/formal/VKR_TITLE_RU_DRAFT.docx':
            matches.insert(0, 'formal/VKR_TITLE_RU_DRAFT.docx')
        for candidate in filter(None, matches):
            if candidate in archive_paths:
                path = posixpath.relpath(candidate, posixpath.dirname(destination) or '.')
                return f']({quote(path)}{separator}{fragment})'
        kind = 'tree' if relative.endswith('/') else 'blob'
        return f"]({repository}/{kind}/{manifest['source_revision']}/{quote(target)}{separator}{fragment})"

    return LINK.sub(replace, text)


def build(base, repository, pdf, output, manifest):
    if output.exists():
        raise ValueError(f'Выходной архив уже существует: {output}')
    layers, archive = previous_tools()
    payload = archive.read_base(base, manifest['base_archive'])
    sources = {}
    for path, fingerprint in manifest['sources'].items():
        if not safe_relative(path):
            raise ValueError(f'Неожиданный путь: {path}')
        sources[path] = checked_file(repository / path, fingerprint)
    new_paths = {f'{OVERLAY}/{name}' for name in sources}
    all_paths = payload.keys() | new_paths | set(FRONT.values())
    for name, data in sources.items():
        destination = f'{OVERLAY}/{name}'
        if name.endswith('.md'):
            payload[f'{BUILD}/original/{name}'] = data
            rendered = rebased(data.decode(), name, destination, manifest, all_paths, layers, archive.REPOSITORY)
            payload[destination] = rendered.encode()
            if name in FRONT:
                rendered = rebased(data.decode(), name, FRONT[name], manifest, all_paths, layers, archive.REPOSITORY)
                payload[FRONT[name]] = rendered.encode()
        else:
            payload[destination] = data
            if name in FRONT:
                payload[FRONT[name]] = data
        if name.startswith(f'{SCIENCE}/'):
            suffix = name.removeprefix(f'{SCIENCE}/')
            payload[f'checks/annual_joint_caps/information_series/{suffix}'] = data
    manuscript = payload['M09_MANUSCRIPT.md'].decode()
    for language, header in (('RU', 'Аннотация'), ('EN', 'Abstract')):
        body = manuscript.split(f'\n## {header}\n', 1)[1].split('\n## ', 1)[0].strip()
        if len(body) != manifest['abstracts'][language] or len(body) > 2000:
            raise ValueError(f'Аннотация {language} отличается от принятой')
        payload[f'formal/ABSTRACT_{language}.txt'] = f'{body}\n'.encode()
    payload['VKR.pdf'] = checked_file(pdf, manifest['pdf']['sha256'])
    for name in ('README.md', 'manifest.json', 'package.py', 'replay_inputs.py', 'replay_inputs_extra.json'):
        payload[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    root_links = {
        'README.md': f'[Состав и повтор R26]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Актуальный статус]({OVERLAY}/research/submission/STAGE_UPDATE.md)',
        'EXTERNAL_INPUTS.md': f'[Входы и ограничения R26]({BUILD}/README.md#внешние-входы)',
    }
    for key, link in root_links.items():
        payload[key] = f'# Редакция R26\n\n{link}\n\n'.encode() + payload[key]
    archive.write_archive(output, payload)
    print(json.dumps({'files': len(payload), 'sha256': sha256(output.read_bytes())}))


def verify(root, manifest, inputs_dir):
    from pypdf import PdfReader

    checksums = dict(line.split('  ', 1)[::-1] for line in (root / 'SHA256SUMS').read_text().splitlines())
    for name, fingerprint in checksums.items():
        if not safe_relative(name):
            raise ValueError(f'Путь вне архива: {name}')
        checked_file(root / name, fingerprint)
    for name, fingerprint in manifest['sources'].items():
        source = f'{BUILD}/original/{name}' if name.endswith('.md') else f'{OVERLAY}/{name}'
        if checksums[source] != fingerprint:
            raise ValueError(f'Исходник не совпадает с манифестом: {name}')
    for language, length in manifest['abstracts'].items():
        if len((root / f'formal/ABSTRACT_{language}.txt').read_text().rstrip('\n')) != length:
            raise ValueError(f'Изменилась аннотация {language}')
    for path in ('M09_MANUSCRIPT.md', 'defense/DEFENSE_QA.md', 'formal/README.md'):
        for match in LINK.finditer((root / path).read_text()):
            link = match.group(1).split('#', 1)[0]
            if link and not link.startswith('mailto:') and '://' not in link:
                resolved = (root / Path(path).parent / unquote(link)).resolve()
                if not resolved.is_relative_to(root) or not resolved.is_file():
                    raise ValueError(f'Неразрешенная внутренняя ссылка: {path}, {link}')
    pdf = root / 'VKR.pdf'
    if checksums['VKR.pdf'] != manifest['pdf']['sha256']:
        raise ValueError('PDF отличается от принятой версии')
    pages = PdfReader(pdf).pages
    text = ' '.join(' '.join(page.extract_text().split()) for page in pages)
    if len(pages) != manifest['pdf']['pages'] or not all(mark in text for mark in manifest['pdf']['markers']):
        raise ValueError('Пропали ключевые числа, рисунок или обязательный раздел PDF')
    uri_targets = set()
    for page in pages:
        for ref in page.get('/Annots', []):
            action = ref.get_object().get('/A', {})
            if '/URI' in action:
                uri_targets.add(action['/URI'])
    if not set(manifest['pdf']['required_links']) <= uri_targets or not any(page.images for page in pages):
        raise ValueError('В PDF отсутствуют проверяемые ссылки или рисунок')
    deck = root / 'defense/VKR_DEFENSE.pptx'
    if checksums['defense/VKR_DEFENSE.pptx'] != manifest['sources']['research/submission/defense/VKR_DEFENSE.pptx']:
        raise ValueError('Изменились слайды защиты')
    with ZipFile(deck) as slides:
        if slides.testzip() is not None or not slides.read('ppt/embeddings/chart-data-snapshot-001.xlsx'):
            raise ValueError('Повреждена книга данных диаграммы')
    verified_inputs = 0
    if inputs_dir is not None:
        for name, receipt in manifest['replay_archives'].items():
            path = inputs_dir / name
            with path.open('rb') as stream:
                fingerprint = hashlib.file_digest(stream, 'sha256').hexdigest()
            if path.stat().st_size != receipt['bytes'] or fingerprint != receipt['sha256']:
                raise ValueError(f'Архив входов отличается: {name}')
            verified_inputs += 1
    print(json.dumps({'files_verified': len(checksums), 'pdf_pages': len(pages), 'replay_archives': verified_inputs}))


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    assemble = commands.add_parser('build')
    for option in ('base-zip', 'repo-root', 'pdf', 'output'):
        assemble.add_argument(f'--{option}', type=Path, required=True)
    check = commands.add_parser('verify')
    check.add_argument('--root', type=Path, default=HERE.parents[1])
    check.add_argument('--replay-inputs-dir', type=Path)
    args = parser.parse_args()
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.pdf, args.output, manifest)
    else:
        verify(args.root.resolve(), manifest, args.replay_inputs_dir)


if __name__ == '__main__':
    main()
