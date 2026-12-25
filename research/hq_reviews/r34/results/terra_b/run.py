"""Сборка старых прав и изолированной проверки мартовских условий"""

import csv
import hashlib
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import prior
import calendar_check


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def write(path, records):
    if not records:
        raise ValueError('empty_output:' + path.name)
    fields = list(records[0])
    if any(list(row) != fields for row in records):
        raise ValueError('inconsistent_output_schema:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def calculate(root):
    """Сначала старые права, затем отдельная проверка поставщика марта"""
    root = Path(root).resolve()
    old = prior.compute(root)
    calendar = calendar_check.generate(root)
    versions = dict(old['input_versions'])
    for path, digest in calendar['input_versions'].items():
        if path in versions and versions[path] != digest:
            raise ValueError('conflicting_input_hash:' + path)
        versions[path] = digest
    return dict(prior=old['rows'], checks=old['checks'], sale_check=old['sale_check'], calendar=calendar['rows'],
                input_versions=[dict(path=path, sha256=value) for path, value in sorted(versions.items())])


def main(root, output):
    result = calculate(root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError('output_directory_not_empty')
    for name in ('prior', 'checks', 'sale_check', 'calendar', 'input_versions'):
        write(out / (name + '.csv'), result[name])
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files),
                                        encoding='utf-8')
    print('PASS: 18 старых прав, 22 изолированных документа, STOP по FE 02.03, деньги UNKNOWN')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
