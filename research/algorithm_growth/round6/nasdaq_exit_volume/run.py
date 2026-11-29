"""Check Nasdaq exit auction volume on identity-confirmed S09 rows."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

from research.algorithm_growth.round6.exit_close_references import run as exits
from research.algorithm_growth.round6.hsic_forward_split import run as hsic
from research.completion.s01_monthly_paths.audit import csv_text
from research.completion.s01_nasdaq_cross_volume.audit import reports_from_raw

HERE = Path(__file__).resolve().parent


def audit(raw):
    protocol, settings = hsic.coverage_inputs()
    settings['split_terms'] += (hsic.TERMS,)
    snapshot = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings)
    gaps = {tuple(key) for key in snapshot['missing_off_roster_trade_states']}
    receipts = json.loads((HERE / 'sources.json').read_text())
    dates = {day for day, _ in gaps}
    if {r['date'] for r in receipts} != dates or len(receipts) != len(dates):
        raise ValueError('The CrossStats input dates differ from the S09 exit gap dates')
    reports, _ = reports_from_raw(raw, receipts)
    population = exits.candidates(gaps)
    rows = []
    for (day, ticker), candidate in sorted(population.items()):
        cross = reports[day].get(ticker)
        if cross and cross[2] > 0:
            line, listing, shares = cross
            rows.append(dict(date=day, security_id=candidate['security_id'], symbol=ticker,
                             crossstats_line=line, listing_market=listing, closing_cross_shares=shares))
    all_crosses = {(row['date'], row['security_id']) for row in rows}
    nasdaq_listed = {(row['date'], row['security_id']) for row in rows if row['listing_market'] == 'Q'}
    bounds = exits.state_gap_lower_bounds(snapshot['windows'], nasdaq_listed)
    counts = snapshot['counts_by_layers']['continuity_and_cash']
    evidence = {
        'archive_sessions': len(dates),
        'missing_exit_status_keys': len(gaps),
        'date_matched_candidates_with_positive_regular_volume_and_no_nominal_close': len(population),
        'positive_crossstats_matches': len(all_crosses),
        'matches_by_listing_market': dict(Counter(row['listing_market'] for row in rows)),
        'entry_supported_windows': len(bounds),
        'fully_covered_windows_after_no_gate_changes': counts['conservative_inventory_support_complete'],
        'remaining_status_keys_if_all_nasdaq_listed_matches_resolve_status': len(gaps - nasdaq_listed),
        'min_remaining_status_gaps_in_entry_supported_windows_if_all_nasdaq_matches_resolve': min(bounds.values()),
        'trade_state_rows_added': 0,
    }
    return rows, evidence


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--write', action='store_true')
    args = parser.parse_args()
    rows, evidence = audit(args.raw)
    for name, generated in (('exit_volume.csv', csv_text(rows)),
                            ('result.json', json.dumps(evidence, indent=2) + '\n')):
        path = HERE / name
        if args.check:
            if path.read_text() != generated:
                raise SystemExit(f'Nasdaq exit volume audit changed: {name}')
        else:
            path.write_text(generated)
    print(json.dumps(evidence))


if __name__ == '__main__':
    main()
