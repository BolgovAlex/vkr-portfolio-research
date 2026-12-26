"""Повтор предварительного UNKNOWN на искусственно измененном полном пакете"""

import csv
import subprocess
import sys
import tempfile
from pathlib import Path


CANDIDATE = '7041d0e02fb089537a76eb2f049e7c4fcd9d960f'
PREFIX = 'research/hq_reviews/r39/results/terra_a/'


def main(root):
    with tempfile.TemporaryDirectory() as temp:
        scratch = Path(temp)
        for name in ('source.py', 'depth.py', 'run.py'):
            raw = subprocess.check_output(['git', 'show', CANDIDATE + ':' + PREFIX + name], cwd=root)
            (scratch / name).write_bytes(raw)
        sys.path.insert(0, str(scratch))
        import source
        import run
        trial = source.csv_rows(source.Locked(root).read(source.TRIAL), source.TRIAL_FIELDS)
        for row in trial:
            if int(row['cash_limited_signed']) > 0:
                row['cash_limited_signed'] = '2'
        result = run.evaluate(root, trial)
        writer = csv.DictWriter(sys.stdout, fieldnames=run.SUMMARY_FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(result)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: replay.py REPOSITORY_ROOT')
    main(Path(sys.argv[1]).resolve())
