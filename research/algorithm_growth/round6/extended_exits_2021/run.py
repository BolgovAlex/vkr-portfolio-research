"""Verify 2020–2021 retained-stock valuation series after the S04 boundary."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from research.algorithm_growth.round6.extended_exits_2018 import run as prior


HERE = Path(__file__).resolve().parent
ROOT = prior.ROOT
MARKS = HERE / 'valuation_marks.csv'
BEFORE = prior.HERE / 'result.json'
IDENTITY_QUARTERS = ((2020, 4), (2021, 1), (2021, 2), (2021, 3))
DATES = {day: day for day in ('2020-12-31', '2021-03-31', '2021-06-30')}
DIRECT = {('AAPL', day): 'sec_closing_price' for day in ('2021-03-31', '2021-06-30')}


def audit(raw_root=None):
    scope, prices = prior.archives.check_marks(raw_root, directory=HERE)
    continuity = prior.continuity
    lineage = continuity.validate_lineage(scope, '2020-07-31', '2020-11-03', '2021-08-02',
                                          '2020-09-02', '2020-11-02', 43)
    identities = HERE / 'identity_controls.csv'
    anchors = HERE / 'anchors.csv'
    identity_controls = continuity.count_identity_controls(scope, identities, 2020, IDENTITY_QUARTERS)
    anchor_counts = prior.count_anchors(scope, anchors, DATES, DIRECT)
    assert anchor_counts == {'fund_position': 10, 'sec_closing_price': 2}
    added = dict(sorted(Counter(issue for _, issue in prices).items()))
    assert len(added) == 4 and set(added.values()) == {187}
    changes = prior.compare_followup(prices, BEFORE, (prior.MARKS,), MARKS)
    digest = prior.archives.coverage.digest
    sources = (HERE / 'scope.csv', MARKS, anchors, identities, continuity.EXITS,
               continuity.ADMISSIONS, continuity.EVENTS, prior.archives.dated.two_archives.YAHOO)
    return {
        'previous_result_sha256': digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path) for path in sources},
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
