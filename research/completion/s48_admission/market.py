"""Дневные отметки, сделки и свидетельства о торговых границах S01."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
from datetime import date
from decimal import Decimal
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from zipfile import ZipFile

from research.completion.s01_48_source_admission import auction_audit, audit as source
from research.completion.s01_cta_prior_day import audit as prior_day
from research.completion.s01_nasdaq_cross_volume import audit as cross_volume
from research.completion.s01_nasdaq_nocp import audit as nocp
from tools.data_foundation.sources_cta_summary import parse_summary


CTA_ARCHIVES = (
    'VKR_S01_OCT23_FUND_PRICE_SOURCES_2026-11-30.zip',
    'VKR_S01_KRS_QUARTERLY_ANCHORS_SOURCES_2026-11-30.zip',
    'VKR_S08_ANNUAL_CTA_2026-12-02.zip',
    'VKR_S01_KRS_HOLDINGS_SOURCES_2026-11-30.zip',
)
CROSS_ARCHIVE = 'VKR_S01_NASDAQ_CROSSSTATS_49_SOURCES_2026-11-29.zip'
SCOPE = 'vkr_s01_full_admission_2026-11-27/raw'
OCTOBER = 'S01_A_2026-12-12_draft/inputs'


def _read_rows(path):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt', encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _read_json(path):
    return json.loads(path.read_bytes())


def _hash(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _must(condition, message):
    if not condition:
        raise ValueError(message)


class _ReadOnlySource:
    def __init__(self, read):
        self.read = read

    def __truediv__(self, name):
        return SimpleNamespace(read_bytes=lambda: self.read(name))


def _locate_cta(transfer, directories, receipts, stack):
    names = {r['file']: day for day, r in receipts.items()}
    files = defaultdict(list)
    archives = {}
    for folder in directories:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob('CTA.Summary.EODSUM.*.csv*')):
            name = path.name.removesuffix('.gz')
            if name in names:
                files[names[name]].append((name, path.read_bytes, path.suffix == '.gz', None))
    for basename in CTA_ARCHIVES:
        path = transfer / basename
        if not path.is_file():
            continue
        archive = stack.enter_context(ZipFile(path))
        entries = set()
        for member in archive.namelist():
            name = PurePosixPath(member).name.removesuffix('.gz')
            if name not in names:
                continue
            _must(name not in entries, f'Повтор EODSUM {name} в {basename}')
            entries.add(name)
            files[names[name]].append((name, lambda m=member, a=archive: a.read(m), member.endswith('.gz'), basename))
        if entries:
            archives[basename] = path
    return files, archives


def _load_cta(transfer, directories, targets, receipts):
    marks, chosen, attempts = {}, {}, []
    used_archives = set()
    normalized = None
    with ExitStack() as stack:
        files, archives = _locate_cta(transfer, directories, receipts, stack)
        for day, candidates in sorted(files.items()):
            receipt = receipts[day]
            for name, read, compressed, archive in candidates:
                try:
                    packed = read()
                    body = gzip.decompress(packed) if compressed else packed
                except (OSError, EOFError) as error:
                    attempts.append({'session': day, 'file': name, 'archive': archive,
                                     'reason': type(error).__name__})
                    continue
                actual = {'file': name, 'bytes': len(body), 'sha256': sha256(body).hexdigest()}
                if actual != receipt:
                    attempts.append({'session': day, **actual, 'archive': archive, 'reason': 'snapshot_differs'})
                    continue
                parsed, _, _, _ = parse_summary(body, targets[day], date.fromisoformat(day))
                marks[day] = {row['source_symbol']: (row['cta_primary_listing_market'], row['cta_primary_close_usd'])
                              for row in parsed if row['cta_primary_close_usd'] is not None
                              and row['cta_primary_close_usd'] > 0 and row['cta_primary_volume']}
                if day == '2023-06-05':
                    wrapper = _ReadOnlySource(lambda _: body)
                    normalized = source.panel.recover_padded_venue(wrapper, targets, marks, {day: actual})
                chosen[day] = {**actual, 'archive': archive}
                if archive:
                    used_archives.add(archive)
                break
        archive_hashes = {name: _hash(archives[name]) for name in sorted(used_archives)}
    return marks, chosen, attempts, archive_hashes, normalized


def _load_late_quotes(completion, transfer, schedules, pools, lookups):
    directory = completion / 's01_nasdaq_nocp'
    frozen = _read_json(directory / 'evidence.json')
    dated = _read_rows(directory / 'dated_nocp.csv')
    broader = _read_rows(directory / 'boundary_nocp.csv')
    path = transfer / SCOPE / 'nasdaq_nocp_2026-11-27'
    raw_symbols = {
        ticker for ticker, receipt in frozen['nocp_receipts'].items()
        if (path / f'{ticker}.json').is_file()
    }
    direct_symbols, failed_symbols = set(), []
    rows_by_symbol = defaultdict(list)
    for row in [*dated, *broader]:
        rows_by_symbol[row['symbol']].append(row)
    for ticker in sorted(raw_symbols):
        candidate = path / f'{ticker}.json'
        receipt = frozen['nocp_receipts'][ticker]
        if candidate.stat().st_size != receipt['bytes'] or _hash(candidate) != receipt['sha256']:
            failed_symbols.append(ticker)
            continue
        prices, measured = nocp.read_nocp(path, ticker)
        _must(measured == receipt, f'Квитанция Historical NOCP изменилась у {ticker}')
        direct_symbols.add(ticker)
        for row in rows_by_symbol[ticker]:
            value = prices.get(row['session'])
            _must((str(value) if value is not None else '') == row['nasdaq_nocp_usd'],
                  f'Расходится Historical NOCP {ticker}, {row["session"]}')

    raw_prefix = path / 'itch'
    direct_directory_days = []
    if all((raw_prefix / date.fromisoformat(day).strftime('%m%d%y')).with_suffix(ext).is_file()
           for day in nocp.DATES for ext in ('.gz.prefix', '.json')):
        raw_receipts, actual = nocp.dated_issues(
            raw_prefix, schedules, lookups, {signal: {'pre_signal': pool} for signal, pool in pools.items()},
        )
        expected = [{name: value for name, value in row.items() if name != 'nasdaq_nocp_usd'} for row in dated]
        actual_text = [{name: str(value) for name, value in row.items()} for row in actual]
        _must(raw_receipts == frozen['itch_receipts'] and actual_text == expected,
              'Датированный справочник ITCH расходится с сохраненными ключами')
        direct_directory_days = sorted(raw_receipts)

    marks = {}
    for is_dated, rows in ((True, dated), (False, broader)):
        for row in rows:
            signal, security, day = row['signal'], row['security_id'], row['session']
            association = lookups[signal, day].get(security)
            _must(security in pools[signal] and day in schedules[signal] and association is not None
                  and association[0] == row['symbol'] and association[1] in (None, 'NASDAQ'),
                  f'Ключ NOCP не согласован с сигналом {signal}, {security}, {day}')
            if row['nasdaq_nocp_usd']:
                from_raw = row['symbol'] in direct_symbols
                marks[signal, security, day] = {
                    'price': 'nocp_primary_dated' if is_dated else 'nocp_diagnostic',
                    'source': 'nasdaq_nocp:' + ('raw_nocp' if from_raw else 'receipt_nocp')
                    + (':raw_itch' if is_dated and day in direct_directory_days
                       else ':receipt_itch' if is_dated else ':prior_itch'),
                    'venue': 'NASDAQ',
                }
    parent_quotes = _read_rows(directory / 'cmcsa_versant.csv')
    late_signal = parent_quotes[0]['signal']
    _must([row['session'] for row in parent_quotes] == schedules[late_signal],
          'Корпоративная оценка CMCSA не покрывает последний интервал')
    _must(all('CUSIP.' + row['parent_cusip'] in pools[late_signal] for row in parent_quotes),
          'Выпуск CMCSA отсутствует на последнем сигнале')
    for row in parent_quotes:
        key = late_signal, 'CUSIP.' + row['parent_cusip'], row['session']
        marks.setdefault(key, {'price': 'nocp_diagnostic', 'source': 'nasdaq_nocp:cmcsa_versant_receipt',
                               'venue': 'NASDAQ'})
    return marks, {
        'direct_nocp_symbols': len(direct_symbols), 'nocp_snapshot_mismatches': failed_symbols,
        'direct_itch_dates': direct_directory_days,
        'dated_nocp_links': sum(bool(row['nasdaq_nocp_usd']) for row in dated),
        'prior_listing_nocp_links': sum(bool(row['nasdaq_nocp_usd']) for row in broader),
        'prior_listing_nocp_physical_pairs': len({
            (row['security_id'], row['session']) for row in broader if row['nasdaq_nocp_usd']
        }),
        'terminal_parent_child_diagnostic_days': len(parent_quotes),
        'source_receipt_sha256': _hash(directory / 'evidence.json'),
    }


def _cta_cells(completion, schedules, pools, lookups, prints):
    path = completion / 's01_identity_continuity/by_signal.csv'
    nyse_source = 's01_48_source_admission/trade_issue_rows.csv:matched_cta_close'
    claims = {key: ('NYSE', Decimal(row['price_usd']), nyse_source) for key, row in prints.items()}
    for row in _read_rows(path):
        signal, issue = row['signal'], row['security_id']
        if issue not in pools[signal]:
            continue
        for side, expected_day in (('entry', schedules[signal][0]), ('end', schedules[signal][-1])):
            day = row[side]
            value = row[f'{side}_dated_cta_usd']
            if not value:
                continue
            key = signal, issue, day
            route = lookups[signal, day].get(issue)
            venue = {'XNYS': 'NYSE', 'XNAS': 'NASDAQ'}[row[f'{side}_venue']]
            _must(day == expected_day and route == (row[f'{side}_ticker'], venue),
                  f'Датированный ключ CTA листинга не согласован с маршрутом {key}')
            expected = (venue, Decimal(value), 's01_identity_continuity/by_signal.csv')
            if key in claims:
                _must(claims[key][:2] == expected[:2], f'Две квитанции CTA расходятся {key}')
            claims[key] = expected
    return claims, _hash(path)


def _cta_grid(root, schedules, pools, rosters, lookups, retired, marks, receipts, supplemental, known_cells, chicago):
    completion = root / 'research/completion'
    path_file = completion / 's01_primary_price_panel/pre_signal_priced_issues.csv'
    archived_paths = set()
    for row in _read_rows(path_file):
        signal, security = row['signal'], row['security_id']
        _must(security in pools[signal] and rosters[signal][security] == row['ticker'],
              f'Квитанция полных путей использует другой состав {signal}, {security}')
        _must((signal, security) not in archived_paths, f'Повтор полного пути {signal}, {security}')
        archived_paths.add((signal, security))
    oct_path = completion / 's01_oct23_integration/result/sessions.csv'
    oct_signal = '2023-09-29'
    october = {f'I{index:03d}': issue for index, issue in enumerate(sorted(pools[oct_signal]), start=1)}
    for row in _read_rows(oct_path):
        key = oct_signal, october[row['issue']], row['session']
        if row['daily_price'] == 'diagnostic_fund_archive':
            _must(key not in supplemental, 'Повтор диагностического слоя октября')
            supplemental[key] = {'price': 'october_diagnostic', 'source': 'october:fund_archive_receipt'}

    grid = {}
    direct_prices, observed_missing, receipt_prices, receipt_cells = Counter(), Counter(), Counter(), Counter()
    direct_complete, verified_complete = Counter(), Counter()
    by_mode = Counter()
    for signal, sessions in schedules.items():
        for issue in sorted(pools[signal]):
            valid = 0
            direct_venues, known_venues = set(), set()
            cta_marks = 0
            for day in sessions:
                key = signal, issue, day
                if issue in retired and day >= retired[issue]['first_session_with_successor']:
                    grid[key] = {'price': 'unverified', 'identity': 'retired',
                                 'source': 'dated_issuer_notice:retired_issue_evidence'}
                    continue
                route = lookups[signal, day].get(issue)
                if route is None:
                    grid[key] = {'price': 'unverified', 'identity': 'unverified',
                                 'source': 'dated_roster:ambiguous_symbol'}
                    continue

                symbol, expected = route
                identity = 'dated' if expected or key in chicago else 'ticker_mapped'
                observed = marks.get(day, {}).get(symbol) if day in marks else None
                claim = known_cells.get(key)
                if observed and expected in (None, observed[0]):
                    if claim:
                        _must((observed[0], Decimal(str(observed[1]))) == claim[:2],
                              f'Прямой CTA разошелся с квитанцией за {key}')
                    grid[key] = {'price': 'cta_primary_raw', 'identity': identity,
                                 'source': receipts[day]['file'], 'venue': observed[0]}
                    direct_prices[signal] += 1
                    direct_venues.add(observed[0])
                    known_venues.add(observed[0])
                    valid += 1
                    cta_marks += 1
                elif day not in marks and claim:
                    venue, _, record_source = claim
                    _must(expected in (None, venue), f'Квитанция CTA относится к другой площадке {key}')
                    grid[key] = {'price': 'cta_primary_cell_receipt', 'identity': identity,
                                 'source': record_source, 'venue': venue}
                    receipt_cells[signal] += 1
                    known_venues.add(venue)
                    cta_marks += 1
                elif day not in marks and (signal, issue) in archived_paths:
                    grid[key] = {'price': 'cta_primary_path_receipt', 'identity': identity,
                                 'source': 's01_primary_price_panel/pre_signal_priced_issues.csv',
                                 'venue': expected or ''}
                    receipt_prices[signal] += 1
                    if expected:
                        known_venues.add(expected)
                    cta_marks += 1
                else:
                    _must(not claim, f'Прямой CTA не подтверждает сохраненную клетку {key}')
                    _must((signal, issue) not in archived_paths,
                          f'Первичная CTA противоречит квитанции полного пути {signal}, {issue}, {day}')
                    alternate = supplemental.get(key)
                    if alternate:
                        grid[key] = {'identity': 'dated' if alternate['price'] == 'nocp_primary_dated' else identity,
                                     **alternate}
                        by_mode[alternate['price']] += 1
                    elif day in marks:
                        grid[key] = {'price': 'cta_observed_missing', 'identity': identity,
                                     'source': receipts[day]['file']}
                        observed_missing[signal] += 1
                    else:
                        grid[key] = {'price': 'unverified', 'identity': identity,
                                     'source': 's01_48_source_admission/evidence.json:receipt_without_issue'}
            direct_complete[signal] += int(valid == len(sessions) and len(direct_venues) == 1)
            verified_complete[signal] += int(cta_marks == len(sessions) and len(known_venues) <= 1)

    aggregate = _read_rows(completion / 's01_48_source_admission/by_month.csv')
    published = {row['signal']: int(row['full_daily_same_venue']) for row in aggregate}
    _must(published.keys() == schedules.keys(), 'Изменился календарь ценовой квитанции')
    _must(all(count <= published[signal] for signal, count in verified_complete.items()),
          'Поименная сверка превысила опубликованную ширину')
    _must(all(verified_complete[signal] == published[signal] for signal, days in schedules.items()
              if all(day in marks for day in days)), 'Полный повтор по сырью разошелся с квитанцией CTA')
    return grid, {
        'priced_paths_published': published, 'priced_paths_direct': dict(direct_complete),
        'priced_paths_keyed': dict(verified_complete), 'keyed_path_receipt_count': len(archived_paths),
        'raw_price_cells': dict(direct_prices), 'raw_missing_primary_cells': dict(observed_missing),
        'path_receipt_price_cells': dict(receipt_prices), 'cell_receipt_price_cells': dict(receipt_cells),
        'supplemental_price_cells': dict(by_mode),
        'path_keys_sha256': _hash(path_file),
    }


def _cross_stats(completion, transfer, schedules, lookups, pools):
    folder = completion / 's01_nasdaq_cross_volume'
    receipt_file = folder / 'sources.json'
    receipts = _read_json(receipt_file)
    scoped = [row for row in _read_rows(folder / 'boundary_links.csv.gz') if row['pre_signal_scope'] == 'True']
    linked = {(row['signal'], row['security_id'], row['session']): row for row in scoped}
    _must(len(linked) == len(scoped), 'Повтор ключа CrossStats')
    for (signal, issue, day), row in linked.items():
        _must(issue in pools[signal] and day in (schedules[signal][0], schedules[signal][-1])
              and lookups[signal, day][issue][0] == row['symbol'] and int(row['nasdaq_closing_cross_shares']) > 0,
              f'Некорректная связь объема CrossStats {signal}, {issue}, {day}')
    path = transfer / CROSS_ARCHIVE
    if not path.is_file():
        return linked, {'mode': 'linked_receipt', 'receipts_sha256': _hash(receipt_file),
                        'positive_links': len(linked)}
    with ZipFile(path) as archive:
        reports, _ = cross_volume.reports_from_raw(_ReadOnlySource(archive.read), receipts)
    _must(reports.keys() == {day for days in schedules.values() for day in (days[0], days[-1])},
          'Поставка CrossStats не согласована с календарем')
    replay = {}
    for signal, days in schedules.items():
        for day in (days[0], days[-1]):
            for issue in pools[signal]:
                route = lookups[signal, day].get(issue)
                match = reports[day].get(route[0]) if route else None
                if match and match[2] > 0:
                    replay[signal, issue, day] = match
    expected = {key: (int(row['crossstats_line']), row['crossstats_listing_market'],
                      int(row['nasdaq_closing_cross_shares'])) for key, row in linked.items()}
    _must(replay == expected, 'Прямой повтор CrossStats разошелся с реестром')
    return linked, {'mode': 'raw', 'archive': path.name, 'archive_sha256': _hash(path),
                    'receipts_sha256': _hash(receipt_file), 'positive_links': len(linked),
                    'positive_issue_sessions': len({(issue, day) for _, issue, day in linked})}


def _corrections(completion, transfer, directories, edges):
    reports_path = completion / 's01_cta_prior_day/by_report.csv'
    reports = _read_rows(reports_path)
    cx_path = completion / 's01_48_source_admission/correction_receipts.json'
    cx = _read_json(cx_path)
    _must(set(cx['files']) == edges == {row['boundary'] for row in reports},
          'Отчеты исправлений не покрывают замороженные границы')
    raw_cxe = {}
    for day, receipt in cx['files'].items():
        for directory in directories:
            path = directory / receipt['file']
            if path.is_file() and path.stat().st_size == receipt['bytes'] and _hash(path) == receipt['sha256']:
                actual = auction_audit.correction_audit(directory, [day])
                _must(actual['files'][day] == receipt
                      and actual['closing_changes'] == [row for row in cx['closing_changes'] if row['session'] == day],
                      f'Прямой повтор CXE разошелся за {day}')
                raw_cxe[day] = receipt['sha256']
                break
    prior_path = transfer / SCOPE / 'cta_prior_day_2026-11-27'
    selected = [(report['boundary'], report['report']) for report in reports
                if (prior_path / f"CTA.Summary.PRIORDAY.{report['report'].replace('-', '')}.csv.gz").is_file()]
    raw_prior = {}
    if selected:
        replay, _, _ = prior_day.audit(prior_path, selected)
        expected = {row['boundary']: row for row in reports}
        for row in replay:
            saved = expected[row['boundary']]
            _must({name: str(value) for name, value in row.items()} == saved,
                  f'Прямой повтор PRIORDAY за {row["boundary"]} разошелся с квитанцией')
            raw_prior[row['boundary']] = row['sha256_uncompressed']

    changing = {(row['session'], row['Symbol'].strip()) for row in cx['closing_changes']}
    return changing, {
        'cta_cxe_receipt_dates': len(cx['files']), 'cta_cxe_raw': raw_cxe, 'closing_cxe_changes': len(changing),
        'cta_prior_day_receipt_dates': len(reports), 'cta_prior_day_raw': raw_prior,
        'cxe_receipts_sha256': _hash(cx_path), 'prior_day_receipts_sha256': _hash(reports_path),
        'cta_prior_day_rows_referencing_boundary': sum(int(row['rows_referencing_boundary']) for row in reports),
        'complete_correction_chain_dates': 0,
    }


def _nyse_prints(completion, directories, schedules, lookups, pools, marks):
    directory = completion / 's01_48_source_admission'
    receipt_path = directory / 'trade_receipts.json'
    receipts = _read_json(receipt_path)
    alias = _read_json(directory / 'cta_aliases.json')
    linked = {}
    rows_by_day = defaultdict(list)
    physical = {}
    for row in _read_rows(directory / 'trade_issue_rows.csv'):
        signal, issue, day = row['signal'], row['security_id'], row['session']
        key = signal, issue, day
        _must(row['side_of_interval'] in {'entry', 'exit'} and day in receipts
              and day == schedules[signal][0 if row['side_of_interval'] == 'entry' else -1]
              and issue in pools[signal] and key not in linked,
              f'Некорректный ключ принта {key}')
        _must(lookups[signal, day][issue][0] == row['cta_symbol']
              and lookups[signal, day][issue][1] in (None, 'NYSE')
              and row['market_trade_ids'] and int(row['volume']) > 0 and Decimal(row['price_usd']) > 0
              and row['latest_status_before_first_trade_et'] <= row['first_trade_time_et'] <= row['last_trade_time_et'],
              f'Некорректное доказательство принта {key}')
        terms = {name: value for name, value in row.items() if name not in {'signal', 'side_of_interval'}}
        identical = physical.setdefault((issue, day), terms)
        _must(identical == terms, f'Обе стороны границы получили разный принт {issue}, {day}')
        linked[key] = row
        rows_by_day[day].append(row)

    direct = {}
    fields = ('nyse_trade_symbol', 'price_usd', 'volume', 'market_trade_ids', 'first_trade_time_et',
              'last_trade_time_et', 'latest_status_before_first_trade_et')
    for day, receipt in receipts.items():
        for directory_candidate in directories:
            path = directory_candidate / receipt['file']
            if not (path.is_file() and path.stat().st_size == receipt['bytes'] and _hash(path) == receipt['sha256']):
                continue
            if day not in marks:
                continue
            routes = [signal for signal, days in schedules.items() if day in (days[0], days[-1])]
            by_symbol = defaultdict(set)
            for signal in routes:
                for issue, (symbol, _) in lookups[signal, day].items():
                    by_symbol[symbol].add(issue)
            cta_by_trade = {alias.get(next(iter(issues)), {}).get('nyse_trade_symbol', symbol): symbol
                            for symbol, issues in by_symbol.items() if len(issues) == 1}
            _must(len(cta_by_trade) == sum(len(issues) == 1 for issues in by_symbol.values()),
                  f'Конфликт символов NYSE за {day}')
            prints, counts = auction_audit.match_market_prints(path, marks[day], cta_by_trade)
            replayed = {(signal, issue, day) for signal in routes for issue in pools[signal]
                        if (route := lookups[signal, day].get(issue)) and route[1] in (None, 'NYSE')
                        and route[0] in prints}
            _must(replayed == {(row['signal'], row['security_id'], day) for row in rows_by_day[day]},
                  f'Полная лента NYSE разошлась по ключам за {day}')
            _must(all(str(prints[row['cta_symbol']][name]) == row[name]
                      for row in rows_by_day[day] for name in fields)
                  and all(counts[name] == receipt[name] for name in counts),
                  f'Сообщения NYSE расходятся с квитанцией за {day}')
            direct[day] = receipt['sha256']
            break
    return linked, {
        'receipt_dates': sorted(receipts), 'direct_nyse_dates_sha256': direct,
        'physical_pairs': len(physical), 'side_links': len(linked),
        'trade_receipts_sha256': _hash(receipt_path), 'trade_links_sha256': _hash(directory / 'trade_issue_rows.csv'),
    }


def load_market(root, transfer, schedules, rosters, pools, *, cta_dirs=()):
    """Загрузить только цены и наблюдения рынка с указанием силы источника."""
    completion = root / 'research/completion'
    price_receipt_file = completion / 's01_48_source_admission/evidence.json'
    price_receipts = _read_json(price_receipt_file)['receipts']
    targets, lookups, retired = source.dated_assignments(root, rosters, schedules)
    _must(targets.keys() == price_receipts.keys(), 'Замороженные CTA и календарь разошлись')
    edges = {day for days in schedules.values() for day in (days[0], days[-1])}
    directories = (*map(Path, cta_dirs), transfer / OCTOBER,
                   transfer / '.research_work/s02_nov27_2026/cta_scale_controls')
    marks, direct, attempts, price_archives, normalized = _load_cta(transfer, directories, targets, price_receipts)
    supplemental, late_audit = _load_late_quotes(completion, transfer, schedules, pools, lookups)
    prints, trade_audit = _nyse_prints(completion, directories, schedules, lookups, pools, marks)
    known_cells, identity_receipt = _cta_cells(completion, schedules, pools, lookups, prints)
    chicago_path = completion / 's01_48_source_admission/chicago_identity_receipt.json'
    chicago_receipt = _read_json(chicago_path)
    chicago_keys = set()
    for signal, cohort in chicago_receipt['cohorts'].items():
        keys = {key for key in prints if key[0] == signal and key[2] == chicago_receipt['session']}
        if len(keys) == cohort['market_prints_with_exact_cusip_and_symbol']:
            chicago_keys.update(keys)
    prices, price_audit = _cta_grid(
        root, schedules, pools, rosters, lookups, retired, marks, direct, supplemental, known_cells, chicago_keys,
    )
    cross, cross_audit = _cross_stats(completion, transfer, schedules, lookups, pools)
    changes, correction_audit = _corrections(completion, transfer, directories, edges)
    boundaries = {}
    cta_raw_cxe = correction_audit['cta_cxe_raw']
    cta_raw_prior = correction_audit['cta_prior_day_raw']
    for signal, dates in schedules.items():
        for day in (dates[0], dates[-1]):
            for issue in sorted(pools[signal]):
                key = signal, issue, day
                price = prices[key]
                match = prints.get(key)
                active_route = lookups[signal, day].get(issue)
                corrections = []
                if active_route:
                    corrections.append('cta_cxe_raw' if day in cta_raw_cxe else 'cta_cxe_receipt')
                    corrections.append('cta_prior_day_raw' if day in cta_raw_prior else 'cta_prior_day_receipt')
                resolved_listing = active_route and (
                    active_route[1] or price.get('venue')
                    and price['price'] in {'cta_primary_raw', 'cta_primary_cell_receipt', 'nocp_primary_dated'}
                )
                if day in trade_audit['direct_nyse_dates_sha256']:
                    report = 'nyse_trades:raw'
                elif day in trade_audit['receipt_dates']:
                    report = 'nyse_trades:linked_receipt'
                else:
                    report = 'nyse_trades:source_unavailable'
                if not match and day in trade_audit['receipt_dates']:
                    report += ':no_matching_key'
                boundaries[key] = {
                    'print_ref': match['market_trade_ids'] if match else '',
                    'trade_status': 'not_halted' if match else 'unverified',
                    'correction_chain': 'sampled_incomplete' if active_route else 'unverified',
                    'listing': 'dated' if match or resolved_listing else 'unverified',
                    'crossstats': key in cross, 'source': report,
                    'correction_source': '|'.join(corrections) or 'unresolved_issue_mapping',
                    'closing_cxe_change': bool(active_route and (day, active_route[0]) in changes),
                }
    audit = {
        'cta_receipt_sha256': _hash(price_receipt_file), 'cta_receipt_dates': len(price_receipts),
        'cta_direct_by_date': direct, 'cta_direct_boundary_dates': sorted(edges & direct.keys()),
        'cta_receipt_only_dates': sorted(price_receipts.keys() - direct.keys()),
        'cta_failed_local_candidates': attempts, 'cta_used_archive_sha256': price_archives,
        'cta_padded_venue_raw_repeat': normalized, 'cta_identity_by_signal_sha256': identity_receipt,
        'chicago_identity_receipt_sha256': _hash(chicago_path), 'chicago_side_links': len(chicago_keys),
        'priced': price_audit, 'nyse_prints': trade_audit, 'corrections': correction_audit,
        'crossstats': cross_audit, 'nasdaq_marks': late_audit,
    }
    return prices, boundaries, audit
