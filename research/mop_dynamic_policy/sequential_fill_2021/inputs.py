"""Freeze the actual development inputs, published receipts and native runtime."""
import hashlib
import json
import os
import platform
import sys
from importlib.metadata import version
from pathlib import Path

from threadpoolctl import threadpool_info
from research.mop_dynamic_policy.annual_fill_cost_projection_2021 import run as fixed

HERE = Path(__file__).resolve().parent
ROOT = fixed.ANNUAL.ROOT
YEAR, BLEND, PAIR, A = fixed.YEAR, fixed.BLEND, fixed.PAIR, fixed.ANNUAL
read = fixed.load_json
ARCHIVE = fixed.HERE / 'result.json'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False, default=str, allow_nan=False) + '\n').encode()


def manifest():
    if not __debug__:
        raise RuntimeError('Assertions must be enabled')
    ref = read(fixed.REFERENCE)
    runtime = {k: platform.python_version() if k == 'python' else version(k) for k in ref['setup']['runtime']}
    assert runtime == ref['setup']['runtime']
    env = {k: os.environ.get(k) for k in ('PYTHONHASHSEED', 'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS')}
    assert list(env.values()) == ['41', '1', '1', '1']
    pins = dict(fixed.PINS)
    for doc in (ref, read(BLEND.BASE), read(BLEND.PAIR), read(ARCHIVE)):
        for row in doc['inputs']:
            path = ROOT / row['path']
            assert pins.setdefault(path, row['sha256']) == row['sha256']
    for row in read(fixed.TAPE_AUDIT)['input_files']:
        path = ROOT / row['path']
        assert pins.setdefault(path, row['sha256']) == row['sha256']
    for path in [ARCHIVE, HERE/'PROTOCOL.md', HERE/'inputs.py', YEAR.FORECAST, YEAR.BASE_RANKS, YEAR.FULL_HISTORY]:
        pins.setdefault(path, None)
    for mod in tuple(sys.modules.values()):
        src = getattr(mod, '__file__', None)
        if src and Path(src).is_absolute() and Path(src).is_relative_to(ROOT) and not Path(src).is_relative_to(HERE):
            pins.setdefault(Path(src), None)
    files = {}
    for path, target in pins.items():
        actual = sha(path)
        if target and target != actual:
            raise ValueError(f'Input differs from archive: {path} {actual} vs {target}')
        files[path.relative_to(ROOT).as_posix()] = actual
    libs = [{**{k: row[k] for k in ('architecture','version','num_threads','internal_api') if k in row},
             'sha256': sha(Path(row['filepath']))} for row in threadpool_info()]
    return dict(revision='a2aaa632fcf392589dbb80fca89b301bdbef0286', runtime=runtime, environment=env,
                platform=platform.platform(), python=sys.version, exe_sha256=sha(Path(sys.executable)),
                libraries=libs, input_sha256=files)


def load():
    raw, _ = YEAR.source_tape(YEAR.FIRST, YEAR.LAST, read(YEAR.RULE))
    base, rights, _ = YEAR.source_rights(raw)
    prepared, rights, _ = YEAR.restore(base, rights, end=YEAR.LAST)
    tape, plan = A.nominal.gate.through(prepared, dict(read(YEAR.LEDGER_RULE), first_session=str(YEAR.FIRST)), YEAR.LAST)
    ranks = read(YEAR.BASE_RANKS)['signals'] | read(YEAR.FULL_HISTORY)['signals']
    study, audit = BLEND.middle_study(YEAR.scenario_inputs(), ranks)
    assert audit == read(fixed.REFERENCE)['common_rank_audit']['2021']
    assert len(tape[3]) == 253 and list(study) == list(tape[2]) and len(study) == 12
    assert (min(tape[3]), max(tape[3])) == (YEAR.FIRST, YEAR.LAST)
    assert set(Path(p).relative_to(ROOT).as_posix() for p in tape[9]) <= set(read(HERE/'manifest.json')['input_sha256'])
    return tape, plan, study, rights


if __name__ == '__main__':
    data = manifest()
    with (HERE/'manifest.json').open('xb') as f:
        f.write(encode(data))
    print(len(data['input_sha256']), 'files', data['libraries'])
    load()
    print('Inputs OK')
