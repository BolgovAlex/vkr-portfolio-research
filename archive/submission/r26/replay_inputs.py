"""Сборка локального снимка закрепленных входов условных расчетов 2020."""

from argparse import ArgumentParser
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


STUDY = Path('research/s09_conditional_path_2020')
EQUAL = STUDY / 'equal_control'
ANNUAL = STUDY / 'annual_forecast_pair'
M04 = Path('research/completion/m04_kelly_pair')


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def add(sources, root, name, fingerprint=None):
    name = str(name)
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or path.as_posix() != name or '\\' in name:
        raise ValueError(f'Некорректный путь: {name}')
    local = root / path
    observed = digest(local)
    if (fingerprint and observed != fingerprint) or (name in sources and sources[name][1] != observed):
        raise ValueError(f'Разошлись входы: {name}')
    sources[name] = (local, observed)


def sources_for(snapshot, repository):
    files = {}
    extra = Path(__file__).with_name('replay_inputs_extra.json')
    for path, fingerprint in load(extra).items():
        add(files, snapshot, path, fingerprint)
    for path, fingerprint in load(repository / EQUAL / 'result.json')['frozen_source_sha256'].items():
        add(files, snapshot, path, fingerprint)
    legacy = snapshot / M04 / 'result.json.gz'
    with gzip.open(legacy, 'rt', encoding='utf-8') as stream:
        for row in json.load(stream)['receipts']:
            add(files, snapshot, row['path'], row['sha256'])
    protocol = load(repository / ANNUAL / 'protocol.json')
    for row in protocol['pinned_inputs'].values():
        add(files, snapshot, row['path'], row['sha256'])
    receipt = load(repository / ANNUAL / 'primary_summary.json')['receipt']
    market = Path('research/algorithm_growth/annual_joint_caps')
    for key, name in (('calibration_sha256', 'calibration.json'),
                      ('price_model_sha256', 'price_model.py'), ('tail_sha256', 'assess.py')):
        add(files, repository, market / name, receipt[key])
    for path in (M04 / 'result.json.gz', M04 / 'summary.json'):
        add(files, snapshot, path)
    for folder in ('tools', 'integration'):
        for source in sorted((snapshot / folder).rglob('*.py')):
            name = source.relative_to(snapshot)
            if str(name) not in files:
                add(files, snapshot, name)
    for folder in (EQUAL, ANNUAL):
        for source in sorted((repository / folder).iterdir()):
            if source.is_file():
                add(files, repository, source.relative_to(repository))
    for path in ('tools/s09/conditional_2020_equal_control.py', 'tools/s09/m04_annual_pair_2020.py'):
        files.pop(path, None)
        add(files, repository, path)
    return files


def build(snapshot, repository, output):
    files = sources_for(snapshot, repository)
    with ZipFile(output, 'x', ZIP_DEFLATED, compresslevel=5) as archive:
        for name, (path, fingerprint) in sorted(files.items()):
            data = path.read_bytes()
            if sha256(data).hexdigest() != fingerprint:
                raise ValueError(f'Вход изменился при сборке: {name}')
            member = ZipInfo(name, date_time=(2026, 12, 2, 0, 0, 0))
            archive.writestr(member, data, compress_type=ZIP_DEFLATED, compresslevel=5)
        checksums = ''.join(f'{fingerprint}  {name}\n' for name, (_, fingerprint) in sorted(files.items()))
        archive.writestr(ZipInfo('REPLAY_SHA256SUMS', date_time=(2026, 12, 2, 0, 0, 0)), checksums)
    print(json.dumps({'files': len(files), 'bytes': output.stat().st_size, 'sha256': digest(output)}))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('snapshot', 'repository', 'output'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    args = parser.parse_args()
    build(args.snapshot, args.repository, args.output)
