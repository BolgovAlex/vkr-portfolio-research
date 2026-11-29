"""Audit the APA legal handoff and the restricted successor valuation layer."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.dhr_nominal_2018 import run as prior
from research.algorithm_growth.round6.disputed_close_receipts import run as disputed
from research.algorithm_growth.round6.nvent_year.run import SESSIONS, digest, read_raw, rows

HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = prior.ROOT, prior.COVERAGE
ARCHIVE, MARKS, MOVES, SOURCES, RESULT = (HERE / name for name in (
    'archive_quotes.csv', 'valuation_marks.csv', 'moves.csv', 'sources.json', 'result.json'))
OLD, NEW = 'CUSIP.037411105', 'CUSIP.03743Q108'


def check_sources(raw_dir=None):
    sources = json.loads(SOURCES.read_text())
    days = {date.fromisoformat(row['session_date']) for row in rows(SESSIONS)
            if '2021-03-02' <= row['session_date'] <= '2021-12-31'}
    archives = {}
    if raw_dir is not None:
        for kind, spec in sources.items():
            assert spec['url'].startswith('https://')
            archives[kind] = read_raw(kind, raw_dir / spec['filename'], sources, days=days)
            assert set(archives[kind]) == days
    data = {}
    for row in rows(ARCHIVE):
        day = date.fromisoformat(row['date'])
        assert day in days and day not in data
        y, n = Decimal(row['close_usd']), Decimal(row['nasdaq_close_usd'])
        assert y > 0 and n > 0
        if raw_dir is not None:
            assert archives['yahoo'][day] == (int(row['yahoo_line']), y, int(row['yahoo_volume']))
            assert archives['nasdaq'][day] == (int(row['nasdaq_line']), n, int(row['nasdaq_volume']))
        data[day] = (y, n)
    assert set(data) == days and len(days) == 213
    conflicts = {str(day): [str(y), str(n)] for day, (y, n) in data.items() if y != n}
    assert conflicts == {'2021-03-23': ['18.27', '18.28']}
    assert data[date(2021, 3, 2)] == (Decimal('19.50'),) * 2
    assert data[date(2021, 9, 30)] == (Decimal('21.43'),) * 2
    assert data[date(2021, 12, 31)] == (Decimal('26.89'),) * 2
    expected = {day: y for day, (y, n) in data.items() if y == n}
    actual = {}
    for row in rows(MARKS):
        day = date.fromisoformat(row['date'])
        assert day not in actual and row['security_id'] == NEW and row['ticker'] == 'APA'
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        actual[day] = Decimal(row['nominal_close_usd'])
    assert actual == expected
    return {'archive_dates': len(data), 'valuation_dates': len(actual), 'conflicts_yahoo_nasdaq': conflicts}


def audit(raw_dir=None):
    source_check = check_sources(raw_dir)
    protocol, inputs = disputed.coverage_inputs(include_receipts=True)
    inputs.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    ex_dates = {date(2021, 4, 21), date(2021, 7, 21), date(2021, 10, 21)}
    before = COVERAGE.run(ROOT, protocol, **{**inputs, 'observe_hold': (ex_dates, OLD)})
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS),
                                            'identity_path': (*inputs['identity_path'], MOVES),
                                            'observe_hold': (ex_dates, NEW)})
    additions = {path.relative_to(ROOT).as_posix() for path in (MARKS, MOVES)}
    assert {key: value for key, value in after['source_sha256'].items() if key not in additions} == before['source_sha256']
    assert {key: value for key, value in after['identity_transfers'].items() if key != 'APA'} == before['identity_transfers']
    assert all(a['layers']['s04'] == b['layers']['s04'] for a, b in zip(before['windows'], after['windows'], strict=True))
    changes = {}
    for layer in before['all_gap_keys']:
        if layer == 's04':
            assert before['all_gap_keys'][layer] == after['all_gap_keys'][layer]
            continue
        for kind in sorted(before['all_gap_keys'][layer].keys() | after['all_gap_keys'][layer].keys()):
            old = set(map(tuple, before['all_gap_keys'][layer].get(kind, ())))
            new = set(map(tuple, after['all_gap_keys'][layer].get(kind, ())))
            if old != new:
                changes[kind] = {'removed': sorted(old - new), 'added': sorted(new - old)}
    assert all(issue in (OLD, NEW) for change in changes.values()
               for values in change.values() for _, issue in values)
    windows = []
    for old, new in zip(before['windows'], after['windows'], strict=True):
        a, b = old['layers']['continuity_and_cash'], new['layers']['continuity_and_cash']
        delta = {key: {'before': a[key], 'after': b[key]} for key in a if a[key] != b[key]}
        if delta:
            windows.append({'origin': old['origin'], 'terminal': old['terminal'], 'changes': delta})
    observations = {str(day): [window['origin'] for window in after['windows']
                              if window['layers']['continuity_and_cash']['possible_hold_before_open'].get(str(day))]
                    for day in sorted(ex_dates)}
    return {'previous_result_sha256': digest(disputed.RESULT), 'sources_checked': source_check,
            'artifact_sha256': {p.relative_to(ROOT).as_posix(): digest(p) for p in (ARCHIVE, MARKS, MOVES, SOURCES)},
            'identity_transfer': after['identity_transfers']['APA'],
            'before_summary': before['counts_by_layers']['continuity_and_cash'],
            'after_summary': after['counts_by_layers']['continuity_and_cash'],
            'gap_key_changes': changes, 'window_changes': windows,
            'possible_hold_before_ex_date_origins': observations}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
