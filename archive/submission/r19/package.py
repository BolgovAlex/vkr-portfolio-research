"""Собрать R19 поверх R18 и повторить проверки из распаковки."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r19_build'
OVERLAY = 'checks/post_r19'
SOURCE_DIRS = tuple(f'checks/post_r{number}' for number in (18, 17, 16, 15, 14, 13, 12, 11, 9))
BOUNDARIES = 'research/completion/s01_boundary_evidence_gap/by_boundary.csv'
CBOE_AUDIT = 'research.completion.s01_cboe_bzx_halts.audit'
ROUND6 = Path('research/algorithm_growth/round6')
HSIC_EVENTS = 'data/release_v1/prices/raw/events_HSIC.json'
EARLY_BARRIERS = tuple(f'.research_work/long_history/universe/source/johnbrick_{kind}.csv'
                       for kind in ('no_trade_days', 'exit_gaps'))
NOTES = {
    'README.md': f'[Состав и проверка R19]({BUILD}/README.md)',
    'STAGE_UPDATE.md': f'[Покрытие S01, S02, S03 и S09]({BUILD}/README.md#результаты)',
    'EXTERNAL_INPUTS.md': f'[Снимки источников и команды повтора]({BUILD}/EXTERNAL.md)',
}


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def previous_tools():
    folder = HERE.parent / ('r18_build' if HERE.parent.name == 'checks' else 'r18')
    spec = importlib.util.spec_from_file_location('vkr_r18_builder', folder / 'package.py')
    if spec is None or spec.loader is None:
        raise ImportError(f'Не удалось открыть сборщик R18: {folder}')
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    renderer, source, archive = previous.tools()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = SOURCE_DIRS
    return previous, renderer, source, archive


def checked(path, expected):
    if digest(path) != expected:
        raise ValueError(f'Расхождение SHA-256: {path}')
    return path


def build(base_zip, repository, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    _, renderer, source, archive = previous_tools()
    manifest = load(HERE / 'manifest.json')
    payload = archive.read_base(base_zip, manifest['base_archive'])
    if manifest['source_files'].keys() & manifest['frozen_inputs'].keys():
        raise ValueError('Внешние снимки пересекаются с исходниками комплекта')
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repository, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = renderer.render_markdown(data.decode(), path, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for name in ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    if payload.keys() & additions.keys():
        raise ValueError('Новые вложения пересекаются с базовым архивом')
    payload.update(additions)
    for name, note in NOTES.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R19\n\n{note}\n'.encode()
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {digest(output)}', flush=True)


def verify_sources(root, manifest):
    _, renderer, source, archive = previous_tools()
    inherited = {path.relative_to(root).as_posix() for layer in SOURCE_DIRS
                 for path in (root / layer).rglob('*') if path.is_file()}
    docs = [(HERE / name, (HERE / name).read_text()) for name in ('README.md', 'EXTERNAL.md')]
    for path, expected in manifest['source_files'].items():
        bundled = root / OVERLAY / path
        if path.endswith('.md'):
            original = source.source(HERE / 'original', path, expected)
            rendered = renderer.render_markdown(original.decode(), path, manifest, inherited, archive)
            if bundled.read_bytes() != rendered.encode():
                raise ValueError(f'Расхождение текста: {path}')
            docs.append((bundled, rendered))
        else:
            source.source(root / OVERLAY, path, expected)
    for path in manifest['frozen_inputs']:
        if (root / OVERLAY / path).exists():
            raise ValueError(f'Внешний снимок попал во вложение: {path}')
    docs.extend((root / name, (root / name).read_text().split('\n## Редакция R19\n', 1)[1]) for name in NOTES)
    linked = 0
    for path, content in docs:
        for match in archive.LINK.finditer(content):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (path.parent / unquote(link.path)).resolve()
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f'Ссылка из {path} указывает на отсутствующий файл: {target}')
            linked += 1
    print(f'R19 - исходников {len(manifest["source_files"])}, ссылок {linked}', flush=True)


def copy_file(source, workspace, path):
    destination = workspace / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def copy_frozen(workspace, folder, expected, paths):
    for name in paths:
        source = checked(folder / name, expected[name])
        copy_file(source, workspace, name)


def run_module(workspace, module, *arguments):
    subprocess.run([sys.executable, '-B', '-m', module, *arguments, '--check'], cwd=workspace, check=True)
    print(f'Повтор совпал: {module}', flush=True)


def replay_s09(root, manifest, frozen):
    previous, _, _, _ = previous_tools()
    inherited = load(root / 'checks/r16_build/manifest.json')['inherited_inputs']
    with TemporaryDirectory(prefix='vkr-r19-s09-') as temporary:
        workspace = Path(temporary)
        for layer in previous.REPLAY_LAYERS:
            shutil.copytree(root / layer, workspace, dirs_exist_ok=True)
        for stage in manifest['s09_replays']:
            report = ROUND6 / stage
            shutil.copytree(root / OVERLAY / report, workspace / report, dirs_exist_ok=True)
        copy_frozen(workspace, frozen, manifest['frozen_inputs'], (HSIC_EVENTS,))
        for path, entry in inherited.items():
            saved = checked(root / entry['archive_path'], entry['sha256'])
            target = workspace / path
            if target.exists():
                checked(target, entry['sha256'])
            else:
                copy_file(saved, workspace, path)
        def repeat(stage):
            run_module(workspace, f'research.algorithm_growth.round6.{stage}.run')

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(repeat, manifest['s09_replays']))


def replay_cboe(root, raw):
    folder = Path('research/completion/s01_cboe_bzx_halts')
    supplement = root / OVERLAY / folder
    for name, receipt in load(supplement / 'evidence.json')['receipts'].items():
        checked(raw / name, receipt['sha256'])
    with TemporaryDirectory(prefix='vkr-r19-cboe-') as temporary:
        workspace = Path(temporary)
        shutil.copytree(supplement, workspace / folder)
        copy_file(root / 'checks/post_r9' / BOUNDARIES, workspace, BOUNDARIES)
        run_module(workspace, CBOE_AUDIT, '--raw', raw)


def replay_early(root, manifest, inputs, audit, quotes, frozen):
    with TemporaryDirectory(prefix='vkr-r19-early-') as temporary:
        workspace = Path(temporary)
        shutil.copytree(root / OVERLAY, workspace, dirs_exist_ok=True)
        copy_frozen(workspace, frozen, manifest['frozen_inputs'], EARLY_BARRIERS)
        run_module(workspace, 'tools.repro.s02_yahoo_historical_symbols',
                   '--inputs', inputs, '--audit-output', audit, '--quotes', quotes)
        run_module(workspace, 'tools.data_foundation.early_yahoo_market_features',
                   '--quotes', quotes, '--crsp', inputs / 'crsp-kaggle-meliodaz.zip')


def verify(root, s09, cboe, frozen):
    subprocess.run([sys.executable, '-B', 'checks/r18_build/package.py', 'verify'], cwd=root, check=True)
    manifest = load(HERE / 'manifest.json')
    verify_sources(root, manifest)
    if s09:
        replay_s09(root, manifest, frozen)
    if cboe is not None:
        replay_cboe(root, cboe)


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--replay-s09', action='store_true')
    verifier.add_argument('--cboe-raw', type=Path)
    verifier.add_argument('--frozen-inputs', type=Path)
    early = commands.add_parser('replay-early')
    for name in ('inputs', 'audit-output', 'quotes', 'frozen-inputs'):
        early.add_argument(f'--{name}', required=True, type=Path)
    args = parser.parse_args()
    root = HERE.parents[1]
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.output)
    elif args.command == 'verify':
        if args.replay_s09 and args.frozen_inputs is None:
            verifier.error('--replay-s09 требует --frozen-inputs')
        verify(root, args.replay_s09, args.cboe_raw.resolve() if args.cboe_raw else None,
               args.frozen_inputs.resolve() if args.frozen_inputs else None)
    else:
        manifest = load(HERE / 'manifest.json')
        verify_sources(root, manifest)
        replay_early(root, manifest, args.inputs.resolve(), args.audit_output.resolve(),
                     args.quotes.resolve(), args.frozen_inputs.resolve())


if __name__ == '__main__':
    main()
