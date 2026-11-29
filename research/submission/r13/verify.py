"""Проверить унаследованный комплект и сохраненные результаты R13 без сети"""

from collections import Counter
from csv import DictReader
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import posixpath
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree
from zipfile import ZipFile

from build import BUILD, HERE, REPLAY, REPOSITORY, base_builder, blob

ROOT = HERE.parents[1]
POST = ROOT / REPLAY
RESEARCH = POST / 'research'


def read(path):
    return json.loads(path.read_bytes())


def verify_document(original, rendered, path, manifest):
    pattern = base_builder().LINK
    old, new = list(pattern.finditer(original)), list(pattern.finditer(rendered))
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
                bundled = next((f'{prefix}/{target}' for prefix in ('m08', 'checks/post_r12', 'checks/post_r11', 'checks/post_r9')
                                if (ROOT / prefix / target).is_file()), None)
                if bundled:
                    expected = posixpath.relpath(bundled, posixpath.dirname(f'{REPLAY}/{path}')) + marker + fragment
                    assert after.group(1) == expected, path
                else:
                    stem = f"{REPOSITORY}/{{kind}}/{manifest['source_revision']}/{quote(target)}{marker}{fragment}"
                    assert after.group(1) in (stem.format(kind='blob'), stem.format(kind='tree')), path
        left, right = before.end(), after.end()
    assert original[left:] == rendered[right:], path


def verify_manifest():
    manifest = read(HERE / 'manifest.json')
    for path, expected in manifest['source_files'].items():
        actual = POST / path
        assert actual.is_file() and actual.resolve().is_relative_to(POST)
        original = HERE / 'original' / path if path.endswith('.md') else actual
        assert original.resolve().is_relative_to(ROOT) and blob(original.read_bytes()) == expected, path
        if path.endswith('.md'):
            verify_document(original.read_text(encoding='utf-8'), actual.read_text(encoding='utf-8'), path, manifest)
    pattern = base_builder().LINK
    for path in [*POST.rglob('*.md'), HERE / 'README.md']:
        check_links(path, path.read_text(encoding='utf-8'), pattern)
    for name, heading in (('README.md', 'Дополнение R13'), ('STAGE_UPDATE.md', 'Проверки, добавленные в R13'),
                          ('EXTERNAL_INPUTS.md', 'Дополнение R13')):
        path = ROOT / name
        check_links(path, path.read_text(encoding='utf-8').split(f'\n## {heading}\n', 1)[1], pattern)


def check_links(path, text, pattern):
    for match in pattern.finditer(text):
        url = urlparse(match.group(1))
        if url.scheme or not url.path:
            continue
        target = (path.parent / unquote(url.path)).resolve()
        assert target.is_relative_to(ROOT) and target.is_file(), (path, match.group(1))


def verify_transfer():
    folder = RESEARCH / 'algorithm_growth/auction_itch_cutoff_transfer'
    prior = ROOT / 'checks/post_r12/research/algorithm_growth/auction_itch_cutoff_coverage'
    with TemporaryDirectory(prefix='vkr-r13-transfer-') as temp:
        parent = Path(temp)
        current = parent / folder.name
        old = parent / prior.name
        shutil.copytree(folder, current)
        old.mkdir()
        for name in ('verify_table.py', 'result.json'):
            shutil.copyfile(prior / name, old / name)
        subprocess.run([sys.executable, '-B', str(current / 'verify_table.py')], check=True)
        output = subprocess.run([sys.executable, '-B', str(current / 'compare.py')], stdout=subprocess.PIPE, check=True).stdout
        assert output == (folder / 'comparison.json').read_bytes()
    comparison = read(folder / 'comparison.json')
    assert set(comparison) == {'2019-12-30', '2020-01-30'}
    for day, positive, total, joint, price in (('2019-12-30', 2460, 3511, (341, 2457), (1459, 2457)),
                                               ('2020-01-30', 2722, 3549, (529, 2722), (1586, 2722))):
        row = comparison[day]
        assert (row['cohort']['positive_q'], row['cohort']['listed_production_unbroken_q']) == (positive, total)
        checks = row['protocol_checks_before_155800']
        assert checks['joint_match_less_than_half'] == {'count': joint[0], 'denominator': joint[1], 'met': True}
        assert checks['price_error_gt_5bps_more_than_half'] == {'count': price[0], 'denominator': price[1], 'met': True}
    receipt = read(folder / 'input-receipt.json')
    archive = read(folder / 'archive-verification.json')
    assert (receipt['bytes'], receipt['sha256'], receipt['date']) == (archive['archive_bytes'], archive['archive_sha256'], archive['source_date'])
    assert archive['gzip_test_exit_code'] == 0 and archive['gzip_crc_and_eof_ok']


