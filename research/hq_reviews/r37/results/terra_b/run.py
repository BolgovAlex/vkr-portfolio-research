"""Сборка условных диапазонов стоимости уже открытых прав"""

import csv
import hashlib
from pathlib import Path
import sys
from types import ModuleType

HERE = Path(__file__).resolve().parent
WITNESS_FIELDS = ('range_id', 'target', 'pair', 'scope', 'coupling', 'security_id', 'origin', 'symbol',
                  'planned_date', 'coefficient_model', 'coefficient', 'amount_H_usd', 'amount_B_usd',
                  'amount_M_usd', 'contribution_usd', 'achieved_difference_usd')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def calculate(root):
    root = Path(root).resolve()
    require(HERE.parents[4] == root, 'repository_root_mismatch')
    path = HERE / 'sensitivity.py'
    module = ModuleType('r37_terra_b_sensitivity')
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    result = module.compute(root)
    versions = result['input_versions']
    return dict(decomposition=result['decomposition'], rights=result['rights'], ranges=result['ranges'],
                witnesses=result['witnesses'],
                input_versions=[dict(path=path, sha256=value) for path, value in sorted(versions.items())])


def write(path, records):
    fields = WITNESS_FIELDS if path.name == 'witnesses.csv' else tuple(records[0]) if records else ()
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
    for name in ('decomposition', 'rights', 'ranges', 'witnesses', 'input_versions'):
        write(out / (name + '.csv'), result[name])
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files),
                                        encoding='utf-8')
    statuses = [row['identity_status'] for row in result['decomposition']] + [row['status'] for row in result['ranges']]
    status = 'STOP' if 'STOP' in statuses else 'UNKNOWN' if 'UNKNOWN' in statuses else 'PASS'
    print(status + ': 18 открытых прав, 12 условных диапазонов, фактическое погашение UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
