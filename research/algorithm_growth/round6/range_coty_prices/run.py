"""Reconcile retained-stock nominal marks for Range Resources and Coty."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.dated_basis_marks import run as dated
from research.algorithm_growth.round6.kohls_prices import run as kohls
from research.algorithm_growth.round6.nvent_year import run as archival
from research.algorithm_growth.round6.two_archive_marks import archive as nasdaq


HERE = Path(__file__).resolve().parent
SCOPE = HERE / 'scope.csv'
ANCHORS = HERE / 'anchors.csv'
MARKS = HERE / 'valuation_marks.csv'
BEFORE = kohls.HERE / 'result.json'
ROOT = kohls.ROOT
FIELDS = ('date', 'security_id', 'ticker', 'nominal_close_usd', 'scope', 'execution_allowed',
          'nasdaq_close_usd', 'nasdaq_line', 'nasdaq_volume', 'frozen_yahoo_close_usd')


def frozen_panel(scope):
    symbol_map = {row['ticker']: row for row in scope}
    assert len(symbol_map) == len(scope)
    assert len({row['security_id'] for row in scope}) == len(scope)
    return dated.yahoo_prices(symbol_map, {})


def raw_archives(scope, root):
    return {
        row['ticker']: archival.read_raw(
            'nasdaq', root / (row['ticker'] + '.csv'),
            {'nasdaq': {'sha256': row['nasdaq_sha256'], 'date_format': '%m/%d/%Y'}},
        ) for row in scope
    }


def capture(scope, missing, raw_root):
    panel = frozen_panel(scope)
    raw = raw_archives(scope, raw_root)
    entries = []
    for row in scope:
        ticker, issue = row['ticker'], row['security_id']
        for day, key in sorted(missing):
            if key != issue or not row['nominal_from'] <= day <= row['nominal_through']:
                continue
            line, close, volume = raw[ticker][date.fromisoformat(day)]
            frozen, scale = panel[ticker, day]
            assert close == frozen and scale == Decimal(1)
            entries.append((day, issue, ticker, close, 'valuation_only', False, close, line, volume, frozen))
    return entries


def check_marks(raw_root=None, directory=HERE):
    scope = archival.rows(directory / SCOPE.name)
    panel = frozen_panel(scope)
    by_issue = {row['security_id']: row for row in scope}
    records = archival.rows(directory / MARKS.name)
    prices = {}
    for row in records:
        day, issue, ticker = row['date'], row['security_id'], row['ticker']
        identity = by_issue[issue]
        assert identity['ticker'] == ticker and identity['nominal_from'] <= day <= identity['nominal_through']
        assert (day, issue) not in prices and row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        close = Decimal(row['nominal_close_usd'])
        assert close > 0 and archival.cents(close) == close and int(row['nasdaq_line']) > 1
        assert int(row['nasdaq_volume']) > 0
        assert close == Decimal(row['nasdaq_close_usd']) == Decimal(row['frozen_yahoo_close_usd'])
        assert panel[ticker, day] == (close, Decimal(1))
        prices[day, issue] = close
    if raw_root is not None:
        expected = [dict(zip(FIELDS, map(str, row), strict=True)) for row in capture(scope, prices, raw_root)]
        assert records == expected
    by_ticker = {row['ticker']: row for row in scope}
    for row in archival.rows(directory / ANCHORS.name):
        identity = by_ticker[row['ticker']]
        assert prices[row['date'], identity['security_id']] == Decimal(row['nominal_close_usd'])
    return scope, prices


def audit(raw_root=None):
    scope, prices = check_marks(raw_root)
    components = kohls.components
    intuitive = components.intuitive
    later = intuitive.later
    followup = later.followup
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, later.reused.TERMS, later.TERMS, components.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS, kohls.MARKS)
    settings = {'additional_terms': cash, 'identity_path': bridge.MOVES, 'include_missing_hold_marks': True,
                'split_terms': (intuitive.TERMS, components.SPLIT)}
    before = coverage.run(ROOT, protocol, valuation_paths=valuation, **settings)
    previous = json.loads(BEFORE.read_text())
    assert len(before['missing_hold_marks']) == previous['unique_missing_marks']['possible_hold_missing_mark']['after']
    after = coverage.run(ROOT, protocol, valuation_paths=(*valuation, MARKS), **settings)
    assert before['identity_transfers'] == after['identity_transfers']
    prior_gaps, after_gaps = (set(window['missing_hold_marks']) for window in (before, after))
    assert prior_gaps - after_gaps == prices.keys() and not (after_gaps - prior_gaps)
    changes = prior.compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (SCOPE, MARKS, ANCHORS, dated.two_archives.YAHOO)},
        'nasdaq_source_files': {row['ticker']: nasdaq.URL + row['ticker'] + '.csv' for row in scope},
        'added_mark_counts_by_cusip': dict(sorted(Counter(issue for _, issue in prices).items())),
        'price_controls': archival.rows(ANCHORS),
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
