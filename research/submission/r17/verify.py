"""Проверить R17 и при необходимости повторить расчеты из распакованного архива"""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlparse

from build import BUILD, LAYERS, OVERLAY, preceding_builder

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REPORTS = Path('research/algorithm_growth/round6')
STAGES = ('cnc_frt_terms', 'mrk_ibm_distributions', 'parent_marks_2021',
          'residual_early_prices', 'residual_nominal_prices')


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def safe_path(root, name):
    relative = PurePosixPath(name)
    assert name and not relative.is_absolute() and all(part not in ('.', '..') for part in name.split('/')), name
    assert relative.as_posix() == name and '\\' not in name, name
    path = (root / name).resolve()
    assert path.is_relative_to(root.resolve()), name
    return path


def verify_checksums():
    seen = set()
    for line in (ROOT / 'SHA256SUMS').read_text(encoding='utf-8').splitlines():
        checksum, separator, name = line.partition('  ')
        assert separator and re.fullmatch(r'[0-9a-f]{64}', checksum), line
        assert name not in seen and name != 'SHA256SUMS', name
        path = safe_path(ROOT, name)
        assert path.is_file() and digest(path) == checksum, name
        seen.add(name)
    actual = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file()} - {'SHA256SUMS'}
    assert seen == actual, (sorted(seen - actual), sorted(actual - seen))
    print(f'Контрольные суммы: {len(seen)} файлов')


def verify_sources(manifest, previous_manifest):
    previous = preceding_builder()
    source, base = previous.source_tools()
    inherited = {p.relative_to(ROOT).as_posix() for layer in LAYERS
                 for p in (ROOT / layer).rglob('*') if p.is_file()}
    for path, expected in manifest['source_files'].items():
        included = safe_path(ROOT / OVERLAY, path).read_bytes()
        original = included
        if path.endswith('.md'):
            original = safe_path(HERE / 'original', path).read_bytes()
            assert previous.render_markdown(original.decode(), path, manifest, inherited, base).encode() == included, path
        assert source.blob(original) == expected, path
    for path, entry in previous_manifest['inherited_inputs'].items():
        safe_path(ROOT, path)
        assert digest(safe_path(ROOT, entry['archive_path'])) == entry['sha256'], path
    print(f"Git-отпечатки: {len(manifest['source_files'])} исходников, наследуемые входы: {len(previous_manifest['inherited_inputs'])}")


def verify_links():
    base = preceding_builder().source_tools()[1]
    documents = list((ROOT / OVERLAY).rglob('*.md')) + [HERE / 'README.md']
    for name in ('README.md', 'STAGE_UPDATE.md', 'EXTERNAL_INPUTS.md'):
        text = (ROOT / name).read_text(encoding='utf-8').split('\n## Редакция R17\n', 1)[1]
        documents.append((ROOT / name, text))
    for doc in documents:
        path, text = doc if isinstance(doc, tuple) else (doc, doc.read_text(encoding='utf-8'))
        for match in base.LINK.finditer(text):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (path.parent / unquote(link.path)).resolve()
            assert target.is_relative_to(ROOT) and (target.is_file() or target.is_dir()), (path, match.group(1))


def verify_chain(manifest):
    reports = ROOT / OVERLAY / REPORTS
    prior = ROOT / 'checks/post_r16' / REPORTS / 'splits_2021_prices/result.json'
    for stage, before, after in (('cnc_frt_terms', 35, 33), ('parent_marks_2021', 3672, 3356),
                                  ('residual_early_prices', 3356, 2609), ('residual_nominal_prices', 2609, 362)):
        path = reports / stage / 'result.json'
        result = load(path)
        assert result['previous_result_sha256'] == digest(prior), stage
        if stage == 'cnc_frt_terms':
            change = result['unique_unresolved_rights']['possible_hold_unresolved_right']
            assert result['windows'] == 46
        else:
            change = result['unique_missing_marks']['possible_hold_missing_mark']
            assert result['added_execution_keys'] == 0
        assert change == {'before': before, 'after': after}, stage
        assert result['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}, stage
        prior = path
    distributions = load(reports / 'mrk_ibm_distributions/result.json')
    assert distributions['execution_keys_added'] == 0
    assert distributions['strict_admission_changed'] is False
    assert distributions['child_delivered'] is False
    assert manifest['expected_s09'] == {'windows': 46, 'complete_windows': 0, 'missing_hold_valuations': 362,
                                        'unresolved_hold_rights': 33, 'missing_trade_states': 665}
    assert manifest['strict_s01'] == {'admitted_months': 0, 'months': 48}


def replay(previous_manifest):
    with TemporaryDirectory(prefix='vkr-r17-replay-') as temporary:
        workspace = Path(temporary) / 'source'
        for layer in ('checks/post_r14', 'checks/post_r15', 'checks/post_r16', OVERLAY):
            shutil.copytree(ROOT / layer, workspace, dirs_exist_ok=True)
        for path, entry in previous_manifest['inherited_inputs'].items():
            source = safe_path(ROOT, entry['archive_path'])
            target = safe_path(workspace, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                assert target.read_bytes() == source.read_bytes(), path
            else:
                shutil.copyfile(source, target)

        def run_check(stage):
            module = f'research.algorithm_growth.round6.{stage}.run'
            output = subprocess.run([sys.executable, '-B', '-m', module, '--check'], cwd=workspace,
                                    check=True, stdout=subprocess.PIPE)
            assert output.stdout == (workspace / REPORTS / stage / 'result.json').read_bytes(), module
            print(f'Побайтный повтор {module}', flush=True)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(run_check, STAGES))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--replay-s09', action='store_true')
    args = parser.parse_args()
    subprocess.run([sys.executable, '-B', 'checks/r16_build/verify.py'], cwd=ROOT, check=True)
    manifest = load(HERE / 'manifest.json')
    previous_manifest = load(ROOT / 'checks/r16_build/manifest.json')
    verify_checksums()
    verify_sources(manifest, previous_manifest)
    verify_links()
    verify_chain(manifest)
    if args.replay_s09:
        replay(previous_manifest)
    print('R17: 362 пропуска оценок, 33 пропуска прав, 665 пропусков статусов, 0 полных окон S09 из 46, строгий допуск S01 0 из 48')


if __name__ == '__main__':
    main()