def verify_wmt():
    folder = RESEARCH / 'completion/s01_wmt_nasdaq_cross'
    result = read(folder / 'result.json')
    stream, source, counts = result['stream'], result['source'], result['counts']
    assert (stream['records'], stream['uncompressed_bytes'], stream['broken_messages']) == (589560010, 18748201114, 0)
    assert (stream['system_open'], stream['system_close']) == (1, 1)
    assert source['archive_bytes'] == 7929915419 and source['sha256'] == 'b6bf2f5dbd87445e37a58951c6119908ef0ea559ca373be80a0346ab73e14d66'
    assert source['gzip_crc_and_eof'] == 'verified_by_zlib_read_and_close' and source['itch_system_final_C']
    receipt = read(folder / 'download-receipt.json')
    assert (receipt['date'], receipt['url'], receipt['bytes'], receipt['sha256']) == (source['session_date'], source['url'], source['archive_bytes'], source['sha256'])
    assert receipt['etag'].strip('\"') == source['etag']
    assert (receipt['range_responses'], receipt['publisher_done_http_status']) == (119, 404)
    issues = result['issues']
    assert len(issues) == len({item['security_id'] for item in issues}) == counts['issues'] == 442
    assert Counter(item['directory_status'] for item in issues) == counts['directory_status'] == {'unique_R': 440, 'missing_R': 2}
    present = [item for item in issues if item['directory_status'] == 'unique_R']
    assert Counter(item['directory']['category'] + '/' + item['directory']['authenticity'] for item in present) == counts['category_and_authenticity'] == {'N/P': 302, 'Q/P': 137, 'Z/P': 1}
    assert Counter(item['cross_status'] for item in issues) == counts['all_cross_status'] == {'zero_price_or_shares_Q': 300, 'positive_unbroken_Q': 140, 'unknown_no_R': 2}
    primary = [item for item in present if item['directory']['category'] == 'Q' and item['directory']['authenticity'] == 'P']
    assert len(primary) == counts['nasdaq_primary_denominator'] == 137
    for item in primary:
        cross, = item['closing_crosses']
        assert cross['locate'] == item['directory']['locate'] and cross['symbol'] == item['ticker']
        assert cross['shares'] > 0 and cross['price_raw_1e4_usd'] > 0 and cross['broken'] is False
    wmt, = [item for item in issues if item['ticker'] == 'WMT']
    assert wmt == result['wmt'] and wmt['security_id'] == 'CUSIP.931142103'
    directory, cross, history = wmt['directory'], wmt['closing_crosses'][0], wmt['trading_history']
    assert (directory['locate'], directory['category'], directory['authenticity']) == (11652, 'Q', 'P')
    assert (cross['time_ns_et'], cross['price_raw_1e4_usd'], cross['shares'], cross['match'], cross['broken']) == (57600180761677, 1150600, 5257197, 20303239, False)
    assert len(history) == 1 and history[0]['state'] == 'T' and history == wmt['last_H_before_each_Q']
    bridge = read(folder / 'bridge.json')
    assert (bridge['direct_R'], bridge['with_confirmed_bridge_R'], bridge['denominator']) == (440, 442, 442)
    assert bridge['sec_source']['available_in_s02_at_utc'] < '2025-11-28'
    assert [(m['signal_ticker'], m['security_id'], m['itch_ticker'], m['directory']['locate']) for m in bridge['mappings']] == [
        ('BRK-B', 'CUSIP.084670702', 'BRK.B', 1529), ('BF-B', 'CUSIP.115637209', 'BF.B', 1185)]
    for mapping in bridge['mappings']:
        item, = [item for item in issues if item['ticker'] == mapping['signal_ticker']]
        assert item['security_id'] == mapping['security_id'] and item['directory_status'] == 'missing_R'
        assert result['symbol_witnesses'][mapping['itch_ticker']] == [mapping['directory']]
        assert (mapping['directory']['category'], mapping['directory']['authenticity']) == ('N', 'P')


