"""Собрать проверяемую редакцию R14 поверх R13."""

from argparse import ArgumentParser
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import posixpath
from urllib.parse import quote


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r14_build'
REPLAY = 'checks/post_r14'


def r13_builder():
    sibling = 'r13_build' if HERE.parent.name == 'checks' else 'r13'
    spec = importlib.util.spec_from_file_location('vkr_r13_builder', HERE.parent / sibling / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render_markdown(doc, original_path, manifest, base):
    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            return match.group(0)
        path, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(posixpath.dirname(original_path), path))
        if target in manifest['source_files']:
            return match.group(0)
        repo_url = base.REPOSITORY
        revision = manifest['source_revision']
        return f']({repo_url}/blob/{revision}/{quote(target)}{marker}{fragment})'
    return base.LINK.sub(relocate, doc)


def external_input(repo, path, expected):
    target = (repo / path).resolve()
    if target.relative_to(repo).as_posix() != path:
        raise ValueError(f'Некорректный путь внешнего входа {path}')
    data = target.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Расхождение SHA-256 входа {path}')
    return data


def build(base_zip, repo, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    previous = r13_builder()
    base = previous.base_builder()
    payload = base.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = previous.source(repo, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = render_markdown(data.decode(), path, manifest, base).encode()
        additions[f'{REPLAY}/{path}'] = data
    for path, expected in manifest['external_inputs'].items():
        additions[f'{REPLAY}/{path}'] = external_input(repo, path, expected)
    for name in ('README.md', 'manifest.json', 'build.py', 'verify.py', 'requirements.txt'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    if payload.keys() & additions.keys():
        raise ValueError('Вложения R14 пересекаются с базовым архивом')
    payload.update(additions)
    notes = {
        'README.md': f'## Редакция R14\n\n[Состав, запуск и ограничения]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'## Проверки R14\n\n[Дневные оценки и права S09]({REPLAY}/research/algorithm_growth/round6/coverage/README.md)',
        'EXTERNAL_INPUTS.md': f'## Входы R14\n\n[Хеши входов и область полного повтора]({BUILD}/README.md#повтор-s09)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + b'\n\n' + note.encode() + b'\n'
    base.write_archive(output, payload)
    print(f'{len(payload)} files, SHA-256 {sha256(output.read_bytes()).hexdigest()}')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--base-zip', required=True, type=Path)
    parser.add_argument('--repo-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    build(args.base_zip, args.repo_root.resolve(), args.output)


if __name__ == '__main__':
    main()
