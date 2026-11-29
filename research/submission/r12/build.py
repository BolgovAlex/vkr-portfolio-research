"""Собрать R12 из проверенного R11 и зафиксированных источников"""

from argparse import ArgumentParser
from hashlib import sha1, sha256
import importlib.util
import json
from pathlib import Path, PurePosixPath
import posixpath

HERE = Path(__file__).resolve().parent
REPLAY = 'checks/post_r12'
BUILD = 'checks/r12_build'
APP_DIR = 'research/completion/m08/app/'
APP_FILES = {APP_DIR + name for name in ('app.js', 'jobs.py', 'server.py', 'worker.py', 'verify_cancel.cjs')}
REPOSITORY = 'https://github.com/BolgovAlex/vkr-portfolio-research'


def load_base_builder():
    folder = HERE.parent / 'r10'
    if not folder.is_dir():
        folder = HERE.parent / 'r10_build'
    spec = importlib.util.spec_from_file_location('vkr_r10_builder', folder / 'build.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder


def blob(data):
    return sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()


def source(repo, path, expected):
    relative = PurePosixPath(path)
    if relative.is_absolute() or '..' in relative.parts or relative.as_posix() != path or '\\' in path:
        raise ValueError(f'Недопустимый путь: {path}')
    file = (repo / path).resolve()
    if not file.is_relative_to(repo):
        raise ValueError(f'Путь вне снимка: {path}')
    data = file.read_bytes()
    if blob(data) != expected:
        raise ValueError(f'Расхождение с Git-отпечатком: {path}')
    return data


def relocate_source_links(text, path, manifest, payload, repo, base):
    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            return match.group(0)
        relative, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
        if target in manifest['source_files']:
            return match.group(0)
        for prefix in ('m08', 'checks/post_r11', 'checks/post_r9'):
            archive_target = f'{prefix}/{target}'
            if archive_target in payload:
                link = posixpath.relpath(archive_target, posixpath.dirname(f'{REPLAY}/{path}'))
                return f']({link}{marker}{fragment})'
        if target == 'research/algorithm_growth/long_horizon_goal/app/README.md' and not (repo / target).exists():
            return f']({REPOSITORY}/blob/{manifest["source_revision"]}/{target}{marker}{fragment})'
        return base.resolve_links(match.group(0), path, manifest['source_files'], manifest['source_revision'], repo)
    return base.LINK.sub(relocate, text)


def readme_for_archive(repo, manifest, pattern):
    doc_dir = 'research/submission/r12'
    locations = {path: f'{REPLAY}/{path}' for path in manifest['source_files']}
    locations[f'{doc_dir}/manifest.json'] = f'{BUILD}/manifest.json'

    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith('#'):
            return match.group(0)
        path, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(doc_dir, path))
        if target not in locations:
            raise ValueError(f'Нет пути в архиве: {target}')
        return f']({posixpath.relpath(locations[target], BUILD)}{marker}{fragment})'

    return pattern.sub(relocate, (repo / doc_dir / 'README.md').read_text(encoding='utf-8')).encode()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--base-zip', required=True, type=Path)
    parser.add_argument('--repo-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.base_zip.resolve() == args.output.resolve():
        parser.error('Укажите новый путь для выходного ZIP')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    if set(manifest['app_updates']) != APP_FILES:
        raise ValueError('Ожидаются пять согласованных файлов приложения')
    base = load_base_builder()
    payload = base.read_base(args.base_zip, manifest['base_archive'])
    repo = args.repo_root.resolve()
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source(repo, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = relocate_source_links(data.decode(), path, manifest, payload, repo, base).encode()
        additions[f'{REPLAY}/{path}'] = data
    additions.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in ('build.py', 'verify.py', 'manifest.json')})
    additions[f'{BUILD}/README.md'] = readme_for_archive(repo, manifest, base.LINK)
    if payload.keys() & additions.keys():
        raise ValueError('Новые вложения пересекаются с базовым архивом')
    payload.update(additions)
    runtime = json.loads(payload['m08/runtime.json'])
    entries = {item['path']: item for item in runtime['files']}
    if len(entries) != len(runtime['files']):
        raise ValueError('Повтор пути в runtime.json')
    for path, expected in manifest['app_updates'].items():
        if path not in entries or not entries[path]['included_in_archive'] or f'm08/{path}' not in payload:
            raise ValueError(f'Файл приложения отсутствует в R11: {path}')
        data = source(repo, path, expected)
        payload[f'm08/{path}'] = data
        entries[path].update(bytes=len(data), sha256=sha256(data).hexdigest(), git_blob=blob(data))
    runtime['revision'] = manifest['source_revision']
    payload['m08/runtime.json'] = (json.dumps(runtime, ensure_ascii=False, indent=2) + '\n').encode()
    revision = manifest['source_revision']
    notes = {
        'README.md': f'## Дополнение R12\n\n[Сводка и запуск]({BUILD}/README.md) · [Ревизия расчетов]({REPOSITORY}/tree/{revision})\n\n```sh\npython3.12 -B {BUILD}/verify.py\n```',
        'STAGE_UPDATE.md': f'## Проверки, добавленные в R12\n\nАналитический состав S02 за 2026 год, два годовых контроля учета S08 и причинность денежного счета S09. Добавлены датированные сообщения Nasdaq до аукциона и прогресс расчета М08. [Сводка]({BUILD}/README.md)',
        'EXTERNAL_INPUTS.md': f'## Дополнение R12\n\nПолный пересчет S02, S08 и S09 требует отдельных входов. [Условия повтора]({BUILD}/README.md#полный-повтор)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + b'\n\n' + note.encode() + b'\n'
    base.write_archive(args.output, payload)
    print(f'{len(payload)} files, SHA-256 {sha256(args.output.read_bytes()).hexdigest()}')


if __name__ == '__main__':
    main()
