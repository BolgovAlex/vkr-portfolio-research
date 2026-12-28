"""Проверить источник, сохраненный итог и воспроизводимость редакции R14."""

from argparse import ArgumentParser
import csv
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from build import render_markdown, r13_builder


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REPLAY = ROOT / 'checks/post_r14'
MODULE = 'research.algorithm_growth.round6'
ROUND = REPLAY / MODULE.replace('.', '/')
REPEATS = ('identity_bridge', 'issuer_cash_terms_followup', 'reused_cash_terms',
           'later_issuer_terms', 'pentair_continuity', 'intuitive_splits')


def load(path):
    return json.loads(path.read_bytes())


def verify_sources():
    manifest = load(HERE / 'manifest.json')
    previous = r13_builder()
    base = previous.base_builder()
    for path, expected in manifest['source_files'].items():
        included = (REPLAY / path).read_bytes()
        if path.endswith('.md'):
            original = (HERE / 'original' / path).read_bytes()
            assert render_markdown(original.decode(), path, manifest, base).encode() == included, path
        else:
            original = included
        assert previous.blob(original) == expected, path
    for path, expected in manifest['external_inputs'].items():
        assert sha256((REPLAY / path).read_bytes()).hexdigest() == expected, path


def verify_coverage_chain():
    bridge = load(ROUND / 'identity_bridge/result.json')
    assert bridge['coverage_before']['unique_missing_keys']['possible_hold_missing_mark'] == 10306
    assert bridge['coverage_after_identity_only']['unique_missing_keys']['possible_hold_missing_mark'] == 9844
    assert bridge['recovered_from_existing_native_quotes_by_ticker'] == {'AVGO': 231, 'TPR': 231}
    assert bridge['added_quotes'] == 0
    previous = 184
    for stage in ('issuer_cash_terms_followup', 'reused_cash_terms', 'later_issuer_terms', 'intuitive_splits'):
        values = load(ROUND / stage / 'result.json')
        rights = values['unique_unresolved_rights']['possible_hold_unresolved_right']
        assert rights['before'] == previous and rights['after'] < previous
        assert values['windows'] == 46
        assert values['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
        previous = rights['after']
    assert previous == 138
    nvent = load(ROUND / 'nvent_year/result.json')
    assert nvent['sessions'] == nvent['existing_m03_marks'] + nvent['matched_added_marks'] == 251
    assert nvent['added_execution_keys'] == 0 and nvent['fourth_payment_after_end']
    pentair = load(ROUND / 'pentair_continuity/result.json')
    assert len(pentair['ex_session_overlap']) == 12 and len(pentair['eligible_windows']) == 11
    assert pentair['window_session_valuations'] == 1405 and pentair['unique_post_distribution_sessions'] == 231
    assert pentair['added_execution_keys'] == 0 and pentair['assumes_no_broker_cash_credit']


def verify_s01():
    path = ROOT / 'checks/post_r9/research/completion/m06_reserved_release_review/by_month.csv'
    with path.open(newline='') as source:
        months = list(csv.DictReader(source))
    assert len(months) == 48
    assert all(int(row['strict_execution_cash_paths']) == 0 for row in months)


def run_check(stage):
    command = [sys.executable, '-B', '-m', f'{MODULE}.{stage}.run', '--check']
    result = subprocess.run(command, cwd=REPLAY, check=True, stdout=subprocess.PIPE)
    stored = (ROUND / stage / 'result.json').read_bytes()
    assert result.stdout == stored, stage
    print(f'Побайтный повтор {stage}', flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--replay-s09', action='store_true')
    args = parser.parse_args()
    subprocess.run([sys.executable, '-B', 'checks/r13_build/verify.py'], cwd=ROOT, check=True)
    verify_sources()
    verify_coverage_chain()
    verify_s01()
    run_check('nvent_year')
    if args.replay_s09:
        with ThreadPoolExecutor(max_workers=3) as executor:
            list(executor.map(run_check, REPEATS))
    print('R14: 138 пропусков прав из используемого реестра, 0 полных окон S09 из 46, строгий допуск S01 0 из 48')


if __name__ == '__main__':
    main()
