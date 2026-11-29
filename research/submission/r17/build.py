"""Собрать R17 из проверенного R16 и зафиксированной ревизии входов"""

from argparse import ArgumentParser
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = 'checks/r17_build'
OVERLAY = 'checks/post_r17'
LAYERS = ('checks/post_r16', 'checks/post_r15', 'checks/post_r14', 'checks/post_r13',
          'checks/post_r12', 'checks/post_r11', 'checks/post_r9')


def preceding_builder():
    sibling = 'r16_build' if HERE.parent.name == 'checks' else 'r16'
    spec = importlib.util.spec_from_file_location('vkr_r16_builder', HERE.parent / sibling / 'build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.OVERLAY = OVERLAY
    module.LAYERS = LAYERS
    return module


def build(base_zip, repo, output):
    if base_zip.resolve() == output.resolve():
        raise ValueError('Выходной архив должен иметь отдельный путь')
    manifest = json.loads((HERE / 'manifest.json').read_bytes())
    previous = preceding_builder()
    source, base = previous.source_tools()
    payload = base.read_base(base_zip, manifest['base_archive'])
    additions = {}
    for path, expected in manifest['source_files'].items():
        data = source.source(repo, path, expected)
        if path.endswith('.md'):
            additions[f'{BUILD}/original/{path}'] = data
            data = previous.render_markdown(data.decode(), path, manifest, payload, base).encode()
        additions[f'{OVERLAY}/{path}'] = data
    for name in ('README.md', 'manifest.json', 'build.py', 'verify.py', 'requirements.txt'):
        additions[f'{BUILD}/{name}'] = (HERE / name).read_bytes()
    if payload.keys() & additions.keys():
        raise ValueError('Новые вложения пересекаются с базовым архивом')
    payload.update(additions)
    notes = {
        'README.md': f'[Состав и запуск]({BUILD}/README.md)',
        'STAGE_UPDATE.md': f'[Оценки и права удержаний S09]({OVERLAY}/research/algorithm_growth/round6/coverage/README.md)',
        'EXTERNAL_INPUTS.md': f'[Входы повтора]({BUILD}/README.md#повтор-расчетов)',
    }
    for name, note in notes.items():
        payload[name] = payload[name].rstrip(b'\n') + f'\n\n## Редакция R17\n\n{note}\n'.encode()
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