def verify_2026_witness():
    folder = RESEARCH / 'algorithm_growth/auction_itch_2026_witness'
    manifest = read(HERE / 'manifest.json')
    prefix = 'research/algorithm_growth/auction_itch_2026_witness/'
    if not any(path.startswith(prefix) for path in manifest['source_files']):
        return
    required = {'verify_universe.py', 'verify_result.py', 'universe.csv', 'universe-receipt.json', 'input-receipt.json', 'result.json'}
    assert {prefix + name for name in required} <= manifest['source_files'].keys()
    prior = ROOT / 'checks/post_r12/research/s02_2026_public_window/audit.json.gz'
    with TemporaryDirectory(prefix='vkr-r13-witness-') as temp:
        research = Path(temp) / 'research'
        current = research / 'algorithm_growth/auction_itch_2026_witness'
        current.mkdir(parents=True)
        for name in required:
            shutil.copyfile(folder / name, current / name)
        source = research / 's02_2026_public_window'
        source.mkdir()
        shutil.copyfile(prior, source / 'audit.json.gz')
        for program in ('verify_universe.py', 'verify_result.py'):
            subprocess.run([sys.executable, '-B', str(current / program)], check=True)
    result = read(folder / 'result.json')
    source, receipt = result['source'], read(folder / 'input-receipt.json')
    assert (source['date'], source['url'], source['archive_bytes'], source['archive_sha256']) == (receipt['date'], receipt['url'], receipt['bytes'], receipt['sha256'])
    assert source['archive_bytes'] == 17894268560 and source['archive_sha256'] == '1f9d35e12120ef37ea22df9f59dc5207fe51b075b6ccf1c9cdfd09fa566dc1d5'
    assert source['publisher_checksum_listed'] is receipt['publisher_checksum_listed'] is False
    summary = result['coverage']['summary']
    assert summary['analytical_candidates'] == 424
    assert summary['directory_status_counts'] == {'unique': 422, 'missing': 2, 'ambiguous': 0, 'not_available_by_close': 0}
    assert summary['nasdaq_production_denominator'] == 130 and summary['q_status_counts_among_nasdaq_production']['positive'] == 130
    expected = {'AAPL': (2911300, 5947762), 'MSFT': (3907400, 3542759),
                'NVDA': (2051900, 10756324), 'AMZN': (2385500, 5620654)}
    for ticker, (price, shares) in expected.items():
        row = result['fixed_four'][ticker]
        cross, = row['crosses']
        assert row['listing_status'] == 'nasdaq_production' and row['q_status'] == 'positive'
        assert (cross['price_raw_1e4'], cross['shares']) == (price, shares)
    assert result['class_b_diagnostics']['applied_to_primary_counts'] is False
    print('M05: проверены 424 входные связи и сохраненные записи одного дня Nasdaq')


