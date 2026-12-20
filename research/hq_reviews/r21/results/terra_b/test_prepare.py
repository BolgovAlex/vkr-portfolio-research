#!/usr/bin/env python3
"""Изолированные проверки подготовки архивных входов"""
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    module = runpy.run_path(str(HERE / 'prepare.py'))
    required_paths = [module['PREFIX_INDEX'], module['MARKET_INDEX']]
    required_paths.extend(pin['source'] for pin in module['FILES'].values())
    expected = {name: pin['rows'] for name, pin in module['FILES'].items()}
    checks = {}
    with tempfile.TemporaryDirectory(prefix='r21-prepare-test-') as tmp:
        base = Path(tmp)
        repo = base / 'repo'
        script = repo / 'research/hq_reviews/r21/results/terra_b/prepare.py'
        script.parent.mkdir(parents=True)
        shutil.copyfile(HERE / 'prepare.py', script)
        for path in required_paths:
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, target)
        counter = [0]

        def invoke(target=None):
            counter[0] += 1
            destination = target if target is not None else base / ('input-' + str(counter[0]))
            result = subprocess.run([sys.executable, '-I', '-B', str(script), str(destination)],
                                    capture_output=True, text=True, cwd=base, timeout=30)
            return result, destination

        result, destination = invoke()
        check(result.returncode == 0, 'valid preparation: ' + result.stderr)
        receipt = json.loads(result.stdout)
        check(receipt['status'] == 'PASS', 'valid status')
        check({name: row['rows'] for name, row in receipt['files'].items()} == expected, 'four expected counts')
        actual = {str(p.relative_to(destination)) for p in destination.rglob('*') if p.is_file()}
        check(actual == set(expected), 'only four permitted inputs')
        for name, pin in module['FILES'].items():
            check((destination / name).read_bytes() == (repo / pin['source']).read_bytes(), 'exact bytes ' + name)
        check((destination / 'market/2020-01-31/events.csv').read_bytes() == b'date,security_id,per_share_usd,scheduled_date\n', 'empty second slice')
        check(not (repo / 'research/hq_reviews/r21/all_events.csv').exists(), 'comparison reference must be absent')
        checks['four_pinned_files_and_empty_second_slice'] = 'PASS'

        existing = base / 'existing'
        existing.mkdir()
        (existing / 'sentinel').write_text('unchanged', encoding='utf-8')
        result, _ = invoke(existing)
        diagnostic = json.loads(result.stderr)
        check(result.returncode != 0 and diagnostic['status'] == 'STOP' and diagnostic['field'] == 'output', 'existing output must be rejected')
        check((existing / 'sentinel').read_text(encoding='utf-8') == 'unchanged' and len(list(existing.iterdir())) == 1, 'existing output preserved')
        checks['existing_directory_preserved'] = 'REJECTED_AS_EXPECTED'

        first_event = repo / module['FILES']['market/2019-12-31/events.csv']['source']
        original_event = first_event.read_bytes()
        first_event.write_bytes(original_event + b'\n')
        result, bad = invoke()
        diagnostic = json.loads(result.stderr)
        check(result.returncode != 0 and diagnostic['status'] == 'STOP' and diagnostic['field'] == 'sha256', 'tampered event hash')
        check(not bad.exists(), 'no output on invalid event hash')
        first_event.write_bytes(original_event)
        checks['tampered_input_hash'] = 'REJECTED_AS_EXPECTED'

        prefix = repo / module['PREFIX_INDEX']
        original_prefix = prefix.read_bytes()
        prefix.write_bytes(original_prefix + b'\n')
        result, bad = invoke()
        diagnostic = json.loads(result.stderr)
        check(result.returncode != 0 and diagnostic['status'] == 'STOP' and diagnostic['field'] == 'sha256', 'tampered index hash')
        check(not bad.exists(), 'no output on invalid index hash')
        prefix.write_bytes(original_prefix)
        checks['tampered_inventory_hash'] = 'REJECTED_AS_EXPECTED'

        fills = repo / module['FILES']['archive_fills.csv']['source']
        original_fills = fills.read_bytes()
        fills.unlink()
        result, bad = invoke()
        diagnostic = json.loads(result.stderr)
        check(result.returncode != 0 and diagnostic['status'] == 'UNKNOWN' and diagnostic['field'] == 'file', 'missing fill file')
        check(not bad.exists(), 'no output on missing file')
        fills.write_bytes(original_fills)
        checks['missing_input_is_unknown'] = 'REJECTED_AS_EXPECTED'

        alias = first_event.with_name('unlisted.csv')
        first_event.rename(alias)
        first_event.symlink_to(alias.name)
        result, bad = invoke()
        diagnostic = json.loads(result.stderr)
        check(result.returncode != 0 and diagnostic['status'] == 'STOP' and diagnostic['field'] == 'path', 'symlinked source')
        check(not bad.exists(), 'no output on unlisted source path')
        first_event.unlink()
        alias.rename(first_event)
        checks['source_alias_rejected'] = 'REJECTED_AS_EXPECTED'

        try:
            module['table'](b'date,security_id,per_share_usd,scheduled_date\n"broken', 'synthetic.csv',
                            ('date', 'security_id', 'per_share_usd', 'scheduled_date'))
        except module['Rejected'] as error:
            check(error.detail['status'] == 'STOP' and error.detail['field'] == 'file', 'malformed CSV diagnostic')
        else:
            raise AssertionError('malformed CSV accepted')
        checks['malformed_csv_rejected'] = 'REJECTED_AS_EXPECTED'

    print(json.dumps({'status': 'PASS', 'checks': checks}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
