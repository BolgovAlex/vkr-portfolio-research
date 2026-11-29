"""Собрать R11 из проверенного R10 и зафиксированных источников."""

from argparse import ArgumentParser
from hashlib import sha1, sha256
import importlib.util
import json
from pathlib import Path
import posixpath


HERE = Path(__file__).resolve().parent
REPLAY = 'checks/post_r11'
BUILD = 'checks/r11_build'
BUILD_FILES = ('README.md', 'build.py', 'manifest.json', 'verify.py')
APPENDIX = 'M09_APPENDIX_R11.md'
DEFENSE = 'defense/DEFENSE_QA.md'
REPOSITORY = 'https://github.com/BolgovAlex/vkr-portfolio-research'


def load_base_builder():
    folder = HERE.parent / 'r10'
    if not folder.is_dir():
        folder = HERE.parent / 'r10_build'
    spec = importlib.util.spec_from_file_location('vkr_r10_builder', folder / 'build.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def reviewed_document(repo, specification):
    path = (repo / specification['path']).resolve()
    assert path.is_relative_to(repo)
    content = path.read_bytes()
    if sha256(content).hexdigest() != specification['sha256']:
        raise ValueError(f'Расхождение с согласованным документом: {path}')
    return content


def collect(repo, manifest, resolve_links):
    files = manifest['source_files']
    sources = {}
    for path, expected in files.items():
        source = (repo / path).resolve()
        assert source.is_relative_to(repo), path
        data = source.read_bytes()
        if sha1(f'blob {len(data)}\0'.encode() + data).hexdigest() != expected:
            raise ValueError(f'Расхождение с Git-отпечатком: {path}')
        if path.endswith('.md'):
            data = resolve_links(data.decode(), path, files, manifest['source_revision'], repo).encode()
        sources[f'{REPLAY}/{path}'] = data
    sources[APPENDIX] = reviewed_document(repo, manifest['release_appendix'])
    return sources


def readme_for_archive(repo, manifest, pattern):
    doc_dir = 'research/submission/r11'
    locations = {name: f'{REPLAY}/{name}' for name in manifest['source_files']}
    locations.update({manifest['release_appendix']['path']: APPENDIX,
                      manifest['release_defense_note']['path']: DEFENSE,
                      f'{doc_dir}/manifest.json': f'{BUILD}/manifest.json'})

    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith('#'):
            return match.group(0)
        path, separator, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(doc_dir, path))
        relative = posixpath.relpath(locations[target], BUILD)
        return f']({relative}{separator}{fragment})'

    return pattern.sub(relocate, (repo / doc_dir / 'README.md').read_text()).encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--base-zip', required=True, type=Path)
    parser.add_argument('--repo-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.base_zip.resolve() == args.output.resolve():
        parser.error('Укажите новый путь для выходного ZIP')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    base = load_base_builder()
    payload = base.read_base(args.base_zip, manifest['base_archive'])
    repo = args.repo_root.resolve()
    sources = collect(repo, manifest, base.resolve_links)
    sources.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in BUILD_FILES})
    sources[f'{BUILD}/README.md'] = readme_for_archive(repo, manifest, base.LINK)
    assert not (payload.keys() & sources.keys())
    payload.update(sources)
    defense = manifest['release_defense_note']
    document = reviewed_document(repo, defense).decode()
    paragraph, = (item.encode() for item in document.split('\n\n') if item.startswith(defense['heading']))
    assert sha256(paragraph).hexdigest() == defense['paragraph_sha256']
    payload[DEFENSE] = payload[DEFENSE].rstrip(b'\n') + b'\n\n' + paragraph + b'\n'
    revision = manifest['source_revision']
    notes = {
        'README.md': f'## Дополнение R11\n\n'
                     f'[Приложение к ВКР]({APPENDIX}) · [Сводка и запуск]({BUILD}/README.md) '
                     f'· [Ревизия расчетов]({REPOSITORY}/tree/{revision})\n\n'
                     f'```sh\npython3.12 -B {BUILD}/verify.py\n```',
        'STAGE_UPDATE.md': f'## Проверки, добавленные в R11\n\n'
                           f'Из сохраненных путей повторяются оценки хвоста и общий тест М05. '
                           f'В приложении приведены выводы по М05, S02, S03 и примеру Arca. '
                           f'[Приложение]({APPENDIX}) · [Повтор]({BUILD}/README.md)',
        'EXTERNAL_INPUTS.md': f'## Дополнение R11\n\n'
                              f'Для пересчета М05 используются включенные сценарные пути. Для повтора S02, '
                              f'S03 и Arca с исходного архива нужны отдельные файлы поставщиков. '
                              f'[Входы и команды]({BUILD}/README.md#внешние-входы)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + b'\n\n' + note.encode() + b'\n'
    base.write_archive(args.output, payload)
    print(f'{len(payload)} files, SHA-256 {sha256(args.output.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
