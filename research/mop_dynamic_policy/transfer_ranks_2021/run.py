"""Check the historical joint-rank support of the frozen 2021 baskets."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from tempfile import TemporaryDirectory

import duckdb

from research.mop_dynamic_policy.monthly_rank_tape import verify as rank_tape


HERE = Path(__file__).resolve().parent
TRANSFER = HERE.parent / 'transfer_inputs_2021/result.json'
BASKET_SHA256 = 'c35dde363390a64d41109f7ac46c36747611cd264b9986167713810322f5b523'
OTIS_WHEN_ISSUED = (date(2020, 4, 1), 'OTIS')
INTERVALS = 60


def load_schedule(calendar):
    source = json.loads(TRANSFER.read_text(encoding='utf-8'))['signals']
    schedule = {signal: sorted(row['basket']['ids']) for signal, row in source.items()}
    encoded = json.dumps(schedule, sort_keys=True, separators=(',', ':')).encode()
    if (len(schedule) != 12 or any(len(ids) != 16 or len(set(ids)) != 16 for ids in schedule.values())
            or sha256(encoded).hexdigest() != BASKET_SHA256):
        raise ValueError('Состав 12 контрольных корзин расходится с протоколом')
    execution = {str(signal): str(day) for signal, day in calendar}
    if any(execution[signal] != row['execution'] for signal, row in source.items()):
        raise ValueError('Даты исполнения контрольных корзин расходятся с календарем S02')
    return {date.fromisoformat(signal): ids for signal, ids in sorted(schedule.items())}


def scenarios(signal, ids, tickers, prices, calendar):
    result = rank_tape.scenario_rows(signal, tickers, prices, calendar)
    intervals = result['complete_intervals'] + result['incomplete_intervals']
    if len(set(intervals)) != INTERVALS or any(not month < start < end < signal for month, start, end in intervals):
        raise ValueError(f'{signal}: нужна поддержка ровно 60 интервалов до сигнала')
    boundaries = {day for _, start, end in intervals for day in (start, end)}
    missing = {ticker: sorted(day for day in boundaries if (day, ticker) not in prices) for ticker in tickers}
    return {'ids': ids, 'tickers': tickers, 'full_60': result['matched'] == INTERVALS,
            'missing_price_sessions_by_ticker': {ticker: days for ticker, days in missing.items() if days}, **result}


def identity_audit(connection, signals, calendar):
    origin = {session: signal for signal, session in calendar}
    months = sorted({origin[day] for row in signals.values()
                     for _, first, second in row['complete_intervals'] for day in (first, second)})
    tickers = sorted({ticker for row in signals.values() for ticker in row['tickers']})
    historical = defaultdict(set)
    for month, ticker, issue, report, accession, name in connection.execute('''
        SELECT CAST(signal_date AS DATE), provider_ticker, security_id,
               CAST(membership_report_date AS DATE), membership_accession, issuer_name
        FROM roster
        WHERE CAST(signal_date AS DATE) IN (SELECT unnest(?::DATE[]))
          AND provider_ticker IN (SELECT unnest(?::VARCHAR[]))
    ''', [months, tickers]).fetchall():
        historical[month, ticker].add((issue, report, accession, name))
    per_signal = {}
    totals = Counter()
    exceptions = {}
    for signal, row in signals.items():
        counts = Counter()
        for _, first, second in row['complete_intervals']:
            for session in (first, second):
                month = origin[session]
                for issue, ticker in zip(row['ids'], row['tickers'], strict=True):
                    evidence = historical[month, ticker]
                    ids = {record[0] for record in evidence}
                    if ids == {issue}:
                        counts['exact'] += 1
                        continue
                    status = 'ticker_missing' if not ids else 'ambiguous' if len(ids) > 1 else 'different_cusip'
                    counts[status] += 1
                    key = month, ticker, issue
                    if key not in exceptions:
                        exceptions[key] = {
                            'session': session, 's02_signal_date': month, 'ticker': ticker, 'requested_id': issue,
                            'status': status, 'count': 0,
                            'source_rows': [{'security_id': historic_id, 'membership_report_date': report,
                                             'membership_accession': accession, 'issuer_name': name}
                                            for historic_id, report, accession, name in sorted(evidence, key=str)],
                        }
                    exceptions[key]['count'] += 1
        keys = ('exact', 'ticker_missing', 'different_cusip', 'ambiguous')
        per_signal[str(signal)] = {key: counts[key] for key in keys}
        totals.update(per_signal[str(signal)])
    return {'by_signal': per_signal, 'totals': dict(totals),
            'exception_keys': [exceptions[key] for key in sorted(exceptions)]}


def calculate(snapshot):
    calendar = rank_tape.execution_calendar()
    schedule = load_schedule(calendar)
    with TemporaryDirectory(prefix='vkr-transfer-ranks-') as work, duckdb.connect() as connection:
        tmp = Path(work)
        receipts = rank_tape.verify_members(snapshot, tmp)
        mapped, prices = rank_tape.prepare_prices(connection, tmp, schedule, calendar)
        baseline = {str(signal): scenarios(signal, ids, mapped[signal], prices, calendar)
                    for signal, ids in schedule.items()}
        identity = identity_audit(connection, baseline, calendar)
    adjusted = dict(prices)
    removed = adjusted.pop(OTIS_WHEN_ISSUED)
    strict = {str(signal): scenarios(signal, ids, mapped[signal], adjusted, calendar)
              for signal, ids in schedule.items() if OTIS_WHEN_ISSUED[1] in mapped[signal]}
    overrides = {signal: row for signal, row in strict.items() if row != baseline[signal]}
    return {
        'snapshot_sha256': rank_tape.digest(snapshot), 'basket_sha256': BASKET_SHA256,
        'input_sha256': receipts | {'transfer_inputs_2021/result.json': rank_tape.digest(TRANSFER),
                                    's02_protocol': rank_tape.digest(rank_tape.S02 / 'protocol.json'),
                                    's02_manifest': rank_tape.digest(rank_tape.S02 / 'build_manifest.json'),
                                    'rank_tape_code': rank_tape.digest(Path(rank_tape.__file__)),
                                    'protocol': rank_tape.digest(HERE / 'PROTOCOL.md'),
                                    'code': rank_tape.digest(Path(__file__))},
        'runtime': {'python': python_version(), **{name: version(name) for name in ('duckdb', 'numpy', 'scipy')}},
        'signals': baseline,
        'strict_regular_way': {
            'excluded_bar': {'session': OTIS_WHEN_ISSUED[0], 'ticker': OTIS_WHEN_ISSUED[1], 'adj_close': removed,
                             'first_regular_way_session': '2020-04-03'},
            'matched_by_signal': {signal: overrides.get(signal, row)['matched'] for signal, row in baseline.items()},
            'signals_overrides': overrides,
        },
        'historical_identity': identity,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Совместные ранги 2021 года расходятся с result.json\n')
        print('Двенадцать матриц, строгие границы и датированные ключи S02 совпали')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
