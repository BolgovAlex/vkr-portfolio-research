"""Build the R10 review package from the checked R9 and repository sources."""

from argparse import ArgumentParser
from hashlib import sha1, sha256
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
REPOSITORY = 'https://github.com/BolgovAlex/vkr-portfolio-research'
REPLAY = 'checks/post_r9'
BUILD = 'checks/r10_build'
LINK = re.compile(r'\]\(([^)]+)\)')


def read_base(path, specification):
    assert sha256(path.read_bytes()).hexdigest() == specification['sha256'], path
    with ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)) == specification['files']
        for name in names:
            member = PurePosixPath(name)
            assert not member.is_absolute() and '..' not in member.parts and not name.endswith('/')
            assert member.as_posix() == name and '\\' not in name, name
        assert archive.testzip() is None
        payload = {name: archive.read(name) for name in names}
    recorded = dict(line.split('  ', 1)[::-1] for line in payload['SHA256SUMS'].decode().splitlines())
    assert recorded == {name: sha256(data).hexdigest() for name, data in payload.items() if name != 'SHA256SUMS'}
    return payload


def resolve_links(text, source, bundled, revision, repo):
    def replace(match):
        url = match.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            return match.group(0)
        relative, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), relative))
        if target in bundled:
            return match.group(0)
        path = (repo / target).resolve()
        assert path.is_relative_to(repo) and path.exists(), (source, url)
        kind = 'tree' if path.is_dir() else 'blob'
        return f']({REPOSITORY}/{kind}/{revision}/{quote(target)}{marker}{fragment})'

    return LINK.sub(replace, text)


def collect_sources(repo, specification):
    paths = specification['source_files']
    bundled = {}
    for path, expected in paths.items():
        source = (repo / path).resolve()
        assert source.is_relative_to(repo), path
        data = source.read_bytes()
        header = f'blob {len(data)}\0'.encode('ascii')
        assert sha1(header + data).hexdigest() == expected, path
        if path.endswith('.md'):
            data = resolve_links(data.decode(), path, paths, specification['source_revision'], repo).encode()
        bundled[f'{REPLAY}/{path}'] = data
    return bundled


def append_notes(payload, revision):
    evidence = f'{REPLAY}/research'
    notes = {
        'README.md': f'## Дополнение R10\n\nОтдельный слой проверок по [ревизии {revision[:12]}]'
                     f'({REPOSITORY}/tree/{revision}). [Сводка и запуск]({BUILD}/README.md)\n\n'
                     f'```sh\npython3 -B {BUILD}/verify.py\n```',
        'STAGE_UPDATE.md': '## Проверки, добавленные после R9\n\n'
                           f'- М04 - разложены 253 дневных изменения NAV на разработочном окне 2020. '
                           f'[Счет и разложение]({evidence}/completion/m04_kelly_pair/nav_attribution.md)\n'
                           f'- S01 - получены границы исполнения при фиксированной цене аукциона. '
                           f'В учете разделены фиксированные и условные требования WBA и ABMD. '
                           f'Строгий допуск 0 из 48. [Доказательство]({evidence}/completion/s01_auction_fill_identification/README.md) '
                           f'· [Учет прав]({evidence}/completion/s01_identity_continuity/contingent_rights.md) '
                           f'· [Каналы данных]({evidence}/completion/s01_48_source_admission/vendor_access.md)\n'
                           f'- S02 - из 39 проверенных окон после вычета пересечений только два условно достигают 200 выпусков '
                           f'при общей отсечке. Строгий допуск 46 из 120. '
                           f'[Расчет]({evidence}/s02_extension_1990/finnhub_window_overlap.md)',
        'EXTERNAL_INPUTS.md': '## Дополнение R10\n\n'
                              f'Для повтора S02 нужны 50 зафиксированных минутных Parquet, каталог ревизии источника, '
                              f'ранние входы S02 и два файла построчной сверки WIKI и CMU. '
                              f'[Список, контрольные суммы и команды]({evidence}/s02_extension_1990/finnhub_window_overlap.md)\n\n'
                              f'Из корня распакованного архива сначала перейдите в каталог расчета\n\n'
                              f'```sh\ncd {REPLAY}\n```\n\n'
                              f'Из этого каталога выполните команды Python и cmp из пояснения Finnhub. '
                              f'Отдельная настройка PYTHONPATH не требуется\n\n'
                              f'Квитанции каналов S01 описывают архивный каталог и ответы без авторизации. '
                              f'[Сведения о доступе]({evidence}/completion/s01_48_source_admission/vendor_access.md)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + b'\n\n' + note.encode() + b'\n'


def write_archive(destination, payload):
    payload['SHA256SUMS'] = ''.join(
        f'{sha256(data).hexdigest()}  {name}\n' for name, data in sorted(payload.items()) if name != 'SHA256SUMS'
    ).encode()
    with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with ZipFile(temporary, 'w', ZIP_DEFLATED, compresslevel=9) as archive:
            for name, data in sorted(payload.items()):
                entry = ZipInfo(name, date_time=(2026, 11, 29, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(temporary) as archive:
            assert archive.testzip() is None
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--base-zip', required=True, type=Path)
    parser.add_argument('--repo-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    assert args.base_zip.resolve() != args.output.resolve()
    specification = json.loads((HERE / 'manifest.json').read_bytes())
    payload = read_base(args.base_zip, specification['base_archive'])
    sources = collect_sources(args.repo_root.resolve(), specification)
    sources.update({f'{BUILD}/{name}': (HERE / name).read_bytes()
                    for name in ('README.md', 'build.py', 'manifest.json', 'verify.py')})
    assert not (payload.keys() & sources.keys())
    payload.update(sources)
    append_notes(payload, specification['source_revision'])
    write_archive(args.output, payload)
    print(f'{len(payload)} files, SHA-256 {sha256(args.output.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
