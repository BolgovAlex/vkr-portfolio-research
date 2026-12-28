"""Собрать R16 из проверенного R15 и зафиксированной ревизии входов"""

from argparse import ArgumentParser
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import posixpath
from urllib.parse import quote


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r16_build'
OVERLAY = 'checks/post_r16'
LAYERS = ('checks/post_r15', 'checks/post_r14', 'checks/post_r13', 'checks/post_r12', 'checks/post_r11', 'checks/post_r9')


def source_tools():
    sibling = 'r15_build' if HERE.parent.name == 'checks' else 'r15'
    spec = importlib.util.spec_from_file_location('vkr_r15_builder', HERE.parent / sibling / 'build.py')
    preceding = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preceding)
    source = preceding.r14_builder().r13_builder()
    return source, source.base_builder()


def render_markdown(doc, path, manifest, inherited_paths, base):
    def relocate(match):
        url = match.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            return match.group(0)
        relative, marker, fragment = url.partition('#')
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
        if target in manifest['source_files'] or any(
            path.startswith(f'{target}/') for path in manifest['source_files']
        ):
            return match.group(0)
        folder = posixpath.dirname(f'{OVERLAY}/{path}')
        for layer in LAYERS:
            candidate = f'{layer}/{target}'
            if candidate in inherited_paths:
                return f']({posixpath.relpath(candidate, folder)}{marker}{fragment})'
        return f"]({base.REPOSITORY}/blob/{manifest['source_revision']}/{quote(target)}{marker}{fragment})"

    return base.LINK.sub(relocate, doc)


def build(base_zip, repo, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    source, base = source_tools()
    payload = base.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repo, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = render_markdown(data.decode(), path, manifest, payload, base).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for name in ('README.md', 'manifest.json', 'build.py', 'verify.py', 'requirements.txt'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    assert not payload.keys() & additions.keys()
    payload.update(additions)
    notes = {
        'README.md': f'[Состав и запуск]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Оценки и права удержаний S09]({OVERLAY}/research/algorithm_growth/round6/coverage/README.md)',
        'EXTERNAL_INPUTS.md': f'[Входы повтора]({BUILD}/README.md#повтор-расчетов)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R16\n\n{note}\n'.encode()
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
