"""Сборка точных границ при ограничении разницы долей"""

import csv
import hashlib
from pathlib import Path
import sys
from types import ModuleType

HERE = Path(__file__).resolve().parent


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def calculate(root):
    root = Path(root).resolve()
    require(HERE.parents[4] == root, 'repository_root_mismatch')
    path = HERE / 'thresholds.py'
    module = ModuleType('r38_terra_b_thresholds')
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    result = module.compute(root)
    return dict(curves=result['curves'], witnesses=result['witnesses'], endpoint_checks=result['endpoint_checks'],
                witness_fields=tuple(module.WITNESS_FIELDS),
                input_versions=[dict(path=path, sha256=value) for path, value in sorted(result['input_versions'].items())])


def write(path, records, fields=None):
    fields = tuple(fields) if fields is not None else tuple(records[0]) if records else ()
    require(fields and all(tuple(row) == fields for row in records), 'invalid_output_schema:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def main(root, output):
    result = calculate(root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), 'output_directory_not_empty')
    for name in ('curves', 'witnesses', 'endpoint_checks', 'input_versions'):
        write(out / (name + '.csv'), result[name], result['witness_fields'] if name == 'witnesses' else None)
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files),
                                        encoding='utf-8')
    statuses = [row['status'] for row in result['curves']] + [row['status'] for row in result['endpoint_checks']]
    status = 'STOP' if 'STOP' in statuses else 'UNKNOWN' if 'UNKNOWN' in statuses else 'PASS'
    print(status + ': 6 условных пар границ, фактическое погашение и доступность UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
