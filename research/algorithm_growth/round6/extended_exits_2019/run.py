"""Verify five retained-stock valuation series following the 2018 signals."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.extended_exits_2018 import run as earlier
from research.algorithm_growth.round6.extended_exits_2020 import run as continuity
from research.algorithm_growth.round6.extended_exits_2021 import run as previous
from research.algorithm_growth.round6.range_coty_prices import run as archives

HERE = Path(__file__).resolve().parent
ROOT = continuity.ROOT
MARKS = HERE / 'valuation_marks.csv'
ANCHORS = HERE / 'anchors.csv'
IDENTITIES = HERE / 'identity_controls.csv'
BEFORE = previous.HERE / 'result.json'
QUARTERS = ((2018, 3), (2018, 4), (2019, 1), (2019, 2), (2019, 3))
GROUPS = (
    (('AEE',), '2018-04-30', '2018-08-02', '2019-05-01', '2018-06-04', '2018-08-01', 42),
    (('XEL',), '2018-05-31', '2018-09-05', '2019-06-03', '2018-07-03', '2018-09-04', 44),
    (('ADSK', 'BBY', 'TGT'), '2018-07-31', '2018-11-02', '2019-08-01', '2018-09-05', '2018-11-01', 42),
)
DATES = {
    'AEE': {'2018-09-28': '2018-09-30', '2018-12-31': '2018-12-31', '2019-03-29': '2019-03-31'},
    'XEL': {'2018-09-28': '2018-09-30', '2018-12-31': '2018-12-31', '2019-03-29': '2019-03-31'},
    **{ticker: {'2018-12-31': '2018-12-31', '2019-03-29': '2019-03-31', '2019-06-28': '2019-06-30'}
       for ticker in ('ADSK', 'BBY', 'TGT')},
}


def count_anchors(scope):
    by_ticker = defaultdict(set)
    assert {row['ticker'] for row in scope} == set(DATES)
    for row in archives.archival.rows(ANCHORS):
        ticker, day = row['ticker'], row['date']
        assert ticker in DATES and day in DATES[ticker] and day not in by_ticker[ticker]
        by_ticker[ticker].add(day)
        assert row['reported_date'] == DATES[ticker][day] and row['source_type'] == 'fund_position'
        assert row['source_url'].startswith('https://www.sec.gov/Archives/edgar/data/')
        assert re.fullmatch('[0-9a-f]{64}', row['source_sha256'])
        assert archives.archival.cents(Decimal(row['value_usd']) / Decimal(row['shares'])) == Decimal(row['nominal_close_usd'])
    assert {ticker: days for ticker, days in by_ticker.items()} == {ticker: set(days) for ticker, days in DATES.items()}
    return sum(map(len, by_ticker.values()))


def audit(raw_root=None):
    scope, prices = archives.check_marks(raw_root, directory=HERE)
    lineage = {}
    for tickers, signal, first, last, exit_first, exit_last, sessions in GROUPS:
        group = [row for row in scope if row['ticker'] in tickers]
        assert {row['ticker'] for row in group} == set(tickers)
        lineage[signal] = continuity.validate_lineage(group, signal, first, last, exit_first, exit_last, sessions)
    identity_controls = continuity.count_identity_controls(scope, IDENTITIES, 2019, quarters=QUARTERS)
    anchor_count = count_anchors(scope)
    added = dict(sorted(Counter(issue for _, issue in prices).items()))
    assert added == {'CUSIP.023608102': 187, 'CUSIP.052769106': 186, 'CUSIP.086516101': 186,
                     'CUSIP.87612E106': 186, 'CUSIP.98389B100': 186}
    changes = earlier.compare_followup(prices, BEFORE, (earlier.MARKS, previous.MARKS), MARKS)
    return {
        'previous_result_sha256': archives.coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): archives.coverage.digest(path) for path in
                          (HERE / 'scope.csv', MARKS, ANCHORS, IDENTITIES, continuity.EXITS,
                           continuity.ADMISSIONS, continuity.EVENTS, archives.dated.two_archives.YAHOO)},
        'controls': {'lineage_by_signal': lineage, 'identity_controls': identity_controls,
                     'fund_valuation_controls': anchor_count},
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
