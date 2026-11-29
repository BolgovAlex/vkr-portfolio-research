"""Собрать комплект R20 и повторить расчеты из чистой распаковки."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import gzip
import importlib.util
from pathlib import Path
import posixpath
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r20_build'
OVERLAY = 'checks/post_r20'
ROUND6 = Path('research/algorithm_growth/round6')
S02_MODULE = 'tools.repro.audit_s02_reconciled_coverage'
S09_STAGES = ('ishares_residual_marks', 'hpe_april_marks', 'hsic_forward_split', 'remaining_rights')
NOTES = {
    'README.md': f'[Комплект R20 и команды]({BUILD}/README.md)',
    'STAGE_UPDATE.md': f'[Результаты S02, S03 и S09]({BUILD}/README.md#результаты)',
    'EXTERNAL_INPUTS.md': f'[Внешние входы R20]({BUILD}/EXTERNAL.md)',
}
PACKAGE = ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py')
DOC_LINKS = {
    '../r17/requirements.txt': '../r17_build/requirements.txt',
    '../r19/EXTERNAL.md': '../r19_build/EXTERNAL.md',
    '../STAGE_UPDATE.md': '../../STAGE_UPDATE.md',
}


def tools():
    folder = HERE.parent / ('r19_build' if HERE.parent.name == 'checks' else 'r19')
    spec = importlib.util.spec_from_file_location('vkr_r19_builder', folder / 'package.py')
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    r18, renderer, source, archive = previous.previous_tools()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = ('checks/post_r19', *previous.SOURCE_DIRS, 'checks/s03_replay')
    return previous, r18, renderer, source, archive


def render_package_doc(document, manifest, archive):
    def relocate(match):
        path, marker, fragment = match.group(1).partition('#')
        target = posixpath.normpath(posixpath.join('research/submission/r20', path))
        if path in DOC_LINKS:
            return f']({DOC_LINKS[path]}{marker}{fragment})'
        if target in manifest['source_files']:
            return f'](../post_r20/{target}{marker}{fragment})'
        return match.group(0)

    return archive.LINK.sub(relocate, document)


def build(base_zip, repository, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    previous, _, renderer, source, archive = tools()
    manifest = previous.load(HERE / 'manifest.json')
    payload = archive.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repository, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = renderer.render_markdown(data.decode(), path, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for name in PACKAGE:
        data = (HERE / name).read_bytes()
        if name.endswith('.md'):
            data = render_package_doc(data.decode(), manifest, archive).encode()
        additions[f'{BUILD}/{name}'] = data
    if (payload.keys() & additions.keys() or
            manifest['source_files'].keys() & manifest['frozen_inputs'].keys()):
        raise ValueError('Файлы комплекта пересекаются с базой или внешними входами')
    payload.update(additions)
    for name, note in NOTES.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R20\n\n{note}\n'.encode()
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {previous.digest(output)}', flush=True)


def verify_sources(root, manifest, previous, renderer, source, archive):
    inherited = {path.relative_to(root).as_posix() for layer in renderer.LAYERS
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
            raise ValueError(f'Внешний файл попал во вложение: {path}')
    for group in ('s02_inherited_inputs', 's03_inherited_inputs'):
        for item in manifest[group].values():
            previous.checked(root / item['archive_path'], item['sha256'])
    docs.extend((root / name, (root / name).read_text().split('\n## Редакция R20\n', 1)[1]) for name in NOTES)
    linked = 0
    for file, content in docs:
        for match in archive.LINK.finditer(content):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (file.parent / unquote(link.path)).resolve()
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f'Ссылка из {file} указывает на отсутствующий файл: {target}')
            linked += 1
    print(f'R20 - исходников {len(manifest["source_files"])}, локальных ссылок {linked}', flush=True)


def materialize(root, workspace, previous, paths, inherited):
    for path in paths:
        previous.copy_file(root / OVERLAY / path, workspace, path)
    for path, item in inherited.items():
        saved = previous.checked(root / item['archive_path'], item['sha256'])
        if (workspace / path).exists():
            previous.checked(workspace / path, item['sha256'])
        else:
            previous.copy_file(saved, workspace, path)


def replay_s02(root, manifest, previous):
    with TemporaryDirectory(prefix='vkr-r20-s02-') as temporary:
        workspace = Path(temporary)
        materialize(root, workspace, previous, manifest['s02_files'], manifest['s02_inherited_inputs'])
        previous.run_module(workspace, S02_MODULE)


def replay_s09(root, manifest, previous, r18, frozen, hpe):
    with TemporaryDirectory(prefix='vkr-r20-s09-') as temporary:
        workspace = Path(temporary)
        for layer in r18.REPLAY_LAYERS:
            shutil.copytree(root / layer, workspace, dirs_exist_ok=True)
        for stage in ('hsic_nominal_scale', 'apa_march_mark'):
            report = ROUND6 / stage
            shutil.copytree(root / 'checks/post_r19' / report, workspace / report, dirs_exist_ok=True)
        inherited = previous.load(root / 'checks/r16_build/manifest.json')['inherited_inputs']
        materialize(root, workspace, previous, manifest['s09_files'], inherited)
        previous.copy_frozen(workspace, frozen, manifest['frozen_inputs'], manifest['frozen_inputs'])

        def repeat(stage):
            arguments = ()
            if stage == 'hpe_april_marks' and hpe is not None:
                arguments = ('--plotly-csv', hpe / 'all_stocks_5yr.csv',
                             '--nasdaq-json', hpe / 'nasdaq_HPE.json', '--pdf-dir', hpe)
            previous.run_module(workspace, f'research.algorithm_growth.round6.{stage}.run', *arguments)

        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(repeat, S09_STAGES))


def replay_s03(root, manifest, previous, quarters):
    with TemporaryDirectory(prefix='vkr-r20-s03-') as temporary:
        workspace = Path(temporary) / 'source'
        output = workspace.parent / 'results'
        materialize(root, workspace, previous, manifest['s03_files'], manifest['s03_inherited_inputs'])
        evidence = workspace / 'research/s03_sec_quarter_audit/full_replay/wayback'
        receipt = previous.load(evidence / 'receipt.json')
        for quarter, expected in receipt['zip_sha256'].items():
            previous.checked(quarters / f'{quarter}.zip', expected)
        subprocess.run([sys.executable, '-B', '-m', 'tools.repro.audit_s03_sec_bridge', '--mode', 'full',
                        '--zip-dir', quarters, '--output-dir', output], cwd=workspace, check=True)
        if previous.load(output / 'receipt.json') != receipt:
            raise ValueError('Расхождение квитанции полного повтора SEC')
        for name in ('comparisons.csv', 'exceptions.csv'):
            with gzip.open(evidence / f'{name}.gz', 'rb') as published:
                if published.read() != (output / name).read_bytes():
                    raise ValueError(f'Расхождение опубликованной таблицы: {name}')
        print('Повтор совпал: tools.repro.audit_s03_sec_bridge --mode full', flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--replay-s02', action='store_true')
    verifier.add_argument('--replay-s09', action='store_true')
    verifier.add_argument('--frozen-inputs', type=lambda value: Path(value).resolve())
    verifier.add_argument('--hpe-raw', type=lambda value: Path(value).resolve())
    verifier.add_argument('--sec-quarters', type=lambda value: Path(value).resolve())
    args = parser.parse_args()
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.output)
        return
    if args.replay_s09 and args.frozen_inputs is None:
        verifier.error('--replay-s09 требует --frozen-inputs')
    if args.hpe_raw is not None and not args.replay_s09:
        verifier.error('--hpe-raw требует --replay-s09')
    root = HERE.parents[1]
    previous, r18, renderer, source, archive = tools()
    subprocess.run([sys.executable, '-B', 'checks/r19_build/package.py', 'verify'], cwd=root, check=True)
    manifest = previous.load(HERE / 'manifest.json')
    verify_sources(root, manifest, previous, renderer, source, archive)
    if args.replay_s02:
        replay_s02(root, manifest, previous)
    if args.sec_quarters is not None:
        replay_s03(root, manifest, previous, args.sec_quarters)
    if args.replay_s09:
        replay_s09(root, manifest, previous, r18, args.frozen_inputs, args.hpe_raw)


if __name__ == '__main__':
    main()
