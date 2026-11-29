"""Verify and admit nominal valuation marks for four retained issues."""
from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.nvent_year.run import SESSIONS, cents, digest, read_raw, rows
from research.algorithm_growth.round6.parent_marks_2021 import run as previous
from research.algorithm_growth.round6.valuation_only.run import compare_marks

HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = previous.ROOT, previous.COVERAGE
MARKS, RESULT = HERE / 'valuation_marks.csv', HERE / 'result.json'
SPECS = {
    'FSLR': ('CUSIP.336433107', '2017-08-02', '2018-04-30'),
    'URBN': ('CUSIP.917047102', '2017-08-02', '2018-04-30'),
    'SIG': ('CUSIP.G81276100', '2018-08-02', '2019-05-01'),
    'PCG': ('CUSIP.69331C108', '2019-08-02', '2020-04-29'),
}
# Фондовые оценки на отчетную дату, которая может приходиться на выходной
ANCHORS = (
    ('FSLR', '2017-09-29', 321160, 7000),
    ('FSLR', '2018-03-29', 1457645, 20536),
    ('URBN', '2017-09-29', 767907, 32130),
    ('URBN', '2018-03-29', 836442, 22631),
    ('SIG', '2018-09-28', 107664, 1633),
    ('SIG', '2018-12-31', 455900, 14350),
    ('PCG', '2019-09-30', 1066330, 106633),
    ('PCG', '2020-03-31', 35960, 4000),
)
SOURCES_SHA256 = 'a49d182ba7349ec4b4b6cd5d2d27bb698bf7483f9c6b5e9fec93a9ec6bcc237c'
CONFLICT = ('2018-01-22', 'CUSIP.917047102')


def check_marks(raw_dir=None, gaps_path=None):
    days = [r['session_date'] for r in rows(SESSIONS)]
    assert days == sorted(set(days))
    expected = {(d, security) for security, start, end in SPECS.values() for d in days if start <= d <= end}
    assert len(expected) == 748
    assert all(sum(k[1] == v[0] for k in expected) == 187 for v in SPECS.values())
    if gaps_path is not None:
        relevant = {tuple(k) for k in json.loads(gaps_path.read_text())['missing_hold_marks'] if k[1] in {s[0] for s in SPECS.values()}}
        assert relevant == expected
    sources = json.loads((HERE / 'sources.json').read_text())
    assert set(sources) == set(SPECS)
    assert digest(HERE / 'sources.json') == SOURCES_SHA256
    raw = {}
    if raw_dir is not None:
        for symbol in SPECS:
            for kind in ('nasdaq', 'yahoo'):
                info = {'sha256': sources[symbol][kind]['sha256'],
                        'date_format': '%m/%d/%Y' if kind == 'nasdaq' else '%Y-%m-%d'}
                raw[kind, symbol] = read_raw(kind, raw_dir / f'{kind}_{symbol}.csv', {kind: info})
    confirmed, conflicts = rows(MARKS), rows(HERE / 'unresolved.csv')
    prices, keys, conflict_keys, counts = {}, set(), set(), Counter()
    for group, is_conflict in ((confirmed, False), (conflicts, True)):
        for row in group:
            symbol, day = row['ticker'], row['date']
            assert symbol in SPECS and row['security_id'] == SPECS[symbol][0]
            key = (day, row['security_id'])
            assert key in expected and key not in keys and key not in conflict_keys
            prices_by_source = []
            for kind in ('nasdaq', 'yahoo'):
                assert row[f'{kind}_sha256'] == sources[symbol][kind]['sha256']
                line, volume = int(row[f'{kind}_line']), int(row[f'{kind}_volume'])
                close = Decimal(row[f'{kind}_close_usd'])
                assert line > 1 and volume > 0 and close > 0 and cents(close) == close
                if raw_dir is not None:
                    assert raw[kind, symbol][date.fromisoformat(day)] == (line, close, volume)
                prices_by_source.append(close)
            if is_conflict:
                assert key == CONFLICT and prices_by_source == [Decimal('35.11'), Decimal('35.10')]
                conflict_keys.add(key)
            else:
                assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
                assert prices_by_source[0] == prices_by_source[1] == Decimal(row['nominal_close_usd'])
                prices[symbol, day] = prices_by_source[0]
                keys.add(key)
                counts[symbol] += 1
    assert conflict_keys == {CONFLICT} and keys | conflict_keys == expected
    assert dict(counts) == {'FSLR': 187, 'URBN': 186, 'SIG': 187, 'PCG': 187}
    for symbol, day, value, shares in ANCHORS:
        assert prices[symbol, day] == cents(Decimal(value) / Decimal(shares))
    return keys, dict(counts)


def audit(raw_dir=None, gaps_path=None):
    keys, counts = check_marks(raw_dir, gaps_path)
    protocol, inputs = previous.coverage_inputs(include_parent_marks=True)
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)})
    old, new = (set(map(tuple, snapshot['missing_hold_marks'])) for snapshot in (before, after))
    assert old - new == keys and not (new - old) and CONFLICT in new
    assert len(old) == 3356 and len(new) == 2609
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    return {'previous_result_sha256': digest(previous.RESULT),
            'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path) for path in
                              (MARKS, HERE / 'unresolved.csv', HERE / 'sources.json', SESSIONS)},
            'added_marks_by_symbol': counts, 'fund_anchors': len(ANCHORS), 'added_execution_keys': 0,
            'unresolved': {'date': CONFLICT[0], 'security_id': CONFLICT[1], 'nasdaq': '35.11', 'yahoo': '35.10'},
            **changes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path, help='folder with all eight pinned Nasdaq and Yahoo archives')
    parser.add_argument('--gaps', type=Path, help='JSON with exact missing_hold_marks to compare')
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir, args.gaps), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
