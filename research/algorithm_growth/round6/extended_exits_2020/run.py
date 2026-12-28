"""Extend the valuation record beyond the original two-cycle S04 exit coverage."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

import pandas as pd

from research.algorithm_growth.round6.range_coty_prices import run as prior


HERE = Path(__file__).resolve().parent
ROOT = prior.ROOT
SCOPE = HERE / 'scope.csv'
MARKS = HERE / 'valuation_marks.csv'
ANCHORS = HERE / 'anchors.csv'
IDENTITIES = HERE / 'identity_controls.csv'
BEFORE = prior.HERE / 'result.json'
EXITS = ROOT / 'research/stages/s04/cash_continuity/exits/continuation_marks.csv'
ADMISSIONS = ROOT / 'research/data_foundation/s02/admissions.parquet'
EVENTS = ROOT / 'data/release_v1/prices/events.csv.gz'
SIGNAL = '2019-10-31'
FIRST = '2020-02-04'
LAST = '2020-10-30'
AON_EXCHANGE = 'https://www.sec.gov/Archives/edgar/data/315293/000087666120000277/ruleprovisionnotice.htm'


def validate_lineage(scope, signal, first, last, exit_first, exit_last, exit_sessions):
    ticks = {item['ticker'] for item in scope}
    pairs = {(item['ticker'], item['security_id']) for item in scope}
    by_ticker = {item['ticker']: item for item in scope}
    assert len(pairs) == len(scope)
    admission = pd.read_parquet(ADMISSIONS, columns=['signal_date', 'security_id', 'ticker', 'provider_ticker'])
    admitted = admission.loc[admission.signal_date.eq(signal) & admission.ticker.isin(ticks)]
    assert set(zip(admitted.ticker, admitted.security_id, strict=True)) == pairs
    assert admitted.ticker.eq(admitted.provider_ticker).all()
    assert all(item['nominal_from'] == first and item['nominal_through'] == last for item in scope)

    physical = pd.read_csv(EXITS)
    exits = physical.loc[physical.signal_date.eq(signal) & physical.source_symbol.isin(ticks)]
    for ticker, rows in exits.groupby('source_symbol'):
        item = by_ticker[ticker]
        assert rows.date.nunique() == len(rows) == exit_sessions
        assert rows.date.min() == exit_first and rows.date.max() == exit_last
        assert rows.security_id.eq(item['security_id']).all() and rows.v1_security_id.eq(item['panel_id']).all()
        assert rows.identity_for_exit.all()
    assert exits.source_symbol.nunique() == len(ticks)

    events = pd.read_csv(EVENTS, usecols=['source_symbol', 'event_date', 'event_type'])
    splits = events.loc[events.source_symbol.isin(ticks) & events.event_date.between(first, last)
                        & events.event_type.eq('splits')]
    assert splits.empty
    return {'signal': signal, 'original_exit_sessions_per_issue': exit_sessions,
            'stored_split_indicators_during_gap': len(splits)}


def count_identity_controls(scope, path, year, quarters=None):
    by_ticker = {item['ticker']: item for item in scope}
    ticks = set(by_ticker)
    expected = {(year, quarter) for quarter in range(1, 5)} if quarters is None else set(quarters)
    identities = prior.archival.rows(path)
    by_quarter = defaultdict(set)
    for row in identities:
        item = by_ticker[row['ticker']]
        assert 'CUSIP.' + row['cusip'] == item['security_id']
        period = int(row.get('year', year)), int(row['quarter'])
        assert period in expected and int(row['page']) > 0
        filename = f'13flist{period[0]}q{period[1]}.pdf'
        assert row['source_url'] in (
            f'https://www.sec.gov/divisions/investment/13f/{filename}',
            f'https://www.sec.gov/files/investment/{filename}',
        )
        assert re.fullmatch('[0-9a-f]{64}', row['source_sha256'])
        line = row['source_line'].split()
        assert ''.join(line[:3]) == row['cusip']
        assert not {'DELETED', 'CALL', 'PUT'}.intersection(line[3:])
        assert row['ticker'] not in by_quarter[period]
        by_quarter[period].add(row['ticker'])
    assert set(by_quarter) == expected and all(t == ticks for t in by_quarter.values())
    return len(identities)


def validate_anchor_basis(scope):
    ticks = {item['ticker'] for item in scope}
    assert 'AON' not in ticks
    lineage = validate_lineage(scope, SIGNAL, FIRST, LAST, '2019-12-03', '2020-02-03', 42)
    identities = count_identity_controls(scope, IDENTITIES, 2020)
    fund = prior.archival.rows(ANCHORS)
    by_date = defaultdict(set)
    for rec in fund:
        assert rec['ticker'] in ticks and rec['ticker'] not in by_date[rec['date']]
        by_date[rec['date']].add(rec['ticker'])
        value_per_share = Decimal(rec['value_usd']) / Decimal(rec['shares'])
        assert prior.archival.cents(value_per_share) == Decimal(rec['nominal_close_usd'])
        assert rec['source_url'].startswith('https://www.sec.gov/Archives/edgar/data/')
        assert re.fullmatch('[0-9a-f]{64}', rec['source_sha256'])
    assert set(by_date) == {'2020-03-31', '2020-06-30', '2020-09-30'} and all(t == ticks for t in by_date.values())

    return {'signal': lineage['signal'], 'original_exit_sessions_per_issue': lineage['original_exit_sessions_per_issue'],
            'identity_controls': identities, 'fund_valuation_controls': len(fund),
            'stored_split_indicators_during_gap': lineage['stored_split_indicators_during_gap']}


def audit(raw_root=None):
    scope, prices = prior.check_marks(raw_root, directory=HERE)
    controls = validate_anchor_basis(scope)
    components = prior.kohls.components
    intuitive = components.intuitive
    later = intuitive.later
    followup = later.followup
    bridge = followup.bridge
    valuation_base = bridge.prior
    coverage = prior.coverage
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (valuation_base.fortive.TERMS, valuation_base.issuer.TERMS, followup.TERMS, later.reused.TERMS,
            later.TERMS, components.TERMS)
    valuation = (valuation_base.M03, valuation_base.COURT, valuation_base.wiki_source.EARLY, bridge.cta.MARKS,
                 bridge.two_archives.MARKS, bridge.dated.MARKS, prior.kohls.MARKS, prior.MARKS)
    settings = {'additional_terms': cash, 'identity_path': bridge.MOVES, 'include_missing_hold_marks': True,
                'split_terms': (intuitive.TERMS, components.SPLIT)}
    before = coverage.run(ROOT, protocol, valuation_paths=valuation, **settings)
    previous = json.loads(BEFORE.read_text())
    assert len(before['missing_hold_marks']) == previous['unique_missing_marks']['possible_hold_missing_mark']['after']
    after = coverage.run(ROOT, protocol, valuation_paths=(*valuation, MARKS), **settings)
    assert before['identity_transfers'] == after['identity_transfers']
    prior_gaps, after_gaps = (set(window['missing_hold_marks']) for window in (before, after))
    assert prior_gaps - after_gaps == prices.keys() and not (after_gaps - prior_gaps)
    changes = valuation_base.compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (SCOPE, MARKS, ANCHORS, IDENTITIES, EXITS, ADMISSIONS, EVENTS,
                                       prior.dated.two_archives.YAHOO)},
        'controls': controls,
        'added_mark_counts_by_cusip': dict(sorted(Counter(issue for _, issue in prices).items())),
        'scope_exclusion': {'ticker': 'AON', 'effective_on': '2020-04-01', 'old_cusip': 'G0408V102',
                            'new_cusip': 'G0403H108', 'source': AON_EXCHANGE},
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
