"""Проверить R16 и при необходимости повторить расчеты из распакованного архива"""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import LAYERS, OVERLAY, render_markdown, source_tools


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
R16 = ROOT / OVERLAY
MODULE = 'research.algorithm_growth.round6'
REPORTS = Path(*MODULE.split('.'))
STAGES = ('final_year_cash_terms', 'status_archive_overlap', 'dte_continuity',
          'csx_cash_terms', 'december_cash_snapshot', 'hon_dual_distribution',
          'issuer_cash_and_splits', 'splits_2021_prices')


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()



def verify_checksums():
    seen = set()
    for line in (ROOT / 'SHA256SUMS').read_text(encoding='utf-8').splitlines():
        checksum, separator, name = line.partition('  ')
        assert separator and re.fullmatch(r'[0-9a-f]{64}', checksum), line
        relative = PurePosixPath(name)
        assert name and not relative.is_absolute() and all(part not in ('.', '..') for part in name.split('/')), name
        assert relative.as_posix() == name and name not in seen and name != 'SHA256SUMS', name
        path = (ROOT / name).resolve()
        assert path.is_relative_to(ROOT.resolve()) and path.is_file(), name
        assert digest(path) == checksum, name
        seen.add(name)
    assert seen, 'SHA256SUMS пуст'


def safe_path(root, name):
    relative = PurePosixPath(name)
    assert name and not relative.is_absolute() and all(part not in ('.', '..') for part in name.split('/')), name
    assert relative.as_posix() == name, name
    path = (root / name).resolve()
    assert path.is_relative_to(root.resolve()), name
    return path


def verify_sources(manifest):
    source, base = source_tools()
    inherited_paths = {
        path.relative_to(ROOT).as_posix()
        for layer in LAYERS for path in (ROOT / layer).rglob('*') if path.is_file()
    }
    for path, expected in manifest['source_files'].items():
        included = (R16 / path).read_bytes()
        original = included
        if path.endswith('.md'):
            original = (HERE / 'original' / path).read_bytes()
            assert render_markdown(original.decode(), path, manifest, inherited_paths, base).encode() == included, path
        assert source.blob(original) == expected, path
    for path, entry in manifest['inherited_inputs'].items():
        safe_path(ROOT, path)
        assert digest(safe_path(ROOT, entry['archive_path'])) == entry['sha256'], path


def verify_chain(manifest):
    reports = R16 / REPORTS
    ceiling_path = reports / 'coverage/valuation_ceiling.json'
    ceiling = load(ceiling_path)
    prior = ROOT / 'checks/post_r15' / REPORTS / 'extended_exits_2019/result.json'
    assert ceiling['coverage_reference_sha256'] == digest(prior)
    assert ceiling['windows'] == 46 and ceiling['strict_inventory_windows'] == 0
    assert ceiling['inventory_windows_if_all_daily_valuations_are_restored'] == 0
    assert ceiling['unique_missing_checks'] == {
        'possible_hold_missing_mark': 4004,
        'possible_hold_unresolved_right': 124,
        'off_roster_missing_trade_state': 665,
    }
    status = load(reports / 'status_archive_overlap/result.json')
    assert status['coverage_reference_sha256'] == digest(ceiling_path)
    assert status['unique_missing_status_keys'] == 665
    assert status['status_keys_on_matching_dates'] == 0
    previous = ceiling_path
    for stage, before, after in (
        ('final_year_cash_terms', 124, 107), ('csx_cash_terms', 107, 106),
        ('december_cash_snapshot', 106, 86), ('issuer_cash_and_splits', 86, 39),
        ('splits_2021_prices', 39, 35),
    ):
        path = reports / stage / 'result.json'
        result = load(path)
        link = 'previous_coverage_sha256' if stage == 'final_year_cash_terms' else 'previous_result_sha256'
        assert result[link] == digest(previous), stage
        rights = result['rights_changes'] if stage == 'splits_2021_prices' else result
        assert rights['windows'] == 46, stage
        assert rights['unique_unresolved_rights']['possible_hold_unresolved_right'] == {
            'before': before, 'after': after,
        }, stage
        assert rights['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}, stage
        previous = path
    splits = load(previous)
    assert splits['valuation_changes']['unique_missing_marks']['possible_hold_missing_mark'] == {
        'before': 4004, 'after': 3672,
    }
    assert splits['valuation_changes']['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    assert splits['added_execution_keys'] == 0
    assert manifest['expected_s09'] == {
        'windows': 46, 'complete_windows': 0, 'missing_hold_valuations': 3672,
        'unresolved_hold_rights': 35, 'missing_trade_states': 665,
    }
    with (ROOT / 'checks/post_r9/research/completion/m06_reserved_release_review/by_month.csv').open(newline='') as stream:
        months = list(csv.DictReader(stream))
    admitted = sum(int(row['strict_execution_cash_paths']) > 0 for row in months)
    assert len({row['signal_date'] for row in months}) == len(months)
    assert manifest['strict_s01'] == {'admitted_months': admitted, 'months': len(months)} == {
        'admitted_months': 0, 'months': 48,
    }


def replay(manifest):
    with TemporaryDirectory(prefix='vkr-r16-replay-') as temporary:
        workspace = Path(temporary) / 'source'
        for layer in ('checks/post_r14', 'checks/post_r15', OVERLAY):
            shutil.copytree(ROOT / layer, workspace, dirs_exist_ok=True)
        for path, entry in manifest['inherited_inputs'].items():
            source = safe_path(ROOT, entry['archive_path'])
            target = safe_path(workspace, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                assert target.read_bytes() == source.read_bytes(), path
            else:
                shutil.copyfile(source, target)

        def run_check(module, result):
            command = [sys.executable, '-B', '-m', module, '--check']
            output = subprocess.run(command, cwd=workspace, check=True, stdout=subprocess.PIPE)
            assert output.stdout == (workspace / result).read_bytes(), module
            print(f'Побайтный повтор {module}', flush=True)

        jobs = [(f'{MODULE}.coverage.valuation_ceiling', REPORTS / 'coverage/valuation_ceiling.json')]
        jobs += [(f'{MODULE}.{stage}.run', REPORTS / stage / 'result.json') for stage in STAGES]
        jobs.append(('research.s02_extension_1990.nyse_taq_boundary',
                     Path('research/s02_extension_1990/nyse_taq_boundary.json')))
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda job: run_check(*job), jobs))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--replay-s09', action='store_true')
    args = parser.parse_args()
    subprocess.run([sys.executable, '-B', 'checks/r15_build/verify.py'], cwd=ROOT, check=True)
    verify_checksums()
    manifest = load(HERE / 'manifest.json')
    verify_sources(manifest)
    verify_chain(manifest)
    if args.replay_s09:
        replay(manifest)
    print('R16: 3672 пропуска оценок, 35 пропусков прав, 665 пропусков статусов, 0 полных окон S09 из 46, строгий допуск S01 0 из 48')


if __name__ == '__main__':
    main()
