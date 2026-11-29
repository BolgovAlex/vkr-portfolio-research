"""Проверить унаследованный комплект и сохраненные доказательства R12 без сети"""

from csv import DictReader
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import posixpath
import subprocess
import sys
from urllib.parse import quote, unquote, urlparse
from zipfile import ZipFile

from build import APP_FILES, BUILD, HERE, REPLAY, REPOSITORY, blob, load_base_builder

ROOT = HERE.parents[1]
POST = ROOT / REPLAY
RESEARCH = POST / 'research'


def read(path):
    return json.loads(path.read_bytes())


def verify_manifest():
    manifest = read(HERE / 'manifest.json')
    assert set(manifest['app_updates']) == APP_FILES
    runtime = read(ROOT / 'm08/runtime.json')
    assert runtime['revision'] == manifest['source_revision']
    entries = {item['path']: item for item in runtime['files']}
    assert len(entries) == len(runtime['files'])
    for path, expected in manifest['source_files'].items():
        actual = POST / path
        assert actual.is_file() and actual.resolve().is_relative_to(POST)
        original = HERE / 'original' / path if path.endswith('.md') else actual
        assert original.resolve().is_relative_to(ROOT) and blob(original.read_bytes()) == expected, path
        if path.endswith('.md'):
            verify_document(original.read_text(encoding='utf-8'), actual.read_text(encoding='utf-8'), path, manifest)
    for path, expected in manifest['app_updates'].items():
        data = (ROOT / 'm08' / path).read_bytes()
        item = entries[path]
        assert item['included_in_archive'] and len(data) == item['bytes']
        assert sha256(data).hexdigest() == item['sha256'] and blob(data) == item['git_blob'] == expected
    pattern = load_base_builder().LINK
    documents = list(POST.rglob('*.md')) + [HERE / 'README.md']
    for name, heading in (('README.md', 'Дополнение R12'), ('STAGE_UPDATE.md', 'Проверки, добавленные в R12'),
                          ('EXTERNAL_INPUTS.md', 'Дополнение R12')):
        path = ROOT / name
        text = path.read_text(encoding='utf-8').split(f'\n## {heading}\n', 1)[1]
        check_links(path, text, pattern)
    for path in documents:
        check_links(path, path.read_text(encoding='utf-8'), pattern)


def verify_document(original, rendered, path, manifest):
    pattern = load_base_builder().LINK
    old = list(pattern.finditer(original))
    new = list(pattern.finditer(rendered))
    assert len(old) == len(new), path
    left = right = 0
    for before, after in zip(old, new, strict=True):
        assert original[left:before.start()] == rendered[right:after.start()], path
        url = before.group(1)
        if '://' in url or url.startswith(('#', 'mailto:')):
            assert after.group(1) == url, path
        else:
            relative, marker, fragment = url.partition('#')
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), relative))
            if target in manifest['source_files']:
                assert after.group(1) == url, path
            else:
                bundled = next((f'{prefix}/{target}' for prefix in ('m08', 'checks/post_r11', 'checks/post_r9')
                                if (ROOT / prefix / target).is_file()), None)
                if bundled:
                    expected = posixpath.relpath(bundled, posixpath.dirname(f'{REPLAY}/{path}')) + marker + fragment
                    assert after.group(1) == expected, path
                else:
                    stem = f"{REPOSITORY}/{{kind}}/{manifest['source_revision']}/{quote(target)}{marker}{fragment}"
                    assert after.group(1) in (stem.format(kind='blob'), stem.format(kind='tree')), path
        left, right = before.end(), after.end()
    assert original[left:] == rendered[right:], path


def check_links(path, text, pattern):
    for match in pattern.finditer(text):
        url = urlparse(match.group(1))
        if url.scheme or not url.path:
            continue
        target = (path.parent / unquote(url.path)).resolve()
        assert target.is_relative_to(ROOT) and target.is_file(), (path, match.group(1))


def verify_s02():
    folder = RESEARCH / 's02_2026_public_window'
    audit = json.loads(gzip.decompress((folder / 'audit.json.gz').read_bytes()))
    with (folder / 'coverage_by_month.csv').open(encoding='utf-8', newline='') as stream:
        monthly = list(DictReader(stream))
    assert audit['through'] == '2026-11-13' and audit['partial_month'] == '2026-11'
    assert len(audit['signals']) == len(monthly) == 10
    assert sum(row['expected_holdings'] for row in audit['signals']) == 5030
    assert sum(row['analytical_candidates'] for row in audit['signals']) == 4249
    assert min(row['analytical_candidates'] for row in audit['signals']) == 413
    assert max(row['analytical_candidates'] for row in audit['signals']) == 441
    for row, saved in zip(audit['signals'], monthly, strict=True):
        assert row['signal_date'] == saved['signal_date']
        assert row['expected_holdings'] == int(saved['expected_holdings']) == len(row['records'])
        assert row['analytical_candidates'] == int(saved['analytical_candidates']) == sum(r['analytical_eligible'] for r in row['records'])
        assert sum(row['status_counts'].values()) == len(row['records'])
        assert row['reaches_analytical_width'] and row['prefix_replay_agrees']
        assert saved['reaches_analytical_width'] == saved['prefix_replay_agrees'] == 'True'
        assert datetime.fromisoformat(row['membership_available_at_utc']) <= datetime.fromisoformat(row['signal_at_utc'])
        assert all(r['warmup_sessions'] == 253 and r['anchor_count'] >= 2 for r in row['records'] if r['analytical_eligible'])
    with ZipFile(folder / 'sec_spy_sources.zip') as archive:
        assert archive.testzip() is None and set(archive.namelist()) == set(audit['official_inputs_sha256'])
        for name, digest in audit['official_inputs_sha256'].items():
            assert sha256(archive.read(name)).hexdigest() == digest


