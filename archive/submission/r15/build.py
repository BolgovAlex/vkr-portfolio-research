"""Собрать R15 из проверенного R14 и зафиксированного снимка S09."""

from argparse import ArgumentParser
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import posixpath
from urllib.parse import quote


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r15_build'
OVERLAY = 'checks/post_r15'
BASE_SNAPSHOT = 'checks/post_r14'
BASE_MANIFEST = 'checks/r14_build/manifest.json'


def r14_builder():
    sibling = 'r14_build' if HERE.parent.name == 'checks' else 'r14'
    spec = importlib.util.spec_from_file_location('vkr_r14_builder', HERE.parent / sibling / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render_markdown(doc, path, manifest, inherited, base):
    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            return match.group(0)
        relative, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
        if target in manifest['source_files'] or target in manifest['external_inputs']:
            return match.group(0)
        if target in inherited['source_files'] or target in inherited['external_inputs']:
            folder = posixpath.dirname(f'{OVERLAY}/{path}')
            link = posixpath.relpath(f'{BASE_SNAPSHOT}/{target}', folder)
            return f']({link}{marker}{fragment})'
        return f"]({base.REPOSITORY}/blob/{manifest['source_revision']}/{quote(target)}{marker}{fragment})"

    return base.LINK.sub(relocate, doc)


def build(base_zip, repo, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    preceding = r14_builder()
    source = preceding.r13_builder()
    base = source.base_builder()
    payload = base.read_base(base_zip, manifest['base_archive'])
    inherited = json.loads(payload[BASE_MANIFEST])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repo, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = render_markdown(data.decode(), path, manifest, inherited, base).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for path, expected in manifest['external_inputs'].items():
        additions[f'{OVERLAY}/{path}'] = preceding.external_input(repo, path, expected)
    for name in ('README.md', 'manifest.json', 'build.py', 'verify.py'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    assert not payload.keys() & additions.keys()
    payload.update(additions)
    notes = {
        'README.md': f'[Состав и запуск]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Дневные оценки и права S09]({OVERLAY}/research/algorithm_growth/round6/coverage/README.md)',
        'EXTERNAL_INPUTS.md': f'[Входы годового повтора]({BUILD}/README.md#годовой-повтор)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R15\n\n{note}\n'.encode()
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
