"""Audit dated continuity for two successor issues on the frozen development tape."""

from argparse import ArgumentParser
import csv
from collections import Counter
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.identity import IdentityBridge
from research.algorithm_growth.round6.cta_hold_marks import run as cta
from research.algorithm_growth.round6.dated_basis_marks import run as dated
from research.algorithm_growth.round6.two_archive_marks import run as two_archives
from research.algorithm_growth.round6.valuation_only import run as prior
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
MOVES = HERE / 'moves.csv'
CONFLICTS = HERE / 'quote_conflicts.csv'
NATIVE = ROOT / 'research/data_foundation/s04/development_daily_paths.parquet'


def native_successor_prices(bridge):
    columns = ['signal_date', 'security_id', 'date', 'nominal_close_candidate_usd', 'quote_status']
    data = pd.read_parquet(NATIVE, columns=columns, filters=[
        ('security_id', 'in', [move.new_id for move in bridge.moves]),
    ])
    data['date'] = pd.to_datetime(data.date).dt.strftime('%Y-%m-%d')
    data = data.sort_values(['signal_date', 'security_id']).drop_duplicates(['date', 'security_id'], keep='last')
    valid = np.isfinite(data.nominal_close_candidate_usd) & data.nominal_close_candidate_usd.gt(0)
    return {(row.date, row.security_id): (Decimal(str(row.nominal_close_candidate_usd)), row.quote_status)
            for row in data.loc[valid].itertuples(index=False)}


def verify_conflicts(native_prices, nasdaq_path=None):
    with CONFLICTS.open(newline='') as source:
        rows = list(csv.DictReader(source))
    for row in rows:
        key = row['date'], row['security_id']
        native_price, status = native_prices[key]
        yahoo_price = Decimal(row['yahoo_close_usd'])
        nasdaq_price = Decimal(row['nasdaq_archive_close_usd'])
        assert native_price == yahoo_price and status == 'conditional_nominal_vendor_close'
        assert yahoo_price != nasdaq_price and nasdaq_price > 0
        if nasdaq_path is not None:
            assert coverage.digest(nasdaq_path) == row['nasdaq_source_sha256']
            with nasdaq_path.open(newline='') as source:
                raw = next(values for line, values in enumerate(csv.DictReader(source), 2)
                           if line == int(row['nasdaq_source_line']))
            assert raw['Date'] == date.fromisoformat(row['date']).strftime('%m/%d/%Y')
            assert Decimal(raw['Close'].replace('$', '').replace(',', '')) == nasdaq_price
    return rows


def compare_identity(before, after, bridge, native_prices):
    for prior_window, new_window in zip(before['windows'], after['windows'], strict=True):
        assert (prior_window['origin'], prior_window['terminal']) == (new_window['origin'], new_window['terminal'])
        assert prior_window['layers']['s04'] == new_window['layers']['s04']
    assert before['roster_inputs'] == after['roster_inputs']
    assert before['continuity_counts_full_release'] == after['continuity_counts_full_release']
    assert before['cash_counts_full_release'] == after['cash_counts_full_release']
    move_path = MOVES.relative_to(ROOT).as_posix()
    assert {key: val for key, val in after['source_sha256'].items() if key != move_path} == before['source_sha256']
    old, new = (set(state['missing_hold_marks']) for state in (before, after))
    moved_old = {(day, issue) for day, issue in old if bridge.issue(date.fromisoformat(day), issue) != issue}
    mapped = {(day, bridge.issue(date.fromisoformat(day), issue)) for day, issue in old}
    related = {move.old_id for move in bridge.moves} | {move.new_id for move in bridge.moves}
    assert {(day, issue) for day, issue in old if issue not in related} == {
        (day, issue) for day, issue in new if issue not in related
    }
    assert all(bridge.issue(date.fromisoformat(day), issue) == issue for day, issue in new)
    recovered = {(day, bridge.issue(date.fromisoformat(day), issue)) for day, issue in moved_old}
    assert recovered == mapped - new and not (new - mapped)
    assert recovered <= native_prices.keys()
    by_ticker = {move.new_id: move.ticker for move in bridge.moves}
    return {
        'recovered_from_existing_native_quotes_by_ticker':
            dict(sorted(Counter(by_ticker[issue] for _, issue in recovered).items())),
        'obsolete_missing_price_keys_before': len(moved_old),
        'fewer_missing_keys_after_label_merge': len(old) - len(mapped),
        'moved_or_shared_keys_without_a_valuation_gap': len(mapped - new),
        'newly_visible_successor_gaps': len(new - mapped),
        'identity_transfers': after['identity_transfers'],
    }


def coverage_totals(result):
    layer = result['counts_by_layers'][prior.LAYER]
    return {
        'unique_missing_keys': layer['unique_missing_keys'],
        'window_gates': {key: layer[key] for key in prior.GATES},
    }


def audit(nasdaq_path):
    previous_file = dated.HERE / 'result.json'
    reference = json.loads(previous_file.read_text())
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, cta.MARKS, two_archives.MARKS, dated.MARKS)
    cash = (prior.fortive.TERMS, prior.issuer.TERMS)
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    before = coverage.run(ROOT, protocol, additional_terms=cash, valuation_paths=valuation,
                          include_missing_hold_marks=True)
    assert before['origin_windows'] == reference['windows']
    assert coverage_totals(before)['unique_missing_keys']['possible_hold_missing_mark'] == (
        reference['unique_missing_marks']['possible_hold_missing_mark']['after']
    )
    assert coverage.digest(dated.MARKS) == reference['source_sha256'][dated.MARKS.name]
    canonical = coverage.run(ROOT, protocol, additional_terms=cash, valuation_paths=valuation,
                             include_missing_hold_marks=True, identity_path=MOVES)
    bridge = IdentityBridge.read(MOVES)
    native_prices = native_successor_prices(bridge)
    identity_report = compare_identity(before, canonical, bridge, native_prices)
    conflicts = verify_conflicts(native_prices, nasdaq_path)
    return {
        'previous_result_sha256': coverage.digest(previous_file),
        'source_sha256': {path.name: coverage.digest(path) for path in (MOVES, CONFLICTS, NATIVE)},
        'windows': before['origin_windows'],
        'coverage_before': coverage_totals(before),
        'coverage_after_identity_only': coverage_totals(canonical),
        **identity_report,
        'added_quotes': 0,
        'disputed_quotes_excluded_from_strict_evidence': conflicts,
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
