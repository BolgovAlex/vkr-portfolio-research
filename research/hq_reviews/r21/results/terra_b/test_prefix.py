#!/usr/bin/env python3
"""Проверка отдельной подготовки физического префикса"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def call(script, *args):
    return subprocess.run([sys.executable, '-I', '-B', str(HERE / script), *map(str, args)],
                          capture_output=True, text=True, timeout=30)


def require(value, message):
    if not value:
        raise AssertionError(message)


def main():
    checks = {}
    with TemporaryDirectory(prefix='r21-terra-b-prefix-test-') as name:
        root = Path(name)
        source = root / 'source'
        require(call('prepare.py', source).returncode == 0, 'archive preparation')
        # Второй срез не требуется для создания физического префикса
        shutil.rmtree(source / 'market/2020-01-31')
        (source / 'market/2020-01-31').symlink_to(root / 'missing-second-slice')
        target = root / 'prefix'
        result = call('prepare_prefix.py', source, target)
        require(result.returncode == 0, result.stderr)
        receipt = json.loads(result.stdout)
        require(receipt['status'] == 'PASS' and receipt['second_market_slice'] == 'NOT_PRESENT', 'scope')
        require(receipt['files']['calendar.csv']['rows'] == 22, 'calendar count')
        require(receipt['files']['archive_fills.csv']['rows'] == 30, 'fills count')
        require(not (target / 'market/2020-01-31').exists(), 'second slice present')
        require((target / 'market/2019-12-31/events.csv').read_bytes() ==
                (source / 'market/2019-12-31/events.csv').read_bytes(), 'first slice changed')
        require(result.stdout == (HERE / 'prefix/prepare_receipt.json').read_text(), 'receipt changed')
        output = root / 'output'
        require(call('run.py', target, output).returncode == 0, 'prefix run')
        for item in ('events.csv', 'open_rights.csv', 'rights_diagnostics.csv', 'summary.json'):
            require((output / item).read_bytes() == (HERE / 'prefix' / item).read_bytes(), item + ' changed')
        checks['physical_prefix_and_saved_outputs'] = 'PASS'

        existing = root / 'existing'
        existing.mkdir()
        (existing / 'keep').write_text('keep', encoding='utf-8')
        result = call('prepare_prefix.py', source, existing)
        require(result.returncode == 2 and json.loads(result.stderr)['status'] == 'STOP', 'existing status')
        require((existing / 'keep').read_text(encoding='utf-8') == 'keep', 'existing directory changed')
        checks['existing_output_preserved'] = 'REJECTED_AS_EXPECTED'

        fills = source / 'archive_fills.csv'
        original = fills.read_bytes()
        header = original.splitlines()[0].decode('utf-8')
        for label, line in [('short', 'H,2019-12-31'),
                            ('long', 'H,2019-12-31,2020-01-02,CUSIP.X,1,1,extra')]:
            fills.write_text(header + '\n' + line + '\n', encoding='utf-8')
            bad = root / ('bad-' + label)
            result = call('prepare_prefix.py', source, bad)
            problem = json.loads(result.stderr)
            require(result.returncode == 2 and problem['status'] == 'STOP', label + ' status')
            require('строке 2' in problem['reason'] and not bad.exists(), label + ' cleanup')
            checks[label + '_csv_row'] = 'REJECTED_AS_EXPECTED'
        fills.write_bytes(original)

        (source / 'market/2019-12-31/events.csv').unlink()
        absent = root / 'missing-first'
        result = call('prepare_prefix.py', source, absent)
        require(result.returncode == 2 and json.loads(result.stderr)['status'] == 'STOP', 'missing first status')
        require(not absent.exists(), 'missing first cleanup')
        checks['missing_first_slice'] = 'REJECTED_AS_EXPECTED'
    print(json.dumps({'status': 'PASS', 'checks': checks}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
