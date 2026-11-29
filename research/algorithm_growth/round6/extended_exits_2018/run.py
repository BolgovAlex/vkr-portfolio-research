"""Verify the six 2018 off-roster retained-stock valuation series."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.aon_continuity import run as aon
from research.algorithm_growth.round6.extended_exits_2020 import run as continuity
from research.algorithm_growth.round6.range_coty_prices import run as archives
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
ROOT = continuity.ROOT
MARKS = HERE / 'valuation_marks.csv'
ANCHORS = HERE / 'anchors.csv'
IDENTITIES = HERE / 'identity_controls.csv'
BEFORE = aon.HERE / 'result.json'
SIGNAL = '2017-10-31'
FIRST = '2018-02-02'
LAST = '2018-10-31'
QUARTERS = {'2018-03-29': '2018-03-31', '2018-06-29': '2018-06-30', '2018-09-28': '2018-09-30'}


def count_anchors(scope, path=ANCHORS, dates=QUARTERS, direct_prices=None):
    if direct_prices is None:
        direct_prices = {('PPG', day): 'issuer_close' for day in dates}
    ticks = {row['ticker'] for row in scope}
    by_date = defaultdict(set)
    counts = Counter()
    for row in archives.archival.rows(path):
        ticker, day = row['ticker'], row['date']
        assert ticker in ticks and ticker not in by_date[day]
        by_date[day].add(ticker)
        assert re.fullmatch('[0-9a-f]{64}', row['source_sha256'])
        expected = direct_prices.get((ticker, day), 'fund_position')
        assert row['source_type'] == expected
        if expected == 'issuer_close':
            assert row['reported_date'] == day and not row['shares'] and not row['value_usd']
            assert int(row['page']) > 0 and row['source_url'].endswith('/closing-prices-07-16-2020.pdf')
        elif expected == 'sec_closing_price':
            assert row['reported_date'] == day and not row['shares'] and not row['value_usd']
            assert row['source_url'].startswith('https://www.sec.gov/Archives/edgar/data/')
        else:
            assert expected == 'fund_position' and row['reported_date'] == dates[day]
            assert row['source_url'].startswith('https://www.sec.gov/Archives/edgar/data/')
            close = Decimal(row['value_usd']) / Decimal(row['shares'])
            assert archives.archival.cents(close) == Decimal(row['nominal_close_usd'])
        counts[row['source_type']] += 1
    assert set(by_date) == set(dates) and all(t == ticks for t in by_date.values())
    return dict(sorted(counts.items()))


def compare_followup(prices, before_result, earlier_marks, added_marks):
    protocol, previous_valuations, native_moves, settings = aon.coverage_inputs()
    baseline = (*previous_valuations, aon.MARKS, *earlier_marks)
    moves = (native_moves, aon.MOVE_TERMS)
    coverage = archives.coverage
    before = coverage.run(ROOT, protocol, valuation_paths=baseline, identity_path=moves, **settings)
    after = coverage.run(ROOT, protocol, valuation_paths=(*baseline, added_marks), identity_path=moves, **settings)
    prior_gaps, after_gaps = (set(snapshot['missing_hold_marks']) for snapshot in (before, after))
    reference = json.loads(before_result.read_text())
    assert len(prior_gaps) == reference['unique_missing_marks']['possible_hold_missing_mark']['after']
    assert prior_gaps - after_gaps == prices.keys() and not (after_gaps - prior_gaps)
    assert before['identity_transfers'] == after['identity_transfers']
    return compare_marks(before, after, added_marks.relative_to(ROOT).as_posix())


def audit(raw_root=None):
    scope, prices = archives.check_marks(raw_root, directory=HERE)
    lineage = continuity.validate_lineage(scope, SIGNAL, FIRST, LAST, '2017-12-04', '2018-02-01', 41)
    identity_controls = continuity.count_identity_controls(scope, IDENTITIES, 2018)
    anchor_counts = count_anchors(scope)
    added = dict(sorted(Counter(issue for _, issue in prices).items()))
    assert len(added) == 6 and set(added.values()) == {189}
    changes = compare_followup(prices, BEFORE, (), MARKS)
    return {
        'previous_result_sha256': archives.coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): archives.coverage.digest(path) for path in
                          (HERE / 'scope.csv', MARKS, ANCHORS, IDENTITIES, continuity.EXITS,
                           continuity.ADMISSIONS, continuity.EVENTS, archives.dated.two_archives.YAHOO)},
        'controls': {**lineage, 'identity_controls': identity_controls, 'valuation_controls': anchor_counts},
        'added_mark_counts_by_cusip': added,
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-nasdaq', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_nasdaq), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
