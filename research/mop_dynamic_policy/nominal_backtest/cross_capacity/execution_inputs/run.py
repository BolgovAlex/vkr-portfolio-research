"""Release dated Nasdaq Closing Cross volumes before applying any model orders."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path

from research.mop_dynamic_policy.nominal_backtest.cross_capacity import run as source


HERE = Path(__file__).resolve().parent
RELEASE = source.ROOT / 'data/release_v1/manifest.json'


def sessions():
    release = source.load_json(RELEASE)
    next_day = source.execution_days({'inputs': release['files']})
    dates = {next_day[signal] for signal in source.load_json(source.RANKS)['signals']}
    if sorted(day[:7] for day in dates) != [f'2020-{month:02d}' for month in range(1, 13)]:
        raise ValueError('Expected the 12 2020 execution sessions from the frozen signal calendar')
    return dates


def dated_keys(dates):
    keys = defaultdict(set)
    with gzip.open(source.MAPPING, 'rt', newline='', encoding='utf-8') as stream:
        for row in csv.DictReader(stream):
            if row['day'] in dates:
                keys[row['day']].add(row['security_id'])
    if set(keys) != dates:
        raise ValueError('S04 coverage is missing an execution date')
    return keys


def calculate(snapshot):
    dates = sessions()
    keys = dated_keys(dates)
    tickers = source.dated_tickers(dates)
    if len({(day, ticker) for (day, _), ticker in tickers.items()}) != len(tickers):
        raise ValueError('Multiple dated CUSIPs match the same execution day and ticker')
    reports, files = source.cross_sources(snapshot, dates)
    volumes = {}
    counts = {}
    totals = Counter()
    for day in sorted(dates):
        closing = {}
        coverage = dict.fromkeys(source.COVERAGE, 0)
        for issue in keys[day]:
            ticker = tickers.get((day, issue))
            row = reports[day].get(ticker)
            coverage[source.coverage_status(ticker, row)] += 1
            if row is not None and row[0] == 'Q':
                closing[issue] = row[1]
        counts[day] = {'s04_keys': len(keys[day]), **coverage}
        totals.update(counts[day])
        volumes[day] = closing
    return {
        'closing_cross_shares': volumes,
        'coverage': counts,
        'totals': dict(totals),
        'crossstats_files': sorted(files, key=lambda row: row['date']),
        'inputs': [source.receipt(path) for path in (RELEASE, source.CALENDAR, source.RANKS, source.MAPPING, source.MANIFEST)],
        'code': [source.receipt(path) for path in (Path(__file__).resolve(), Path(source.__file__).resolve())],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True, help='Local ZIP with the saved Nasdaq CrossStats files')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    payload = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if payload != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Таблица объемов Nasdaq Closing Cross расходится с result.json\n')
        print('Сверены 12 файлов Nasdaq CrossStats и объемы по датированным ключам S04')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
