"""Verify R10 from the unpacked archive without network access."""

from csv import DictReader
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote, urlparse

from build import BUILD, LINK, REPLAY


ROOT = Path(__file__).resolve().parents[2]
POST = ROOT / REPLAY


def run(cwd, *arguments):
    subprocess.run([sys.executable, '-B', *arguments], cwd=cwd, check=True)


def check_links():
    additions = {
        'README.md': 'Дополнение R10', 'STAGE_UPDATE.md': 'Проверки, добавленные после R9',
        'EXTERNAL_INPUTS.md': 'Дополнение R10',
    }
    documents = [(path, path.read_text(encoding='utf-8')) for path in POST.rglob('*.md')]
    build_readme = ROOT / BUILD / 'README.md'
    documents.append((build_readme, build_readme.read_text(encoding='utf-8')))
    for name, heading in additions.items():
        path = ROOT / name
        documents.append((path, path.read_text(encoding='utf-8').split(f'\n## {heading}\n', 1)[1]))
    for document, text in documents:
        for match in LINK.finditer(text):
            link = urlparse(match.group(1))
            if link.scheme or not link.path:
                continue
            target = (document.parent / unquote(link.path)).resolve()
            assert target.is_relative_to(ROOT) and target.is_file(), (document, match.group(1))


def check_s01_receipts():
    audit = POST / 'research/completion/s01_48_source_admission'
    strict = POST / 'research/completion/m06_reserved_release_review/by_month.csv'
    with strict.open(encoding='utf-8', newline='') as stream:
        months = list(DictReader(stream))
    assert len(months) == 48
    assert all(int(row['strict_execution_cash_paths']) == 0 for row in months)
    assert len({row['signal_date'] for row in months}) == len(months)
    for vendor, number, status_field in (('alpaca', 7, 'http_status'), ('algoseek', 3, 'status'),
                                          ('databento', 3, 'http_status')):
        receipt = json.loads((audit / f'{vendor}_access.json').read_bytes())
        assert receipt['authenticated'] is False
        assert [request[status_field] for request in receipt['requests']] == [401] * number
    massive = json.loads((audit / 'massive_catalog.json').read_bytes())
    boundaries = POST / 'research/completion/s01_boundary_evidence_gap/by_boundary.csv'
    assert sha256(boundaries.read_bytes()).hexdigest() == massive['calendar_sha256']
    with boundaries.open(encoding='utf-8', newline='') as stream:
        sessions = [row['session'] for row in DictReader(stream)]
    assert [row['session'] for row in massive['files']] == sessions
    assert len(set(sessions)) == len(sessions) == 49
    assert sum(row['size_bytes'] for row in massive['files']) == 86_540_104_241
    assert [row['http_status'] for row in massive['pilot_anonymous_range_get']] == [403, 403]


def check_s02_receipts():
    audit = POST / 'research/s02_extension_1990'
    with (audit / 'diagnostic_253_monthly.csv').open(encoding='utf-8', newline='') as stream:
        published = {row['date']: int(row['admitted_union']) for row in DictReader(stream)}
    assert len(published) == 120 and sum(count >= 200 for count in published.values()) == 46
    screen = json.loads((audit / 'finnhub_window_screen.json').read_bytes())
    overlap = json.loads((audit / 'finnhub_window_overlap.json').read_bytes())
    assert screen['source_sha256_by_month'] == overlap['source_sha256_by_month']
    assert len(screen['source_sha256_by_month']) == 50 and screen['window_sessions'] == overlap['window_sessions'] == 253
    assert len(screen['windows']) == len(overlap['windows']) == 39
    initial_possible = set()
    after_overlap = set()
    before_close = set()
    per_issue = set()
    for window, reconciliation in zip(screen['windows'], overlap['windows']):
        day = window['signal']
        old = published[day]
        assert reconciliation['signal'] == day
        assert old == window['existing_admitted'] == reconciliation['existing_admitted']
        assert window['shortfall'] == reconciliation['shortfall'] == 200 - old
        for name, item in window['candidate_counts'].items():
            if not name.startswith('last_before_close_plus_'):
                continue
            checked = reconciliation['candidate_counts'][name]
            candidates = item['with_one_matching_alias']
            overlap_count = checked['existing_overlap']
            assert checked['with_one_matching_alias'] == candidates
            assert 0 <= overlap_count <= min(old, candidates)
            assert checked['new_candidates'] == candidates - overlap_count
            if old + item['with_any_matching_alias'] >= 200:
                initial_possible.add(day)
            if old + checked['new_candidates'] >= 200:
                after_overlap.add(day)
                if name == 'last_before_close_plus_0m':
                    before_close.add(day)
        upper = reconciliation['individual_fixed_cutoffs_upper_bound']
        assert upper['conditional_total'] == old + upper['new_candidates']
        if upper['conditional_total'] >= 200:
            per_issue.add(day)
    assert len(initial_possible) == 7 and not before_close
    assert after_overlap == {'1996-01-31', '1996-02-29'}
    assert per_issue == after_overlap | {'1993-02-26', '1994-06-30', '1994-07-29'}


def main():
    run(ROOT, 'checks/verify_review.py')
    run(POST, '-m', 'tools.s09.m04_nav_attribution', '--check')
    run(POST, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_s01_auction_fill_identification.py')
    run(POST, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*merger_ledger.py')
    check_s01_receipts()
    check_s02_receipts()
    check_links()
    print('Дополнение R10 проверено. М04 и тесты S01 запущены. По S02 сверены сохраненные расчеты')


if __name__ == '__main__':
    main()
