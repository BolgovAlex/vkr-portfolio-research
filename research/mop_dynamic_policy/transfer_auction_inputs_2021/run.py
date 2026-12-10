"""Build dated Nasdaq closing-auction volumes for the warm 2021 universe."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import file_digest
import json
from pathlib import Path

from research.mop_dynamic_policy.nominal_backtest.cross_capacity import run as cross
from research.mop_dynamic_policy.transfer_inputs_2021 import run as transfer, source
from tools.s09 import m03_long_common as common


HERE = Path(__file__).resolve().parent
RELEASE = cross.ROOT / 'data/release_v1/manifest.json'
TRANSFER = transfer.HERE / 'result.json'
ALTERNATE = HERE.parent / 'transfer_rank_eligibility_2021/result.json'
ALIASES = cross.ROOT / 'data/release_v1/identity/symbol_alias_intervals.csv'
CUSIP_MOVES = cross.ROOT / 'research/algorithm_growth/round6/identity_bridge/moves.csv'
SNAPSHOT_SHA256 = '5031accdeb2ec579b4be4127fbba34ce69d4e92a30284b26722c1b6c1190bac9'
IDENTITY_FAILURES = ('missing_signal_ticker', 'missing_execution_ticker', 'ambiguous_signal_ticker',
                     'ambiguous_execution_ticker', 'ambiguous_signal_cusip', 'ambiguous_execution_cusip',
                     'ticker_changed', 'cusip_changed')
MARKET_STATUSES = tuple(status for status in cross.COVERAGE if status != 'no_dated_ticker')
CONTROLS = (('2021-01-04', 'CUSIP.22160K105'), ('2021-09-01', 'CUSIP.760759100'),
            ('2021-12-01', 'CUSIP.037833100'))


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def index_pairs(pairs):
    by_issue, by_ticker = defaultdict(set), defaultdict(set)
    for issue, ticker in pairs:
        if ticker:
            by_issue[issue].add(ticker)
            by_ticker[ticker].add(issue)
    return by_issue, by_ticker


def volume_identities(sessions):
    pairs = defaultdict(list)
    with gzip.open(cross.MAPPING, 'rt', newline='', encoding='utf-8') as stream:
        for row in csv.DictReader(stream):
            day, signal = row['day'], row['signal_date']
            if sessions.get(day) == signal:
                pairs[day].append((row['security_id'], row['source_symbol']))
    return {day: index_pairs(pairs[day]) for day in sessions}


def known_changes(signal, day, tickers, aliases, moves):
    def symbols_at(ticker, date):
        return {row['observed_symbol'] for row in aliases if row['source_symbol'] == ticker
                and row['valid_from'] <= date and (not row['valid_to_exclusive'] or date < row['valid_to_exclusive'])}

    symbols = {ticker: (symbols_at(ticker, signal), symbols_at(ticker, day)) for ticker in tickers}
    swapped_tickers = {ticker for ticker, (before, after) in symbols.items() if before != after}
    ambiguous = {ticker for ticker, (before, after) in symbols.items() if len(before) > 1 or len(after) > 1}
    swapped_cusips = {row[field] for row in moves if signal < row['first_session'] <= day for field in ('old_id', 'new_id')}
    return swapped_tickers, ambiguous, swapped_cusips


def identity_status(issue, signal_index, execution_index, changes):
    signal_issues, signal_tickers = signal_index
    execution_issues, execution_tickers = execution_index
    start = signal_issues.get(issue, set())
    end = execution_issues.get(issue, set())
    changed_tickers, ambiguous_aliases, changed_cusips = changes
    if not start:
        return 'missing_signal_ticker', None
    if len(start) != 1:
        return 'ambiguous_signal_ticker', None
    ticker, = start
    if signal_tickers[ticker] != {issue}:
        return 'ambiguous_signal_cusip', None
    if issue in changed_cusips:
        return 'cusip_changed', None
    if ticker in ambiguous_aliases:
        return 'ambiguous_execution_ticker', None
    if ticker in changed_tickers:
        return 'ticker_changed', None
    if not end:
        competing = execution_tickers.get(ticker, set())
        return ('cusip_changed' if len(competing) == 1 else 'ambiguous_execution_cusip' if competing
                else 'missing_execution_ticker'), None
    if len(end) != 1:
        return 'ambiguous_execution_ticker', None
    if end != start:
        return 'ticker_changed', None
    if execution_tickers[ticker] != {issue}:
        return 'ambiguous_execution_cusip', None
    return 'matched', ticker


def coverage(statuses, issues):
    counts = Counter(statuses[issue] for issue in issues)
    known = counts['q_positive'] + counts['q_zero']
    return {'keys': len(issues), 'known_q_volume': known, 'unknown_q_volume': len(issues) - known,
            **{key: counts[key] for key in (*IDENTITY_FAILURES, *MARKET_STATUSES)}}


def calculate(snapshot):
    with snapshot.open('rb') as stream:
        snapshot_hash = file_digest(stream, 'sha256').hexdigest()
    if snapshot_hash != SNAPSHOT_SHA256:
        raise ValueError('Архив CrossStats расходится с зафиксированным SHA-256')
    frozen = cross.load_json(TRANSFER)['signals']
    alternate = cross.load_json(ALTERNATE)['signals']
    if set(alternate) != {'2021-08-31'} or 'CUSIP.760759100' not in alternate['2021-08-31']['ids']:
        raise ValueError('Отсутствует зафиксированный вариант корзины с RSG')
    next_day = cross.execution_days({'inputs': cross.load_json(RELEASE)['files']})
    sessions = {row['execution']: signal for signal, row in frozen.items()}
    if (len(frozen) != len(sessions) or sorted(day[:7] for day in sessions) !=
            [f'2021-{month:02d}' for month in range(1, 13)]
            or any(next_day[signal] != day for day, signal in sessions.items())):
        raise ValueError('Назначенные сессии 2021 расходятся с календарем')
    tape, warm = source.source_tape(transfer.FIRST, transfer.LAST, cross.load_json(transfer.RULE))
    crosses, sources = cross.cross_sources(snapshot, set(sessions))
    dated = volume_identities(sessions)
    aliases, moves = read_csv(ALIASES), read_csv(CUSIP_MOVES)
    volumes, counts, identity_exceptions, controls = {}, {}, {}, []
    totals = {name: Counter() for name in ('warm_base', 'control_baskets', 'rsg_alternate_baskets')}
    for signal_date, frame in tape[2].items():
        signal = str(signal_date)
        row = frozen[signal]
        scheduled, = frame.next_scheduled_session.unique()
        day = row['execution']
        candidates = set(warm[signal_date][0])
        if str(scheduled.date()) != day or len(candidates) != row['eligible_ids']:
            raise ValueError(f'{signal}: сессия или теплая база расходится с исходной квитанцией')
        basket = set(row['basket']['ids'])
        alternate_basket = set(alternate[signal]['ids']) if signal in alternate else basket
        if len(basket) != 16 or len(alternate_basket) != 16 or (basket | alternate_basket) - candidates:
            raise ValueError(f'{signal}: корзина вне заранее допустимой базы')
        signal_index = index_pairs(frame[['security_id', 'source_symbol']].dropna().itertuples(index=False, name=None))
        changes = known_changes(signal, day, signal_index[1], aliases, moves)
        closing, statuses, exceptions = {}, {}, {}
        control_issues = {issue for session, issue in CONTROLS if session == day}
        for issue in sorted(candidates):
            status, ticker = identity_status(issue, signal_index, dated[day], changes)
            report = None
            if ticker is None:
                exceptions[issue] = {'status': status, 'signal_tickers': sorted(signal_index[0].get(issue, ())),
                                     'execution_tickers': sorted(dated[day][0].get(issue, ()))}
            else:
                report = crosses[day].get(ticker)
                status = cross.coverage_status(ticker, report)
                if report is not None and report[0] == 'Q':
                    closing[issue] = report[1]
            statuses[issue] = status
            if issue in control_issues:
                controls.append({'day': day, 'signal': signal, 'security_id': issue, 'ticker': ticker,
                                 'status': status, 'crossstats_row': report, 'closing_cross_shares': closing.get(issue)})
        groups = {'warm_base': candidates, 'control_baskets': basket, 'rsg_alternate_baskets': alternate_basket}
        counts[day] = {'signal_date': signal, **{name: coverage(statuses, scope) for name, scope in groups.items()}}
        for name in groups:
            totals[name].update(counts[day][name])
        volumes[day], identity_exceptions[day] = closing, exceptions
    if set(volumes) != set(sessions) or len(controls) != len(CONTROLS):
        raise ValueError('Получилась неполная сетка сессий или контрольных выпусков')
    tape_inputs = tape[-1]
    if not isinstance(tape_inputs, (list, tuple)):
        raise ValueError('Отсутствует список источников ленты S04')
    paths = {TRANSFER, ALTERNATE, RELEASE, ALIASES, CUSIP_MOVES, cross.CALENDAR, cross.MAPPING, cross.MANIFEST,
             transfer.RULE, common.gate.released.MANIFEST, HERE / 'PROTOCOL.md', Path(__file__).resolve(),
             Path(cross.__file__).resolve(), Path(source.__file__).resolve(), Path(common.__file__).resolve(), *tape_inputs}
    files = []
    for source_file in sorted(sources, key=lambda row: row['date']):
        rows = crosses[source_file['date']].values()
        files.append(source_file | {'symbol_rows': len(rows), 'listing_q_rows': sum(listing == 'Q' for listing, _ in rows),
                                    'positive_q_closing_rows': sum(listing == 'Q' and volume > 0 for listing, volume in rows)})
    return {'closing_cross_shares': volumes, 'coverage': counts,
            'totals': {name: dict(counter) for name, counter in totals.items()}, 'identity_exceptions': identity_exceptions,
            'controls': controls, 'snapshot_sha256': snapshot_hash, 'crossstats_files': files,
            'inputs': [cross.receipt(path) for path in sorted(paths)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True, help='Frozen Nasdaq CrossStats ZIP')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Объемы Nasdaq Closing Cross и покрытие 2021 расходятся с result.json\n')
        print('Сверены 12 файлов CrossStats, датированные соответствия и охват трех составов')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
