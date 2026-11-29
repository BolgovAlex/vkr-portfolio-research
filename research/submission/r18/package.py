"""Собрать дополнение S09 к R17 и повторить расчеты из распаковки."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r18_build'
OVERLAY = 'checks/post_r18'
REPORTS = Path('research/algorithm_growth/round6')
STAGES = ('dhr_nominal_2018', 'disputed_close_receipts', 'apa_identity',
          'ip_o_distributions', 'exit_close_references')
REPLAY_LAYERS = tuple(f'checks/post_r{number}' for number in (14, 15, 16, 17, 18))


def load(path):
    return json.loads(path.read_bytes())


def tools():
    previous = HERE.parent / ('r17_build' if HERE.parent.name == 'checks' else 'r17')
    spec = importlib.util.spec_from_file_location('vkr_r17_builder', previous / 'build.py')
    r17 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r17)
    renderer = r17.preceding_builder()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = ('checks/post_r17', *r17.LAYERS)
    source, archive = renderer.source_tools()
    return renderer, source, archive


def build(base_zip, repository, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    renderer, source, archive = tools()
    manifest = load(HERE / 'manifest.json')
    payload = archive.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repository.resolve(), path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = renderer.render_markdown(data.decode(), path, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for name in ('README.md', 'manifest.json', 'package.py'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    assert not payload.keys() & additions.keys()
    payload.update(additions)
    notes = {
        'README.md': f'[Повтор S09 и состав R18]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Источники, цены и покрытие выхода]({OVERLAY}/{REPORTS}/exit_close_references/README.md)',
        'EXTERNAL_INPUTS.md': f'[Входы повтора S09]({BUILD}/README.md#повтор-расчетов)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R18\n\n{note}\n'.encode()
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {sha256(output.read_bytes()).hexdigest()}', flush=True)


def verify_sources(root, manifest):
    renderer, source, archive = tools()
    inherited = {p.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for p in (root / layer).rglob('*') if p.is_file()}
    docs = [(HERE / 'README.md', (HERE / 'README.md').read_text())]
    for path, expected in manifest['source_files'].items():
        bundled = root / OVERLAY / path
        if path.endswith('.md'):
            original = source.source(HERE / 'original', path, expected)
            included = renderer.render_markdown(original.decode(), path, manifest, inherited, archive)
            assert bundled.read_bytes() == included.encode(), path
            docs.append((bundled, included))
        else:
            source.source(root / OVERLAY, path, expected)
    for name in ('README.md', 'STAGE_UPDATE.md', 'EXTERNAL_INPUTS.md'):
        text = (root / name).read_text().split('\n## Редакция R18\n', 1)[1]
        docs.append((root / name, text))
    linked = 0
    for path, text in docs:
        for match in archive.LINK.finditer(text):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (path.parent / unquote(link.path)).resolve()
            assert target.is_relative_to(root) and target.exists(), (path, target)
            linked += 1
    print(f'Git-отпечатки: {len(manifest["source_files"])} файлов, локальные ссылки: {linked}', flush=True)


def replay(root, inherited_inputs):
    with TemporaryDirectory(prefix='vkr-r18-replay-') as temporary:
        workspace = Path(temporary) / 'source'
        for layer in REPLAY_LAYERS:
            shutil.copytree(root / layer, workspace, dirs_exist_ok=True)
        for path, entry in inherited_inputs.items():
            saved = root / entry['archive_path']
            assert sha256(saved.read_bytes()).hexdigest() == entry['sha256'], path
            target = workspace / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                assert saved.read_bytes() == target.read_bytes(), path
            else:
                shutil.copyfile(saved, target)

        def check(stage):
            module = f'research.algorithm_growth.round6.{stage}.run'
            output = subprocess.run([sys.executable, '-B', '-m', module], cwd=workspace,
                                    check=True, stdout=subprocess.PIPE)
            assert output.stdout == (workspace / REPORTS / stage / 'result.json').read_bytes(), module
            print(f'Побайтный повтор: {stage}', flush=True)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(check, STAGES))


def verify(repeat):
    root = HERE.parents[1]
    subprocess.run([sys.executable, '-B', 'checks/r17_build/verify.py'], cwd=root, check=True)
    verify_sources(root, load(HERE / 'manifest.json'))
    if repeat:
        replay(root, load(root / 'checks/r16_build/manifest.json')['inherited_inputs'])


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--replay-s09', action='store_true')
    args = parser.parse_args()
    if args.command == 'build':
        build(args.base_zip, args.repo_root, args.output)
    else:
        verify(args.replay_s09)


if __name__ == '__main__':
    main()
