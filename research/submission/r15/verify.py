"""Сверить результаты и при необходимости повторить годовой расчет R15."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import BASE_MANIFEST, BASE_SNAPSHOT, OVERLAY, r14_builder, render_markdown


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
R14 = ROOT / BASE_SNAPSHOT
R15 = ROOT / OVERLAY
MODULE = 'research.algorithm_growth.round6'
REPORTS = Path(*MODULE.split('.'))
PRICE_STAGES = ('kohls_prices', 'range_coty_prices', 'extended_exits_2020',
                'aon_continuity', 'extended_exits_2018', 'extended_exits_2021', 'extended_exits_2019')


def load(path):
    return json.loads(path.read_bytes())


def verify_sources(manifest):
    preceding = r14_builder()
    source = preceding.r13_builder()
    base = source.base_builder()
    inherited = load(ROOT / BASE_MANIFEST)
    for path, expected in manifest['source_files'].items():
        included = (R15 / path).read_bytes()
        original = included
        if path.endswith('.md'):
            original = (HERE / 'original' / path).read_bytes()
            assert render_markdown(original.decode(), path, manifest, inherited, base).encode() == included, path
        assert source.blob(original) == expected, path
    for path, expected in manifest['external_inputs'].items():
        assert sha256((R15 / path).read_bytes()).hexdigest() == expected, path


def verify_chain():
    component = R15 / REPORTS / 'component_cash_terms/result.json'
    state = load(component)
    baseline_rights = R14 / REPORTS / 'intuitive_splits/result.json'
    assert state['previous_result_sha256'] == sha256(baseline_rights.read_bytes()).hexdigest()
    rights = state['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert rights == {'before': 138, 'after': 124} and state['windows'] == 46
    previous = component
    bridge = load(R14 / REPORTS / 'identity_bridge/result.json')
    missing = bridge['coverage_after_identity_only']['unique_missing_keys']['possible_hold_missing_mark']
    for stage in PRICE_STAGES:
        path = R15 / REPORTS / stage / 'result.json'
        result = load(path)
        assert result['previous_result_sha256'] == sha256(previous.read_bytes()).hexdigest(), stage
        delta = result['unique_missing_marks']['possible_hold_missing_mark']
        assert delta['before'] == missing and delta['after'] < missing, stage
        assert result['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
        missing = delta['after']
        previous = path
    return missing


def replay():
    with TemporaryDirectory(prefix='vkr-r15-replay-') as temporary:
        workspace = Path(temporary) / 'source'
        shutil.copytree(R14, workspace)
        shutil.copytree(R15, workspace, dirs_exist_ok=True)

        def run_check(stage):
            command = [sys.executable, '-B', '-m', f'{MODULE}.{stage}.run', '--check']
            result = subprocess.run(command, cwd=workspace, check=True, stdout=subprocess.PIPE)
            assert result.stdout == (workspace / REPORTS / stage / 'result.json').read_bytes(), stage
            print(f'Побайтный повтор {stage}', flush=True)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(run_check, ('component_cash_terms', *PRICE_STAGES)))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--replay-s09', action='store_true')
    args = parser.parse_args()
    subprocess.run([sys.executable, '-B', 'checks/r14_build/verify.py'], cwd=ROOT, check=True)
    manifest = load(HERE / 'manifest.json')
    verify_sources(manifest)
    missing = verify_chain()
    assert missing == manifest['expected_remaining_hold_marks']
    if args.replay_s09:
        replay()
    print(f'R15: {missing} пропусков оценки и 124 пропуска прав, 0 полных окон S09 из 46, строгий допуск S01 0 из 48')


if __name__ == '__main__':
    main()
