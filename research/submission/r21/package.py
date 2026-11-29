"""Собрать R21 из проверенного R20 и повторить S06 и М08."""

from argparse import ArgumentParser
import importlib.util
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse


HERE = Path(__file__).resolve().parent
BUILD = 'checks/r21_build'
OVERLAY = 'checks/post_r21'
PACKAGE = ('README.md', 'EXTERNAL.md', 'manifest.json', 'package.py')
NOTES = {
    'README.md': f'[Состав и проверка R21]({BUILD}/README.md)',
    'STAGE_UPDATE.md': f'[Воспроизведение S06 и исторический режим М08]({BUILD}/README.md)',
    'EXTERNAL_INPUTS.md': f'[Внешние входы R21]({BUILD}/EXTERNAL.md)',
}


def r20_tools():
    folder = HERE.parent / ('r20_build' if HERE.parent.name == 'checks' else 'r20')
    spec = importlib.util.spec_from_file_location('vkr_r20_builder', folder / 'package.py')
    r20 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r20)
    return r20


def build(base_zip, repository, output, manifest, previous, renderer, source, archive):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    payload = archive.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repository, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = renderer.render_markdown(data.decode(), path, manifest, payload, archive).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for path, expected in manifest['replayed_files'].items():
        additions[f'{OVERLAY}/{path}'] = previous.checked(repository / path, expected).read_bytes()
    additions.update({f'{BUILD}/{name}': (HERE / name).read_bytes() for name in PACKAGE})
    if payload.keys() & additions.keys():
        raise ValueError('Файлы R21 пересекаются с R20')
    payload.update(additions)
    old_app_link = '[Код и запуск М08](m08/research/completion/m08/app/README.md)'.encode()
    new_app_link = (f'[Запуск М08 с историческим сравнением]({BUILD}/README.md#проверка-распаковки) · '
                    '[Прежняя сборка М08](m08/research/completion/m08/app/README.md)').encode()
    if payload['README.md'].count(old_app_link) != 1:
        raise ValueError('В R20 изменилась ссылка на запуск М08')
    payload['README.md'] = payload['README.md'].replace(old_app_link, new_app_link)
    for name, note in NOTES.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R21\n\n{note}\n'.encode()
    archive.write_archive(output, payload)
    print(f'{len(payload)} файлов, SHA-256 {previous.digest(output)}', flush=True)


def verify(root, manifest, previous, renderer, source, archive):
    subprocess.run([sys.executable, '-B', 'checks/r20_build/package.py', 'verify'], cwd=root, check=True)
    inherited = {path.relative_to(root).as_posix() for layer in renderer.LAYERS
                 for path in (root / layer).rglob('*') if path.is_file()}
    docs = [HERE / name for name in ('README.md', 'EXTERNAL.md')]
    for path, expected in manifest['source_files'].items():
        bundled = root / OVERLAY / path
        if path.endswith('.md'):
            original = source.source(HERE / 'original', path, expected)
            rendered = renderer.render_markdown(original.decode(), path, manifest, inherited, archive)
            if bundled.read_bytes() != rendered.encode():
                raise ValueError(f'Расхождение текста: {path}')
            docs.append(bundled)
        else:
            source.source(root / OVERLAY, path, expected)
    for path, expected in manifest['replayed_files'].items():
        previous.checked(root / OVERLAY / path, expected)
    inherited_inputs = {**manifest['s06_inherited'], **manifest['m08_inherited']}
    for receipt in inherited_inputs.values():
        previous.checked(root / receipt['archive_path'], receipt['sha256'])
    for doc in docs:
        for match in archive.LINK.finditer(doc.read_text()):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (doc.parent / unquote(link.path)).resolve()
            if not target.is_relative_to(root) or not target.exists():
                raise ValueError(f'Нет цели ссылки: {doc.relative_to(root)} → {link.path}')
    print(f'R21 - исходников {len(manifest["source_files"])}, файлов входов и повтора '
          f'{len(manifest["replayed_files"])}', flush=True)


def copy_inherited(root, workspace, inputs, previous):
    for path, receipt in inputs.items():
        source = previous.checked(root / receipt['archive_path'], receipt['sha256'])
        previous.copy_file(source, workspace, path)


def replay_s06(root, external, manifest, previous):
    with TemporaryDirectory(prefix='vkr-r21-s06-') as directory:
        workspace = Path(directory)
        for path in manifest['s06_overlay']:
            previous.copy_file(root / OVERLAY / path, workspace, path)
        copy_inherited(root, workspace, manifest['s06_inherited'], previous)
        for path, expected in manifest['s06_external'].items():
            previous.copy_file(previous.checked(external / path, expected), workspace, path)
        previous.run_module(workspace, 'research.stage_close.s06_acceptance.audit', '--check')


def prepare_m08(root, external, output, manifest, source, previous):
    if output.exists():
        raise ValueError('Папка для повтора уже существует. Укажите новую папку')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='vkr-r21-m08-', dir=output.parent) as directory:
        workspace = Path(directory) / 'runtime'
        subprocess.run([sys.executable, '-B', str(root / 'm08/prepare_replay.py'),
                        '--source', str(external), '--output', str(workspace)], check=True)
        copy_inherited(root, workspace, manifest['m08_inherited'], previous)
        for path in manifest['m08_overlay']:
            if path in manifest['replayed_files']:
                data = previous.checked(root / OVERLAY / path, manifest['replayed_files'][path])
            else:
                layer = HERE / 'original' if path.endswith('.md') else root / OVERLAY
                source.source(layer, path, manifest['source_files'][path])
                data = layer / path
            destination = workspace / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            copyfile(data, destination)
        workspace.rename(output)


def main():
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    builder = commands.add_parser('build')
    builder.add_argument('--base-zip', required=True, type=Path)
    builder.add_argument('--repo-root', required=True, type=Path)
    builder.add_argument('--output', required=True, type=Path)
    verifier = commands.add_parser('verify')
    verifier.add_argument('--s06-inputs', type=Path)
    prepare = commands.add_parser('prepare-m08')
    prepare.add_argument('--source', required=True, type=Path)
    prepare.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()

    r20 = r20_tools()
    previous, _, renderer, source, archive = r20.tools()
    renderer.OVERLAY = OVERLAY
    renderer.LAYERS = ('checks/post_r20', 'm08', *renderer.LAYERS)
    manifest = previous.load(HERE / 'manifest.json')
    if args.command == 'build':
        build(args.base_zip, args.repo_root.resolve(), args.output, manifest, previous, renderer, source, archive)
        return
    root = HERE.parents[1]
    if args.command == 'prepare-m08':
        prepare_m08(root, args.source.resolve(), args.output.resolve(), manifest, source, previous)
        return
    verify(root, manifest, previous, renderer, source, archive)
    if args.s06_inputs is not None:
        replay_s06(root, args.s06_inputs.resolve(), manifest, previous)


if __name__ == '__main__':
    main()