def verify_s08():
    folder = RESEARCH / 's08/independent_ledgers'
    result = read(folder / 'result.json')
    protocol = (folder / 'protocol.json').read_bytes()
    assert result['protocol']['sha256'] == sha256(protocol).hexdigest()
    assert result['protocol']['bytes'] == len(protocol) and result['reserved_outcomes_read'] is False
    tail = result['event_free_tail_verification']
    assert tail['status'] == 'passed' and tail['reserved_outcomes_read'] is False
    assert [(p['phase'], p['metric_checks'], p['n_total_paths']) for p in tail['phases']] == [('pilot', 270, 256), ('acceptance', 270, 768)]
    rows = result['nominal_controls']
    assert [(r['phase'], r['validation_seed'], r['path_index']) for r in rows] == [('pilot', 80821, 0), ('acceptance', 80831, 0)]
    assert [r['causality_submitted_orders'] for r in rows] == [46, 47]
    for row in rows:
        assert (row['daily_marks'], row['decision_count'], row['state_check_sessions']) == (253, 12, 15)
        assert Decimal(row['max_abs_reconciled_state_error_usd']) < Decimal('1e-18')
        assert row['max_abs_independent_nav_error_usd'] == 0
        split, accrual, payment = row['event_cash']
        assert (split['session'], accrual['session'], payment['session']) == (9, 12, 16)
        assert Decimal(split['shares_after']) == 2 * Decimal(split['shares_before'])
        claim = Decimal(accrual['claim_usd'])
        assert claim == Decimal('89.93704406915160') and Decimal(payment['claim_usd']) == 0
        assert Decimal(payment['active_cash_usd']) - Decimal(accrual['active_cash_usd']) == claim
        assert (row['causality_daily_marks'], row['causality_decisions'], row['future_shock_first_changed_close_session']) == (127, 7, 127)
        assert row['causality_unchanged_order_sessions'] == [1, 22, 43, 64, 85, 106, 127]
        assert row['future_shock_changed_order_sessions'] == [148, 169, 190, 211, 232]


def verify_s09():
    folder = RESEARCH / 's09_multiinput_ledger_prefix'
    result = read(folder / 'result.json')
    protocol = read(folder / 'protocol.json')
    assert result['protocol'] == protocol and protocol['cutoff_signal'] == '2018-03-29'
    assert (result['baseline_common_months'], result['baseline_common_marks']) == (24, 503)
    methods = {'cash', 'equal', 'kelly', 'markowitz', 'markowitz_quarterly'}
    assert set(result['baseline_methods_exact']) == set(result['methods']) == methods
    assert len(result['same_design_by_signal']) == 13
    for row in result['methods'].values():
        assert (row['ledger_marks'], row['independent_daily_rows'], row['order_batches']) == (251, 251, 13)
        assert row['decisions_and_submitted_weights'] == 13 and Decimal(row['challenge_independent_nav_error_usd']) == 0
    for method, before in (('markowitz', '16'), ('kelly', '26')):
        row = result['methods'][method]
        assert (row['price_control_original_buy_shares'], row['price_control_stressed_buy_shares']) == (before, '0')
    controls = result['positive_controls']
    assert controls['adjusted_price_changed_april_warmup']
    assert (controls['membership_may_before_width'], controls['membership_may_after_width']) == (246, 245)
    cash = controls['cash_only_branch_markowitz']
    assert Decimal(cash['held_shares']) * Decimal(protocol['synthetic_cash_per_share_increment_usd']) == Decimal(cash['additional_receivable_and_nav_usd']) == Decimal('7.80')
    item = next(f for f in result['files'] if f['path'].endswith('/protocol.json'))
    assert item['sha256'] == sha256((folder / 'protocol.json').read_bytes()).hexdigest()


def main():
    subprocess.run([sys.executable, '-B', 'checks/r11_build/verify.py'], cwd=ROOT, check=True)
    verify_manifest()
    verify_s02()
    verify_s08()
    verify_s09()
    nasdaq = RESEARCH / 'algorithm_growth/auction_itch_imbalance'
    subprocess.run([sys.executable, '-B', str(nasdaq / 'verify_events.py')], cwd=nasdaq, check=True)
    cutoff = RESEARCH / 'algorithm_growth/auction_itch_cutoff_coverage'
    subprocess.run([sys.executable, '-B', str(cutoff / 'verify_table.py')], cwd=cutoff, check=True)
    print('R12: проверены вложения и результаты S02, S08, S09 и двух расчетов Nasdaq')


if __name__ == '__main__':
    main()
