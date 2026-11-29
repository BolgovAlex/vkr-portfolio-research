"""Check S09 exits against exchange volumes and NYSE halt events."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
import json
from pathlib import Path

from research.algorithm_growth.round6.published_exit_auction import broad_bridge as bridge
from research.algorithm_growth.round6.published_exit_auction import nonmember_identity


HERE = Path(__file__).resolve().parent
QUARTERS = {
    '2019-03-31': '0001144204-19-026247', '2019-06-30': '0001144204-19-039761',
    '2019-09-30': '0001104659-19-063765', '2019-12-31': '0001104659-20-020869',
    '2020-03-31': '0001104659-20-062244', '2020-06-30': '0001104659-20-095098',
    '2020-09-30': '0001104659-20-125446', '2020-12-31': '0001104659-21-021334',
    '2021-03-31': '0001104659-21-066511', '2021-06-30': '0001104659-21-104704',
    '2021-09-30': '0001104659-21-137530', '2021-12-31': '0001104659-22-021622',
}
HALT_URL = 'https://www.nyse.com/api/trade-halts/historical/download'
HALT_SHA256 = '7fcc5e794e5414fb38828ebb443b5894d6d76ffae5755f28acb0b22c90d50d4a'
HALT_COLUMNS = ['Halt Date', 'Halt Time', 'Symbol', 'Name', 'Exchange', 'Reason',
                'Resume Date', 'NYSE Resume Time']
SUCCESSIONS = (HERE.parent / 'aon_continuity/move.csv', HERE.parent / 'apa_identity/moves.csv')
STATUS_GAP = 'off_roster_missing_trade_state'
RIGHT_GAP = 'possible_hold_unresolved_right'


def dated_successors(gaps, selected):
    missing = gaps - {(day, row['security_id']) for (day, _), row in selected.items()}
    result = {}
    for path in SUCCESSIONS:
        with path.open(newline='') as stream:
            move, = csv.DictReader(stream)
        for day, issue in sorted(missing):
            if issue == move['new_id'] and day >= move['first_session']:
                key = day, move['ticker']
                if key in selected or key in result:
                    raise ValueError(f'Ambiguous ticker on exit date: {key}')
                result[key] = {'date': day, 'symbol': key[1], 'security_id': issue,
                               'successor_first_session': move['first_session'],
                               'succession_source': move['source_url']}
    return result


def halt_overlap(path, gaps, symbols):
    if bridge.run.digest(path) != HALT_SHA256:
        raise ValueError('NYSE halt snapshot hash differs')
    targets = defaultdict(set)
    for day, symbol in symbols:
        targets[symbol].add(day)
    dates, notices = set(), []
    counts = Counter()
    with path.open(newline='', encoding='utf-8-sig') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HALT_COLUMNS:
            raise ValueError('Unexpected NYSE halt columns')
        for line, event in enumerate(reader, start=2):
            counts['records'] += 1
            start = date.fromisoformat(event['Halt Date']).isoformat()
            reported_resume = event['Resume Date']
            resume = (date.fromisoformat(reported_resume).isoformat()
                      if reported_resume not in {'', 'See Subsequent Halt'} else None)
            counts['missing_resume_date'] += resume is None
            dates.add(start)
            for day in sorted(targets.get(event['Symbol'], ())):
                if day == start or (resume and start < day <= resume):
                    issue = symbols[day, event['Symbol']]['security_id']
                    notices.append({'exit_session': day, 'security_id': issue, 'line': line, **event})
    first, last = min(dates), max(dates)
    return {
        'url': HALT_URL, 'sha256': HALT_SHA256, 'bytes': path.stat().st_size,
        'first_halt_date': first, 'last_halt_date': last, **counts,
        'exit_keys_within_file_date_range': sum(first <= day <= last for day, _ in gaps),
        'exit_keys_with_ticker_within_file_date_range': sum(first <= day <= last for day, _ in symbols),
        'same_day_or_dated_interval_notices': notices,
    }


def exact_window_gaps(windows, observed):
    counts, shortages = [], {}
    for window in windows:
        layer = window['layers']['continuity_and_cash']
        if not layer['entry_support_complete']:
            continue
        keys = window['continuity_and_cash_gap_keys']
        statuses = set(map(tuple, keys[STATUS_GAP]))
        rights = keys[RIGHT_GAP]
        if len(statuses) != layer['counts'][STATUS_GAP] or len(rights) != layer['counts'][RIGHT_GAP]:
            raise ValueError('Per-window keys and audit counts disagree')
        remaining = statuses - observed
        origin = window['origin']
        counts.append({'origin': origin, 'terminal': window['terminal'],
                       'strict_status_gaps': len(statuses),
                       'observed_positive_volume_on_those_keys': len(statuses & observed),
                       'status_gaps_even_if_volumes_prove_status': len(remaining),
                       'unresolved_holding_rights': len(rights)})
        shortages[origin] = {'strict_status_gap_keys': sorted(statuses),
                             'status_gap_keys_even_if_volumes_prove_status': sorted(remaining),
                             'unresolved_holding_right_keys': rights}
    return counts, shortages


def early_crosses(selected, reports, ranges, prior):
    rows, unknown = [], []
    for (day, symbol), signal in sorted(selected.items()):
        issue = signal['security_id']
        cross = reports[day].get(symbol)
        if (day, issue) in prior or not cross or cross[1] != 'Q' or cross[2] <= 0:
            continue
        interval = ranges.get((symbol, issue))
        if interval is None or not interval[0] < day < interval[1]:
            unknown.append((day, issue))
            continue
        before, after, source = interval
        rows.append({'date': day, 'security_id': issue, 'symbol': symbol, 'prior_signal': signal['signal_date'],
                     'listed_identity_before': before, 'listed_identity_after': after,
                     'listed_identity_source': source, 'crossstats_line': cross[0],
                     'listing_market': cross[1], 'closing_cross_shares': cross[2]})
    return rows, unknown


def audit(wrds, raw_13f, raw_crossstats, raw_halts, raw_listed, raw_early):
    run, hsic = bridge.run, bridge.hsic
    broad_path = HERE / 'broad_bridge.json'
    early = json.loads(broad_path.read_text())
    if run.digest(wrds) != early['input_wrds_sha256']:
        raise ValueError('Frozen WRDS input hash differs')

    protocol, inputs = hsic.coverage_inputs()
    inputs['split_terms'] += (hsic.TERMS,)
    snapshot = hsic.COVERAGE.run(hsic.ROOT, protocol, **inputs, window_gap_kinds=(STATUS_GAP, RIGHT_GAP))
    gaps = set(map(tuple, snapshot['missing_off_roster_trade_states']))
    late = {key for key in gaps if key[0] > run.END}
    if len(gaps) != early['unresolved_statuses'] or len(gaps - late) != early['study_date_range_statuses']:
        raise ValueError('S09 frozen population changed')
    selected = bridge.last_known_symbols(late)
    mapped, _ = run.dated_permnos(selected, wrds)
    successors = dated_successors(late, selected)
    filings = {run.END: bridge.REPORTS[run.END], **{day: (entry, None) for day, entry in QUARTERS.items()}}
    cusips = {issue.removeprefix('CUSIP.') for _, issue in late}
    positions, sec = bridge.read_brackets(raw_13f, cusips, filings, dict.fromkeys(QUARTERS, 'infotable.xml'))
    confirmed = bridge.bracketed_matches(mapped, positions)
    confirmed_successors = bridge.bracketed_matches(successors, positions)
    portfolios, xel_range = nonmember_identity.read_sources(raw_listed)
    listed = nonmember_identity.match(selected, mapped, portfolios, xel_range)
    confirmed_listed = bridge.bracketed_matches(listed, positions)

    targets = {day for day, _ in late}
    all_dates = {day for day, _ in gaps}
    receipts = json.loads(bridge.NASDAQ_MANIFEST.read_text())
    if {r['date'] for r in receipts} != all_dates or len(receipts) != len(all_dates):
        raise ValueError('Nasdaq receipt missing or duplicated for an exit session')
    crosses, _ = bridge.reports_from_raw(raw_crossstats, receipts)
    rows = []
    for row in sorted((*confirmed.values(), *confirmed_successors.values(), *confirmed_listed.values()),
                      key=lambda item: (item['date'], item['symbol'])):
        day, symbol = row['date'], row['symbol']
        cross = crosses[day].get(symbol)
        if cross and cross[1] == 'Q' and cross[2] > 0:
            prior_signal = selected[day, symbol]['signal_date'] if (day, symbol) in selected else None
            rows.append({**row, 'prior_signal': prior_signal, 'crossstats_line': cross[0],
                         'listing_market': cross[1], 'closing_cross_shares': cross[2]})

    narrow_path = bridge.NASDAQ_MANIFEST.with_name('exit_volume.csv')
    with narrow_path.open(newline='') as stream:
        narrow = {(r['date'], r['security_id']): int(r['closing_cross_shares']) for r in csv.DictReader(stream)
                  if r['listing_market'] == 'Q'}
    positive = {(row['date'], row['security_id']): row['closing_cross_shares'] for row in rows}
    if len(positive) != len(rows) or any(positive[key] != narrow[key] for key in positive.keys() & narrow.keys()):
        raise ValueError('Duplicate issue or differing volume on a previously matched CrossStats row')
    early_positive = {(r['date'], r['security_id']) for r in early['rows']
                      if r['author_auction_shares'] or r['nasdaq_crossstats_shares']}
    prior = early_positive | narrow.keys() | positive.keys()
    early_selected = bridge.last_known_symbols(gaps - late)
    early_ranges = nonmember_identity.read_early_ranges(raw_early, xel_range)
    early_rows, early_unknown = early_crosses(early_selected, crosses, early_ranges, prior)
    observed = prior | {(row['date'], row['security_id']) for row in early_rows}
    if not observed <= gaps:
        raise ValueError('Observed volume outside the frozen S09 gap population')
    bounds = bridge.exits.state_gap_lower_bounds(snapshot['windows'], observed)
    by_window, shortages = exact_window_gaps(snapshot['windows'], observed)
    if bounds.keys() != shortages.keys() or any(
            row['status_gaps_even_if_volumes_prove_status'] < bounds[row['origin']] for row in by_window):
        raise ValueError('Exact gap counts disagree with relaxed lower bounds')
    strict_first = min(by_window, key=lambda r: (r['strict_status_gaps'], r['origin']))
    conditional_first = min(by_window, key=lambda r: (r['status_gaps_even_if_volumes_prove_status'], r['origin']))
    return {
        'scope': 'retrospective_exchange_observations_no_trading_state_or_fills_updated',
        'source_13f': sec,
        'reference_sha256': {path.relative_to(hsic.ROOT).as_posix(): run.digest(path) for path in
                             (bridge.ADMISSIONS, broad_path, narrow_path, bridge.NASDAQ_MANIFEST,
                              nonmember_identity.SOURCES, nonmember_identity.EARLY_SOURCES, *SUCCESSIONS)},
        'wrds_sha256': run.digest(wrds),
        'additional_early_nasdaq_matches': len(early_rows),
        'early_nasdaq_q_keys_without_identity_bridge': early_unknown,
        'unresolved_statuses': len(gaps), 'later_unresolved_statuses': len(late), 'later_dates': len(targets),
        'prior_signal_matches': len(selected), 'dated_wrds_matches': len(mapped),
        'bracketed_13f_wrds_matches': len(confirmed), 'successor_symbol_matches': len(successors),
        'bracketed_13f_successor_matches': len(confirmed_successors),
        'bracketed_13f_matches_without_wrds': len(confirmed_listed),
        'positive_later_nasdaq_matches': len(positive),
        'positive_later_nasdaq_matches_from_successions': sum('succession_source' in r for r in rows),
        'positive_later_nasdaq_matches_without_wrds': sum('listed_identity_source' in r for r in rows),
        'prior_narrow_later_nasdaq_matches': len({key for key in narrow if key in late}),
        'shared_later_narrow_matches': len(positive.keys() & narrow.keys()),
        'unique_positive_volume_keys_all_years': len(observed),
        'remaining_if_all_positive_volumes_resolve_status': len(gaps - observed),
        'min_remaining_in_entry_supported_windows': conditional_first['status_gaps_even_if_volumes_prove_status'],
        'min_relaxed_date_only_remaining': min(bounds.values()), 'entry_supported_windows': len(by_window),
        'entry_supported_gap_counts_by_window': by_window,
        'fewest_strict_status_gaps_window': {**strict_first, **shortages[strict_first['origin']]},
        'fewest_conditional_status_gaps_window': {**conditional_first, **shortages[conditional_first['origin']]},
        'strict_policy_windows': snapshot['counts_by_layers']['continuity_and_cash'][
            'conservative_inventory_support_complete'],
        'nyse_halt_archive': halt_overlap(raw_halts, late, {**selected, **successors}),
        'status_or_fills_added': 0, 'rows': rows, 'additional_early_rows': early_rows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('wrds', 'raw-13f', 'raw-crossstats', 'raw-halts', 'raw-listed', 'raw-early'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--write', action='store_true')
    args = parser.parse_args()
    data = audit(args.wrds, args.raw_13f, args.raw_crossstats, args.raw_halts, args.raw_listed, args.raw_early)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'late_crossstats.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('Later CrossStats and NYSE halt audit differs')
    else:
        output.write_text(payload)
    print({key: data[key] for key in ('unresolved_statuses', 'positive_later_nasdaq_matches',
                                      'unique_positive_volume_keys_all_years', 'strict_policy_windows')})


if __name__ == '__main__':
    main()