def verify_monthly_rss():
    prefix = 'research/s04_close_acceptance/status/monthly_rss/'
    paths = read(HERE / 'manifest.json')['source_files']
    required = {'audit.json', 'manifest.json', 'nasdaq_rss.zip', 'README.md'}
    if not any(path.startswith(prefix) for path in paths):
        return
    assert {prefix + name for name in required} <= paths.keys()
    folder = POST / prefix
    report_bytes = (folder / 'audit.json').read_bytes()
    archive_bytes = (folder / 'nasdaq_rss.zip').read_bytes()
    report, manifest = json.loads(report_bytes), read(folder / 'manifest.json')
    assert sha256(report_bytes).hexdigest() == manifest['audit_sha256']
    assert sha256(archive_bytes).hexdigest() == manifest['archive_sha256']
    assert (report['cohort_rows'], report['scheduled_sessions'], report['read_sessions']) == (31336, 137, 137)
    assert report['missing_sessions'] == []
    receipts = report['source_receipts']
    days = [r['session'] for r in receipts]
    assert len(days) == len(set(days)) == 137 and days == sorted(days)
    assert (days[0], days[-1]) == ('2010-08-02', '2021-12-01')
    timestamps = [datetime.fromisoformat(r['queried_at']) for r in receipts]
    assert all(value.tzinfo is not None for value in timestamps)
    gaps = [round((b - a).total_seconds(), 6) for a, b in zip(timestamps, timestamps[1:])]
    assert all(gap >= 60 for gap in gaps)
    assert (manifest['first_query_utc'], manifest['last_query_utc']) == (timestamps[0].isoformat(), timestamps[-1].isoformat())
    assert manifest['min_query_interval_seconds'] == min(gaps)
    events = {}
    boundary_counts = Counter()
    namespace = '{http://www.nasdaqtrader.com/}'
    def normalized_date(value):
        return datetime.strptime(value, '%m/%d/%Y').date().isoformat() if value else ''
    with ZipFile(folder / 'nasdaq_rss.zip') as archive:
        names = archive.namelist()
        expected = {f'{day}.{extension}' for day in days for extension in ('xml', 'json')}
        assert len(names) == len(set(names)) == manifest['archive_members'] == 274
        assert set(names) == expected and archive.testzip() is None
        for receipt in receipts:
            day = receipt['session']
            raw = archive.read(f'{day}.xml')
            assert json.loads(archive.read(f'{day}.json')) == receipt
            compact = date.fromisoformat(day).strftime('%m%d%Y')
            assert receipt['url'] == f'https://www.nasdaqtrader.com/rss.aspx?feed=tradehalts&haltdate={compact}&resumedate={compact}'
            assert receipt['status'] == 200 and receipt['bytes'] == len(raw)
            assert receipt['sha256'] == sha256(raw).hexdigest()
            channel = ElementTree.fromstring(raw).find('channel')
            assert channel is not None
            items = channel.findall('item')
            assert receipt['records'] == len(items) == int(channel.findtext(namespace + 'numItems'))
            for item in items:
                fields = [(item.findtext(namespace + key) or '').strip() for key in
                          ('IssueSymbol', 'Mkt', 'ReasonCode', 'HaltDate', 'HaltTime', 'ResumptionDate', 'ResumptionTradeTime')]
                fields[3], fields[5] = normalized_date(fields[3]), normalized_date(fields[5])
                assert day in (fields[3], fields[5])
                if fields[5] > '2021-12-31':
                    fields[5], fields[6] = '', ''
                event = tuple(fields)
                events.setdefault(event, set()).add(day)
                boundary_counts[(fields[3] == day, fields[5] == day)] += 1
    assert report['raw_rows'] == sum(r['records'] for r in receipts) == 3401
    assert report['request_boundary_rows'] == {
        'start_only': boundary_counts[True, False], 'resumption_only': boundary_counts[False, True],
        'both': boundary_counts[True, True],
    }
    assert report['unique_event_records'] == len(events) == 3392
    assert report['revised_start_records'] == sum(n > 1 for n in Counter(event[:5] for event in events).values()) == 6
    matches, incomplete = report['matched_intervals'], report['incomplete_intervals']
    assert report['nominal_session_overlaps'] == len(matches) == 5
    assert report['incomplete_intervals_near_cohort'] == len(incomplete) == 0
    assert report['overlap_reasons'] == dict(sorted(Counter(row['reason'] for row in matches).items()))
    for row in matches + incomplete:
        event = tuple(row[key] for key in ('symbol', 'market', 'reason', 'start_day', 'start_time', 'resume_day', 'resume_time'))
        assert event in events and row['source_sessions'] == sorted(events[event]) and row['session'] in days
    for name, flag in (('open_keys', 'blocks_open'), ('close_keys', 'blocks_close')):
        assert all(isinstance(row[flag], bool) for row in matches)
        assert report[name] == len({(row['session'], row['security_id']) for row in matches if row[flag]}) == 0
    print('S04 RSS: проверены 137 ответов, XML и сохраненные счетчики; отсутствие события не задает статус')


def verify_boundaries():
    folder = RESEARCH / 'completion/s01_nasdaq_emi_boundaries'
    with (folder / 'checks.csv').open(newline='', encoding='utf-8') as f:
        rows = list(DictReader(f))
    calendar = ROOT / 'checks/post_r9/research/completion/s01_boundary_evidence_gap/by_boundary.csv'
    with calendar.open(newline='', encoding='utf-8') as f:
        sessions = {row['session'] for row in DictReader(f)}
    control, *boundaries = rows
    assert len(sessions) == len(boundaries) == 49 and {r['session'] for r in boundaries} == sessions
    with (RESEARCH / 'completion/s01_nyse_auction_charts/by_boundary.csv').open(newline='', encoding='utf-8') as f:
        chart_sessions = {row['session'] for row in DictReader(f) if row['probe'] != 'positive_recent_control'}
    assert chart_sessions == sessions
    assert (control['session'], control['purpose'], control['status'], control['content_length']) == ('2025-12-09', 'positive_control', '200', '7929915419')
    for row in rows:
        day = date.fromisoformat(row['session']).strftime('%m%d%y')
        assert row['url'] == f'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/S{day}-v50.txt.gz'
    assert all(r['purpose'] == 's01_boundary' and r['status'] == '404' and not r['content_length'] for r in boundaries)
    strict = ROOT / 'checks/post_r9/research/completion/m06_reserved_release_review/by_month.csv'
    with strict.open(newline='', encoding='utf-8') as f:
        months = list(DictReader(f))
    assert len(months) == 48 and all(int(row['strict_execution_cash_paths']) == 0 for row in months)


def main():
    subprocess.run([sys.executable, '-B', 'checks/r12_build/verify.py'], cwd=ROOT, check=True)
    verify_manifest()
    verify_transfer()
    verify_wmt()
    verify_2026_witness()
    verify_monthly_rss()
    verify_boundaries()
    print('R13: проверены таблицы двух дней, WMT, мост обозначений и 49 ответов Nasdaq; строгий допуск 0 из 48')


if __name__ == '__main__':
    main()
