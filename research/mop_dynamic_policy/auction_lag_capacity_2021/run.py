"""Check presignal Nasdaq Closing Cross quantity caps on 2021 model orders."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
from statistics import median, quantiles
from zipfile import ZipFile

import pandas as pd

from research.mop_dynamic_policy.transfer_auction_inputs_2021 import run as prepared
from research.mop_dynamic_policy.transfer_inputs_2021 import gaps
from tools.data_foundation import s04_close_replay as replay
from tools.stage_close.s03 import file_info
from . import collect


HERE = Path(__file__).resolve().parent
CROSS = prepared.cross
PROTOCOL = HERE / 'PROTOCOL.md'
PROTOCOL_SHA = '12fa82e7bb290b43e488e39b023c7bdbe640fa946bc2774fa724a6fc3f0ef48b'
PUBLISHED = prepared.HERE / 'result.json'
ANNUAL = HERE.parent / 'transfer_annual_2021/result.json'
PATHS = replay.S04 / 'development_daily_paths.parquet'
EVENTS = replay.S04 / 'development_path_events.parquet'
LEGAL = tuple(CROSS.ROOT / f'research/stages/s02/identity_round{version}/protocol.json' for version in (2, 3))
CURRENT_ALIAS = prepared.ALIASES
CURRENT_MOVES = prepared.CUSIP_MOVES
RATES = (1, 10)
Q_STATUSES = {'q_positive', 'q_zero'}
LAG_IDENTITY_STATUS = {
    'missing_execution_ticker': 'missing_lag_ticker',
    'ambiguous_execution_ticker': 'ambiguous_lag_ticker',
    'ambiguous_execution_cusip': 'ambiguous_lag_cusip',
}


def load_lag_reports(signals, this_protocol):
    if this_protocol['sha256'] != PROTOCOL_SHA:
        raise ValueError('Исходный протокол изменен')
    lag_dates = collect.presignal_dates()
    rec = CROSS.load_json(collect.SOURCES)
    by_date = {row['date']: row for row in rec}
    if len(rec) != len(by_date) or set(by_date) != set(lag_dates.values()):
        raise ValueError('Несовпадение дат архива до сигнала')
    close_reports = {}
    with ZipFile(collect.ZIP_PATH) as archive:
        names = Counter(archive.namelist())
        for signal, lag in sorted(lag_dates.items()):
            row = by_date[lag]
            target = f"CrossStats{lag.replace('-', '')}.txt"
            if row['file'] != target or row['url'] != f'ftp://{collect.FTP_HOST}{collect.FTP_DIRECTORY}/{target}':
                raise ValueError(f'Неожиданное имя или URL {lag}')
            if not lag < signal < signals[signal]:
                raise ValueError(f'Нарушен порядок сессий {signal}')
            if row['sha256'] is None:
                if names[target]:
                    raise ValueError(f'Отсутствующий файл оказался в архиве {lag}')
                continue
            if names[target] != 1:
                raise ValueError(f'Ожидался один файл {lag}')
            report = CROSS.cross_report(archive.read(target), row)
            if any(len(market) != 1 or not market.isalpha() or not market.isupper() for market, _ in report.values()):
                raise ValueError(f'Неожиданный формат кода рынка {lag}')
            close_reports[lag] = report
        if len(names) != len(close_reports):
            raise ValueError('Лишний файл в архиве')
    return lag_dates, by_date, close_reports


def read_submissions(signals):
    branches = CROSS.load_json(ANNUAL)['books']
    result = defaultdict(list)
    names = tuple(branches)
    for name, branch in branches.items():
        if branch['status'] != 'complete' or len(branch['submitted']) != len(signals):
            raise ValueError(f'Неполная лента заявок {name}')
        seen = set()
        for signal, _, batch in branch['submitted']:
            if signal not in signals or signal in seen:
                raise ValueError(f'Неверная дата заявки {name}/{signal}')
            seen.add(signal)
            unique = set()
            for issue, quantity, limit in batch:
                if issue in unique or not issue.startswith('CUSIP.') or Decimal(limit) <= 0:
                    raise ValueError(f'Неверный ключ заявки {signal}/{issue}')
                unique.add(issue)
                result[signal].append((name, issue, CROSS.whole_quantity(quantity), limit))
    return names, result


def lag_identities(lag_days):
    names = ['signal_date', 'security_id', 'source_symbol', 'v1_security_id', 'nominal_mark_admitted']
    anchors = pd.read_parquet(replay.MARKS, columns=names)
    paths = pd.read_parquet(PATHS, columns=['date', 'signal_date', 'security_id', 'basis_failure'],
                           filters=[('date', 'in', pd.to_datetime(sorted(lag_days)).tolist())])
    if not paths.signal_date.lt(paths.date).all():
        raise ValueError('Датированный инструмент опирается на будущий сигнал')
    lag_paths = paths.sort_values('signal_date').drop_duplicates(['date', 'security_id'], keep='last')
    columns = ['signal_date', 'security_id']
    lag_paths = lag_paths.merge(anchors, on=columns, validate='many_to_one', how='left')
    lag_paths = lag_paths.loc[lag_paths.nominal_mark_admitted.eq(True) & ~lag_paths.basis_failure]
    for day, group in lag_paths.groupby('date'):
        yield str(day.date()), prepared.index_pairs(group[['security_id', 'source_symbol']].dropna().itertuples(
            index=False, name=None))


def timeframe_events(dates):
    relevant = pd.to_datetime(sorted(dates)).tolist()
    events = pd.read_parquet(EVENTS, columns=['date', 'security_id', 'basis_failure', 'split_ratio'],
                             filters=[('date', 'in', relevant)])
    blocked = events.loc[events.basis_failure | events.split_ratio.ne(1)]
    changed = {(str(row.date.date()), row.security_id) for row in blocked.itertuples(index=False)}
    for (day, key), right in gaps.SPIN_OFFS.items():
        if str(day) in dates:
            changed.update(((str(day), key), (str(day), right.child)))
    return changed


def inactive_issues(day, legal_events):
    closed = {x['old'] for x in legal_events if x['first_unsafe_old_session'] <= day}
    unfinished = {x['new'] for x in legal_events if day < x['first_safe_new_session']}
    return closed | unfinished


def volume_state(issue, ticker, day, lookup, identity_reason, inactive, changed):
    if issue in inactive:
        return 'inactive_cusip', None
    if issue in changed:
        return 'share_basis_changed', None
    if identity_reason != 'matched':
        return identity_reason, None
    if day not in lookup:
        return 'missing_crossstats_file', None
    row = lookup[day].get(ticker)
    status = CROSS.coverage_status(ticker, row)
    return status, row[1] if status in Q_STATUSES else None


def validate_publication(cutoff, receipt):
    if receipt['published_at_utc'] is None:
        return 'one_session_archival_availability_assumed'
    published = datetime.fromisoformat(receipt['published_at_utc'])
    if cutoff.to_pydatetime() <= published:
        raise ValueError(f"Отчет опубликован после сигнала {receipt['date']}")
    return 'confirmed_timestamp_before_signal'


def candidate_tables(snapshot):
    protocol = file_info(PROTOCOL)
    frozen = CROSS.load_json(prepared.TRANSFER)['signals']
    alternate = CROSS.load_json(prepared.ALTERNATE)['signals']
    signals = {signal: row['execution'] for signal, row in frozen.items()}
    next_day = CROSS.execution_days({'inputs': CROSS.load_json(prepared.RELEASE)['files']})
    if any(next_day.get(signal) != execution for signal, execution in signals.items()):
        raise ValueError('Окна не совпали с выпущенным календарем')
    lag_days, lag_receipts, lag_reports = load_lag_reports(signals, protocol)
    executions = {day: signal for signal, day in signals.items()}
    current, current_receipts = CROSS.cross_sources(snapshot, set(executions))
    old_diagnostics = CROSS.load_json(PUBLISHED)
    tape, warm = prepared.source.source_tape(
        prepared.transfer.FIRST, prepared.transfer.LAST, CROSS.load_json(prepared.transfer.RULE))
    before = dict(lag_identities(lag_days.values()))
    after = prepared.volume_identities(executions)
    aliases = prepared.read_csv(CURRENT_ALIAS)
    moves = prepared.read_csv(CURRENT_MOVES)
    legal_events = [event for path in LEGAL for event in CROSS.load_json(path)['events']]
    basis = timeframe_events(set(signals) | set(executions))
    book_names, orders = read_submissions(signals)
    if set(map(str, tape[2])) != set(signals):
        raise ValueError('Набор сигналов годовой ленты расходится')
    output = {}
    for day, frame in tape[2].items():
        signal = str(day)
        execution, lag = signals[signal], lag_days[signal]
        cutoff, = frame.signal_at_utc.unique()
        if next_day[lag] != signal or cutoff.date().isoformat() != signal:
            raise ValueError('Сигнал и строго предшествующая сессия расходятся')
        signal_index = prepared.index_pairs(frame[['security_id', 'source_symbol']].dropna().itertuples(
            index=False, name=None))
        lag_changes = prepared.known_changes(lag, signal, signal_index[1], aliases, moves)
        after_changes = prepared.known_changes(signal, execution, signal_index[1], aliases, moves)
        candidates = set(warm[day][0])
        basket = set(frozen[signal]['basket']['ids'])
        revised = set(alternate[signal]['ids']) if signal in alternate else basket
        if len(candidates) != frozen[signal]['eligible_ids'] or len(basket) != 16 or len(revised) != 16:
            raise ValueError(f'Расходится база или корзина {signal}')
        groups = {'warm_base': candidates, 'control_baskets': basket, 'rsg_alternate_baskets': revised}
        checked = candidates | set(issue for _, issue, _, _ in orders[signal])
        no_lag = inactive_issues(lag, legal_events) | inactive_issues(signal, legal_events)
        no_exec = inactive_issues(execution, legal_events)
        change_lag = {issue for session, issue in basis if session == signal}
        change_exec = {issue for session, issue in basis if session == execution}
        status_by_issue = {}
        for issue in sorted(checked):
            lag_reason, ticker_before = prepared.identity_status(
                issue, signal_index, before.get(lag, ({}, {})), lag_changes)
            exec_reason, ticker_after = prepared.identity_status(issue, signal_index, after[execution], after_changes)
            reason = LAG_IDENTITY_STATUS.get(lag_reason, lag_reason)
            at_cutoff, lag_volume = volume_state(issue, ticker_before, lag, lag_reports, reason, no_lag, change_lag)
            on_execution, exec_volume = volume_state(
                issue, ticker_after, execution, current, exec_reason, no_exec, change_exec)
            if ticker_before is not None and ticker_after is not None and ticker_before != ticker_after:
                raise ValueError(f'Датированные тикеры расходятся {signal}/{issue}')
            saved = old_diagnostics['closing_cross_shares'][execution].get(issue)
            if (issue in candidates and issue not in no_exec | change_exec and exec_volume != saved):
                raise ValueError(f'Объем исполнения расходится с принятым {signal}/{issue}')
            status_by_issue[issue] = {'ticker': ticker_before or ticker_after,
                                      'lag_status': at_cutoff, 'lag_shares': lag_volume,
                                      'execution_status': on_execution, 'execution_shares': exec_volume}
        if (basket | revised) - candidates:
            raise ValueError(f'Корзина вне прогретой базы {signal}')
        output[signal] = {'lag': lag, 'execution': execution, 'signal_at_utc': cutoff.isoformat(),
                          'publication': validate_publication(cutoff, lag_receipts[lag]),
                          'groups': groups, 'status': status_by_issue, 'orders': orders[signal]}
    summaries = {lag: dict(sorted(Counter(market for market, _ in report.values()).items()))
                 for lag, report in sorted(lag_reports.items())}
    return output, book_names, tape[-1], current_receipts, summaries


def aggregation(rows):
    lag = Counter(row['lag_status'] for row in rows)
    execution = Counter(row['execution_status'] for row in rows)
    return {'keys': len(rows), 'lag': dict(sorted(lag.items())), 'execution': dict(sorted(execution.items())),
            'both_q_known': sum(row['lag_shares'] is not None and row['execution_shares'] is not None for row in rows),
            'both_q_positive': sum(bool(row['lag_shares']) and bool(row['execution_shares']) for row in rows)}


def sizes(orders, field):
    result = {}
    for rate in RATES:
        caps = [row[field] * rate // 10000 for row in orders]
        qty = [abs(row['submitted_qty']) for row in orders]
        accepted = [min(actual, cap) for actual, cap in zip(qty, caps, strict=True)]
        result[str(rate)] = {'requested_shares': sum(qty), 'capped_shares': sum(accepted),
                             'clipped_shares': sum(qty) - sum(accepted),
                             'clipped_order_rows': sum(a < q for a, q in zip(accepted, qty, strict=True)),
                             'zero_order_rows': accepted.count(0)}
    return result


def ratios(orders, field):
    values = [10000 * abs(row['submitted_qty']) / row[field] for row in orders if row[field]]
    return {'n_positive_volume': len(values), 'median': median(values) if values else None,
            'p95': quantiles(values, n=100, method='inclusive')[94] if len(values) > 1 else next(iter(values), None),
            'max': max(values, default=None)}


def orders_report(rows):
    lag_known = [row for row in rows if row['lag_shares'] is not None]
    common = [row for row in lag_known if row['execution_shares'] is not None]
    return aggregation(rows) | {
        'requested_shares': sum(abs(row['submitted_qty']) for row in rows),
        'lag_only_cap': sizes(lag_known, 'lag_shares'),
        'paired_qty_to_lag_bps': ratios(common, 'lag_shares'),
        'paired_qty_to_execution_bps': ratios(common, 'execution_shares'),
        'paired_cap_using_lag': sizes(common, 'lag_shares'),
        'paired_cap_using_execution_diagnostic': sizes(common, 'execution_shares'),
    }


def calculate(snapshot):
    with snapshot.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != prepared.SNAPSHOT_SHA256:
            raise ValueError('Ожидался принятый архив с объемами исполнения')
    dates, book_names, tape_files, current, lag_summaries = candidate_tables(snapshot)
    groups = defaultdict(list)
    by_date, lag_volume, orders = {}, {}, []
    for signal, item in sorted(dates.items()):
        scope = {}
        for name, population in item['groups'].items():
            data = [item['status'][issue] for issue in sorted(population)]
            groups[name].extend(data)
            scope[name] = aggregation(data)
        by_date[signal] = {key: item[key] for key in ('lag', 'execution', 'signal_at_utc', 'publication')} | scope
        known = item['status']
        lag_volume[signal] = {issue: known[issue]['lag_shares'] for issue in sorted(item['groups']['warm_base'])
                              if known[issue]['lag_shares'] is not None}
        orders.extend({'book': name, 'signal_date': signal, 'lag': item['lag'], 'execution': item['execution'],
                       'security_id': issue, 'submitted_qty': qty, 'limit': limit, **item['status'][issue]}
                      for name, issue, qty, limit in item['orders'])
    paths = {PROTOCOL, collect.SOURCES, collect.ZIP_PATH, Path(collect.__file__), Path(__file__), ANNUAL, PUBLISHED,
             prepared.TRANSFER, prepared.ALTERNATE, prepared.RELEASE, CURRENT_ALIAS, CURRENT_MOVES, *LEGAL,
             CROSS.CALENDAR, CROSS.MANIFEST, PATHS, EVENTS, Path(prepared.__file__), Path(gaps.__file__),
             Path(CROSS.__file__), prepared.transfer.RULE, *tape_files}
    return {'inputs': [file_info(path) for path in sorted(paths)], 'execution_snapshot_sha256': prepared.SNAPSHOT_SHA256,
            'lag_file_listing_counts': lag_summaries, 'current_reports': current,
            'totals': {name: aggregation(rows) for name, rows in groups.items()},
            'by_signal': by_date, 'lag_closing_cross_shares': lag_volume, 'orders': {'all': orders_report(orders),
                                           **{name: orders_report([row for row in orders if row['book'] == name])
                                              for name in book_names}},
            'unique_order_keys': len({(row['execution'], row['security_id']) for row in orders}),
            'submitted_rows': orders}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True, help='Принятый архив CrossStats на датах исполнения')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.check:
        if result != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Квитанция превышения лимита расходится\n')
        print('Повторились 12 сессий, охват и ограничения заявок по двум объемам')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
