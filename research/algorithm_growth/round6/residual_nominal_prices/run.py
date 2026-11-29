"""Verify the retained-share marks that agree across the two frozen price archives."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.nvent_year.run import SESSIONS, cents, digest, read_raw, rows
from research.algorithm_growth.round6.residual_early_prices import run as previous
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = previous.ROOT, previous.COVERAGE
MARKS, CONFLICTS, SCOPE, SOURCES, ANCHORS, CTA, RESULT = (HERE / name for name in (
    'valuation_marks.csv', 'unresolved.csv', 'scope.csv', 'sources.json', 'anchors.csv', 'cta_extract.json', 'result.json'))
DATE_FORMAT = {'nasdaq': '%m/%d/%Y', 'yahoo': '%Y-%m-%d'}


def expected_marks():
    sessions = [row['session_date'] for row in rows(SESSIONS)]
    assert sessions == sorted(set(sessions))
    scope = rows(SCOPE)
    assert len({row['ticker'] for row in scope}) == len({row['security_id'] for row in scope}) == len(scope)
    assert all(row['identity_source_url'].startswith('https://') for row in scope)
    periods = {}
    for row in scope:
        days = [day for day in sessions if row['first_session'] <= day <= row['last_session']]
        assert len(days) == int(row['session_count']) and days[0] == row['first_session'] and days[-1] == row['last_session']
        periods[row['ticker']] = {day: row['security_id'] for day in days}
    return periods


def check_cta(prices, directory=None):
    entries = json.loads(CTA.read_text())
    for day, source in entries.items():
        when = date.fromisoformat(day)
        selected = {item['line']: item['raw'] for item in source['rows']}
        assert len(selected) == len(source['rows']) and selected
        for line in selected.values():
            fields = next(csv.reader([line]))
            assert fields[0] == 'ConsolidatedEODSummary' and fields[4:6] == ['Equity', 'NYSE']
            assert Decimal(fields[7]) == prices[fields[3], str(when)]
        if directory is not None:
            filename = directory / f'CTA.Summary.EODSUM.{when:%Y%m%d}.csv'
            assert digest(filename) == source['sha256']
            last = {}
            with filename.open() as stream:
                for line_number, line in enumerate(stream, 1):
                    line = line.rstrip('\r\n')
                    if line_number in selected:
                        assert line == selected[line_number]
                    if line.startswith('ConsolidatedEODSummary,'):
                        fields = line.split(',')
                        if fields[4:6] == ['Equity', 'NYSE']:
                            last[fields[3]] = line_number
            assert line == source['footer'] == f'total {line_number - 3}'
            assert all(last[entry.split(',')[3]] == number for number, entry in selected.items())


def check_marks(raw_dir=None, cta_dir=None):
    periods = expected_marks()
    sources = json.loads(SOURCES.read_text())
    assert set(sources) == set(periods)
    expected = {(day, issue) for period in periods.values() for day, issue in period.items()}
    compared, accepted, prices, counts = set(), set(), {}, Counter()
    raw = {}
    if raw_dir is not None:
        for ticker, period in periods.items():
            days = {date.fromisoformat(day) for day in period}
            for kind, fmt in DATE_FORMAT.items():
                spec = {kind: {'sha256': sources[ticker][kind]['sha256'], 'date_format': fmt}}
                raw[kind, ticker] = read_raw(kind, raw_dir / f'{kind}_{ticker}.csv', spec, days=days)
    for table in (MARKS, CONFLICTS):
        for row in rows(table):
            ticker, day, issue = (row[key] for key in ('ticker', 'date', 'security_id'))
            key = day, issue
            assert periods[ticker][day] == issue and key not in compared
            compared.add(key)
            values = []
            for kind in DATE_FORMAT:
                assert row[f'{kind}_sha256'] == sources[ticker][kind]['sha256']
                line, value, volume = int(row[f'{kind}_line']), Decimal(row[f'{kind}_close_usd']), int(row[f'{kind}_volume'])
                assert line > 1 and value > 0 and volume > 0 and cents(value) == value
                if raw:
                    assert raw[kind, ticker][date.fromisoformat(day)] == (line, value, volume)
                values.append(value)
            if table == CONFLICTS:
                assert values[0] != values[1]
                continue
            assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
            assert values[0] == values[1] == Decimal(row['nominal_close_usd'])
            prices[ticker, day] = values[0]
            accepted.add(key)
            counts[ticker] += 1
    assert compared == expected
    anchors = rows(ANCHORS)
    anchor_days = set()
    for row in anchors:
        key = row['ticker'], row['date']
        assert key not in anchor_days and row['source_url'].startswith('https://')
        anchor_days.add(key)
        assert prices[key] == cents(Decimal(row['value_usd']) / Decimal(row['quantity']))
    cta = json.loads(CTA.read_text())
    for day, source in cta.items():
        anchor_days.update((next(csv.reader([entry['raw']]))[3], day) for entry in source['rows'])
    assert all(sum(key[0] == ticker for key in anchor_days) >= 2 for ticker in periods)
    check_cta(prices, cta_dir)
    return accepted, compared - accepted, dict(counts), len(anchor_days)


def audit(raw_dir=None, cta_dir=None):
    keys, conflicts, counts, anchors = check_marks(raw_dir, cta_dir)
    protocol, inputs = previous.previous.coverage_inputs(include_parent_marks=True)
    inputs['valuation_paths'] = (*inputs['valuation_paths'], previous.MARKS)
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)})
    old, new = (set(map(tuple, snapshot['missing_hold_marks'])) for snapshot in (before, after))
    assert old - new == keys and not (new - old) and conflicts <= new
    assert len(old) == 2609 and len(new) == 2609 - len(keys)
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    return {'previous_result_sha256': digest(previous.RESULT),
            'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path) for path in
                              (MARKS, CONFLICTS, SCOPE, SOURCES, ANCHORS, CTA, SESSIONS)},
            'added_marks_by_symbol': counts, 'dated_price_anchors': anchors, 'added_execution_keys': 0,
            'conflicting_marks': sorted(conflicts), **changes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    parser.add_argument('--cta-dir', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir, args.cta_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
