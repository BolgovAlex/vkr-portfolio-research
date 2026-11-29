"""Reconcile a dated Kohl's retained-stock valuation series inside S09."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.component_cash_terms import run as components
from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.dated_basis_marks import run as dated
from research.algorithm_growth.round6.nvent_year import run as archival


HERE = Path(__file__).resolve().parent
MARKS = HERE / 'valuation_marks.csv'
ANCHORS = HERE / 'anchors.csv'
BEFORE = components.HERE / 'result.json'
ROOT = components.ROOT
ISSUE = 'CUSIP.500255104'
FIRST = '2021-02-02'
LAST = '2021-11-01'
IDENTITY_SOURCE = 'https://www.sec.gov/Archives/edgar/data/1640326/000092189521000729/sc13da109050035_03122021.htm'
ARCHIVES = {
    'nasdaq': {
        'url': 'https://raw.githubusercontent.com/dieperdev/nasdaq-stock-data/0352380b59129a878249aedbb1723696c893f920/data/KSS.csv',
        'sha256': 'ab7d568f5486afe9dc41b11a75e94663cf0ffc9b652f88040338fbc6f4c1deef',
        'date_format': '%m/%d/%Y',
    },
    'yahoo': {
        'url': 'https://raw.githubusercontent.com/dieperdev/yfinance-stock-data/a342efb774eb9ba994d553f735372ec04e944063/data/KSS.csv',
        'sha256': 'cd79d0ace1b3f94838737b5109d52b2ab1352467700f0f09e033f5f28d5cd4e4',
        'date_format': '%Y-%m-%d',
    },
}
FIELDS = ('date', 'security_id', 'nominal_close_usd', 'scope', 'execution_allowed',
          'nasdaq_close_usd', 'nasdaq_line', 'nasdaq_volume', 'yahoo_close_usd', 'yahoo_line', 'yahoo_volume')


def capture(days, nasdaq, yahoo):
    quotes = {kind: archival.read_raw(kind, path, ARCHIVES) for kind, path in (('nasdaq', nasdaq), ('yahoo', yahoo))}
    rows = []
    for stamp in sorted(days):
        day = date.fromisoformat(stamp)
        number, close, volume = quotes['nasdaq'][day]
        other_number, other_close, other_volume = quotes['yahoo'][day]
        assert close == other_close and close > 0
        rows.append((stamp, ISSUE, close, 'valuation_only', False, close, number, volume,
                     other_close, other_number, other_volume))
    return rows


def verify_marks(nasdaq, yahoo):
    rows = archival.rows(MARKS)
    closes = {}
    equal_volume, rounded_volume = 0, 0
    for row in rows:
        day = row['date']
        assert FIRST <= day <= LAST and day not in closes and row['security_id'] == ISSUE
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        close = Decimal(row['nominal_close_usd'])
        assert close.is_finite() and close > 0 and archival.cents(close) == close
        assert close == Decimal(row['nasdaq_close_usd']) == Decimal(row['yahoo_close_usd'])
        assert int(row['nasdaq_line']) > 1 and int(row['yahoo_line']) > 1
        nasdaq_volume, yahoo_volume = int(row['nasdaq_volume']), int(row['yahoo_volume'])
        assert nasdaq_volume > 0 and yahoo_volume > 0
        equal_volume += int(nasdaq_volume == yahoo_volume)
        rounded_volume += int((nasdaq_volume + 50) // 100 * 100 == yahoo_volume)
        closes[day] = close
    if nasdaq is not None:
        expected = [dict(zip(FIELDS, map(str, row), strict=True)) for row in capture(closes, nasdaq, yahoo)]
        assert rows == expected
    for anchor in archival.rows(ANCHORS):
        per_share = Decimal(anchor['rounded_value_usd']) / Decimal(anchor['shares'])
        assert archival.cents(per_share) == closes[anchor['date']], anchor
    return closes, equal_volume, rounded_volume


def check_frozen_yahoo(prices):
    identity = {'KSS': {'panel_id': 'US.CIK0000885639.COMMON', 'nominal_from': FIRST}}
    frozen = dated.yahoo_prices(identity, {})
    assert all(frozen['KSS', day] == (close, Decimal(1)) for day, close in prices.items())
    return len(prices)


def audit(nasdaq=None, yahoo=None):
    prices, equal_volume, rounded_volume = verify_marks(nasdaq, yahoo)
    frozen_matches = check_frozen_yahoo(prices)
    intuitive = components.intuitive
    later = intuitive.later
    followup = later.followup
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, later.reused.TERMS, later.TERMS, components.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    settings = {'additional_terms': cash, 'identity_path': bridge.MOVES, 'include_missing_hold_marks': True,
                'split_terms': (intuitive.TERMS, components.SPLIT)}
    before = coverage.run(ROOT, protocol, valuation_paths=valuation, **settings)
    after = coverage.run(ROOT, protocol, valuation_paths=(*valuation, MARKS), **settings)
    assert before['identity_transfers'] == after['identity_transfers']
    prior_gaps, after_gaps = (set(window['missing_hold_marks']) for window in (before, after))
    assert prior_gaps - after_gaps == {(day, ISSUE) for day in prices}
    assert not (after_gaps - prior_gaps)
    changes = prior.compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path) for path in (MARKS, ANCHORS, bridge.two_archives.YAHOO)},
        'identity_source': IDENTITY_SOURCE,
        'archives': ARCHIVES,
        'added_valuation_marks': len(prices),
        'frozen_yahoo_matches': frozen_matches,
        'equal_raw_reported_volumes': equal_volume,
        'yahoo_volume_equal_to_nasdaq_after_rounding_to_100': rounded_volume,
        'fund_valuation_controls': archival.rows(ANCHORS),
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--nasdaq', type=Path)
    parser.add_argument('--yahoo', type=Path)
    args = parser.parse_args()
    if (args.nasdaq is None) != (args.yahoo is None):
        parser.error('Supply both raw archives')
    payload = json.dumps(audit(args.nasdaq, args.yahoo), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
