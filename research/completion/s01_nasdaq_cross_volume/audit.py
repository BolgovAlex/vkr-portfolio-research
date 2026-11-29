"""Compare Nasdaq CrossStats closing volume to frozen S01 boundaries."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_boundary_evidence_gap.audit import certified_cells, minimum_gap
from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
HEADER = ('Date', 'Symbol', 'ListingMarket', 'OpeningCross', 'ClosingCross', 'IntradayCross', '')


def reports_from_raw(raw, receipts):
    records = {}
    observations = []
    for receipt in receipts:
        day = receipt['date']
        content = (raw / receipt['file']).read_bytes()
        if len(content) != receipt['bytes'] or sha256(content).hexdigest() != receipt['sha256']:
            raise ValueError(f'Unexpected CrossStats bytes on {day}')
        reports = csv.reader(content.decode('ascii').splitlines())
        if tuple(field.strip() for field in next(reports)) != HEADER:
            raise ValueError(f'Unexpected CrossStats columns on {day}')
        if any(field.strip('-') for field in next(reports)):
            raise ValueError(f'Missing column divider on {day}')
        stamp = date.fromisoformat(day).strftime('%m/%d/%Y')
        names = {}
        totals = [0, 0, 0]
        final = False
        for number, line in enumerate(reports, 3):
            session, symbol, listing, opening, closing, intraday, empty = (field.strip() for field in line)
            if final or empty or stamp != session or not symbol or symbol in names:
                raise ValueError(f'Unexpected CrossStats line on {day}:{number}')
            amounts = tuple(map(int, (opening, closing, intraday)))
            if min(amounts) < 0:
                raise ValueError(f'Negative shares on {day}:{number}')
            if symbol == 'TOTAL':
                if listing != 'NULL' or tuple(totals) != amounts:
                    raise ValueError(f'CrossStats totals differ on {day}')
                final = True
                continue
            names[symbol] = (number, listing, amounts[1])
            totals = [subtotal + quantity for subtotal, quantity in zip(totals, amounts, strict=True)]
        if not final:
            raise ValueError(f'Missing CrossStats TOTAL on {day}')
        records[day] = names
        positive = Counter(listing for _, listing, volume in names.values() if volume > 0)
        observations.append({
            'session': day,
            'rows': len(names),
            'closing_cross_rows': sum(positive.values()),
            'closing_cross_rows_q_listing': positive['Q'],
            'closing_cross_rows_blank_listing': positive[''],
            'closing_cross_rows_other_listing': sum(n for m, n in positive.items() if m not in {'', 'Q'}),
            'opening_cross_shares': totals[0],
            'closing_cross_shares': totals[1],
            'intraday_cross_shares': totals[2],
        })
    return records, observations


def rows_for_boundaries(schedules, assignments, groups, reports):
    with (HERE.parent / 's01_nasdaq_nocp/boundary_nocp.csv').open() as stream:
        nocp = {(r['signal'], r['boundary'], r['security_id']): r for r in csv.DictReader(stream)}
    linked = []
    for signal, sessions in schedules.items():
        for side, day in (('entry', sessions[0]), ('exit', sessions[-1])):
            for issue, (symbol, dated_venue) in sorted(assignments[signal, day].items()):
                match = reports[day].get(symbol)
                if not match or match[2] == 0:
                    continue
                line, listing, shares = match
                price = nocp.get((signal, side, issue))
                if price and (price['session'], price['symbol']) != (day, symbol):
                    raise ValueError(f'NOCP key differs for {signal}, {side}, {issue}')
                linked.append({
                    'signal': signal, 'boundary': side, 'session': day, 'security_id': issue,
                    'symbol': symbol, 'pre_signal_scope': issue in groups[signal]['pre_signal'],
                    'crossstats_line': line, 'crossstats_listing_market': listing,
                    'dated_transfer_venue': dated_venue, 'nasdaq_closing_cross_shares': shares,
                    'nasdaq_nocp_usd': price['nasdaq_nocp_usd'] if price else None,
                    'prior_itch_listing_dates': price['prior_sample_dates_with_itch_listing'] if price else None,
                })
    return linked


def gap_and_months(freeze, months, schedules, groups, stronger, linked):
    market_by_day = defaultdict(set)
    possible_primary_by_day = defaultdict(set)
    volume_by_edge = defaultdict(set)
    possible_primary_by_edge = defaultdict(set)
    for row in linked:
        day, issue = row['session'], row['security_id']
        volume_by_edge[row['signal'], row['boundary']].add(issue)
        market_by_day[day].add(issue)
        if row['crossstats_listing_market'] in {'', 'Q'} and row['dated_transfer_venue'] != 'NYSE':
            possible_primary_by_day[day].add(issue)
            possible_primary_by_edge[row['signal'], row['boundary']].add(issue)
    optimistic = {day: stronger.get(day, set()) | market_by_day[day]
                  for day in market_by_day.keys() | stronger.keys()}
    possible_primary = {day: stronger.get(day, set()) | possible_primary_by_day[day]
                        for day in possible_primary_by_day.keys() | stronger.keys()}
    signals = list(schedules)
    bounds = [schedules[signal][0] for signal in signals] + [schedules[signals[-1]][-1]]
    month_rows = []
    for i, signal in enumerate(signals):
        entry, end = schedules[signal][0], schedules[signal][-1]
        if (entry, end) != (bounds[i], bounds[i + 1]):
            raise ValueError(f'Nonadjacent boundary at {signal}')
        pool = groups[signal]['pre_signal']
        left_close = stronger.get(entry, set()) & pool
        right_close = stronger.get(end, set()) & pool
        left_volume = volume_by_edge[signal, 'entry'] & pool
        right_volume = volume_by_edge[signal, 'exit'] & pool
        left_possible_primary = possible_primary_by_edge[signal, 'entry'] & pool
        right_possible_primary = possible_primary_by_edge[signal, 'exit'] & pool
        month_rows.append({
            'signal': signal, 'entry': entry, 'exit': end, 'pre_signal_count': len(pool),
            'entry_nasdaq_volume_symbol_links': len(left_volume),
            'exit_nasdaq_volume_symbol_links': len(right_volume),
            'both_nasdaq_volume_symbol_links': len(left_volume & right_volume),
            'entry_nyse_trade_witnesses': len(left_close), 'exit_nyse_trade_witnesses': len(right_close),
            'both_boundaries_combined_optimistic': len((left_volume | left_close) & (right_volume | right_close)),
            'both_boundaries_if_unknown_listing_is_primary': len((left_possible_primary | left_close)
                                                                  & (right_possible_primary | right_close)),
            'strict_paths_in_issued_m06': int(months[signal]['strict_execution_cash_paths']),
        })
    width = freeze['minimum_primary_width']
    pools = [groups[signal]['pre_signal'] for signal in signals]
    strict_gap, _ = minimum_gap(pools, bounds, stronger, width)
    optimistic_gap, _ = minimum_gap(pools, bounds, optimistic, width)
    primary_gap, _ = minimum_gap(pools, bounds, possible_primary, width)
    return month_rows, strict_gap, optimistic_gap, primary_gap


def audit(raw):
    freeze, months, rosters = frozen_rosters(ROOT)
    schedules, calendar = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(ROOT, months, rosters)
    _, assignments, _ = source.dated_assignments(ROOT, rosters, schedules)
    receipts = json.loads((HERE / 'sources.json').read_text())
    boundaries = {day for sessions in schedules.values() for day in (sessions[0], sessions[-1])}
    if {r['date'] for r in receipts} != boundaries or len(receipts) != len(boundaries):
        raise ValueError('CrossStats receipts differ from the frozen boundary calendar')
    reports, daily = reports_from_raw(raw, receipts)
    rows = rows_for_boundaries(schedules, assignments, groups, reports)
    stronger, strongest_side_rows = certified_cells(schedules, rosters)
    monthly, unchanged_gap, optimistic_gap, possible_primary_gap = gap_and_months(
        freeze, months, schedules, groups, stronger, rows,
    )
    scope = [row for row in rows if row['pre_signal_scope']]
    volume_issues = {(r['session'], r['security_id']) for r in scope}
    nocp = [r for r in rows if r['nasdaq_nocp_usd']]
    result = {
        'calendar_revision': calendar['base_revision'],
        'receipt_files': len(receipts),
        'files_bytes': sum(r['bytes'] for r in receipts),
        'total_positive_closing_cross_rows': sum(r['closing_cross_rows'] for r in daily),
        'scope_nasdaq_positive_side_links': len(scope),
        'scope_unique_issue_session_symbol_links': len(volume_issues),
        'scope_unique_issue_session_symbol_links_with_q': len({
            (r['session'], r['security_id']) for r in scope if r['crossstats_listing_market'] == 'Q'
        }),
        'nocp_side_links': len(nocp),
        'nocp_unique_issue_sessions': len({(r['session'], r['security_id']) for r in nocp}),
        'prior_certified_market_side_rows': strongest_side_rows,
        'strict_market_witness_gap_48': unchanged_gap,
        'optimistic_gap_48_if_all_positive_symbol_links_were_certified': optimistic_gap,
        'months_with_200_both_boundaries_optimistic': sum(
            r['both_boundaries_combined_optimistic'] >= freeze['minimum_primary_width'] for r in monthly),
        'optimistic_gap_48_if_unknown_listing_is_primary': possible_primary_gap,
        'months_with_200_both_boundaries_if_unknown_listing_is_primary': sum(
            r['both_boundaries_if_unknown_listing_is_primary'] >= freeze['minimum_primary_width'] for r in monthly),
        'strict_admitted_months_in_issued_m06': sum(
            r['strict_paths_in_issued_m06'] >= freeze['minimum_primary_width'] for r in monthly),
        'strategy_outcomes_read': False,
    }
    return {
        'by_session.csv': csv_text(daily),
        'by_month.csv': csv_text(monthly),
        'boundary_links.csv.gz': csv_text(rows),
        'evidence.json': json.dumps(result, indent=2) + '\n',
    }, result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--write', action='store_true')
    args = parser.parse_args()
    files, result = audit(args.raw)
    for name, expected in files.items():
        path = HERE / name
        if args.check:
            actual = gzip.decompress(path.read_bytes()).decode() if path.suffix == '.gz' else path.read_text()
            if actual != expected:
                raise SystemExit(f'CrossStats audit changed: {name}')
        elif path.suffix == '.gz':
            path.write_bytes(gzip.compress(expected.encode(), mtime=0))
        else:
            path.write_text(expected)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
