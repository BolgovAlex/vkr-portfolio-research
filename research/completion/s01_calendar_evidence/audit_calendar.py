"""Сверка первичных дневных цен на границах всех строк S01."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
from hashlib import sha1, sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())


def read_frozen(root):
    keys = {
        'frozen_m06_sha256': 'research/completion/m06_freeze/protocol.json',
        'monthly_register_sha256': 'research/completion/m06_reserved_release_review/by_month.csv',
        'dated_universe_sha256': 'research/data_foundation/s02/admissions.parquet',
    }
    paths = {key: root / name for key, name in keys.items()}
    for key, path in paths.items():
        assert sha256(path.read_bytes()).hexdigest() == PLAN[key], path
    parser = Path(parse_summary.__code__.co_filename)
    assert parser.resolve() == (root / 'tools/data_foundation/sources_cta_summary.py').resolve()
    data = parser.read_bytes()
    assert sha1(f'blob {len(data)}\0'.encode() + data).hexdigest() == PLAN['cta_parser_git_blob']
    reserved = json.loads(paths['frozen_m06_sha256'].read_text())['reserved']
    with paths['monthly_register_sha256'].open(newline='') as stream:
        monthly = list(csv.DictReader(stream))
    dates = [row['signal_date'] for row in monthly]
    assert len(dates) == len(set(dates)) == reserved['scheduled_signals']
    assert dates == sorted(dates)
    assert [dates[0], dates[-1]] == [reserved['first_scheduled_signal'], reserved['last_scheduled_signal']]

    s02 = pd.read_parquet(paths['dated_universe_sha256'],
                          columns=['signal_date', 'signal_at_utc', 'security_id', 'ticker',
                                   'ticker_known_at_utc', 'cusip_known_at_utc'])
    dated = s02.assign(signal_date=s02.signal_date.astype(str))
    dated = dated.loc[dated.signal_date.isin(dates)]
    assert not dated.duplicated(['signal_date', 'security_id']).any()
    assert dated.ticker_known_at_utc.le(dated.signal_at_utc).all()
    assert dated.cusip_known_at_utc.le(dated.signal_at_utc).all()
    roster = {}
    for row in monthly:
        key = row['signal_date']
        group = dated.loc[dated.signal_date.eq(key)]
        assert len(group) == int(row['dated_s02_issues'])
        exact = group.ticker.dropna()
        roster[key] = set(exact.loc[exact.ne('') & ~exact.duplicated(keep=False)])
    return reserved, monthly, roster


def read_cta(raw, targets):
    quotes, evidence = {}, {}
    for day, symbols in sorted(targets.items()):
        compact = day.replace('-', '')
        path = raw / f'CTA.Summary.EODSUM.{compact}.csv'
        if not path.is_file():
            continue
        body = path.read_bytes()
        source = {'file': path.name, 'bytes': len(body), 'sha256': sha256(body).hexdigest()}
        receipt = raw / f'{day}.json'
        if receipt.is_file():
            assert source == json.loads(receipt.read_text()), day
        rows, _, retained, schema = parse_summary(body, symbols, date.fromisoformat(day))
        assert len(rows) == len(symbols) and {row['source_symbol'] for row in rows} == symbols
        quotes[day] = {row['source_symbol']: row['cta_primary_listing_market'] for row in rows
                       if row['cta_primary_close_usd'] is not None and row['cta_primary_listing_market']}
        evidence[day] = source | {'schema': schema, 'matched_messages': retained}
    return quotes, evidence


def audit(root, raw):
    reserved, monthly, rosters = read_frozen(root)
    opens = [row['scheduled_trade_date'] for row in monthly]
    terminal = PLAN['proposed_terminal_mark']
    boundaries = opens + [terminal]
    assert boundaries == sorted(set(boundaries))
    tail = PLAN['terminal_check_sessions']
    assert tail == sorted(set(tail)) and tail[0] == opens[-1] and tail[-1] == terminal
    targets = defaultdict(set)
    for row, entry, end in zip(monthly, boundaries[:-1], boundaries[1:], strict=True):
        symbols = rosters[row['signal_date']]
        targets[entry].update(symbols)
        targets[end].update(symbols)
    last_symbols = rosters[monthly[-1]['signal_date']]
    for day in tail:
        targets[day].update(last_symbols)
    quotes, receipts = read_cta(raw, targets)

    rows = []
    for month, entry, end in zip(monthly, boundaries[:-1], boundaries[1:], strict=True):
        symbols = rosters[month['signal_date']]
        opening = quotes[entry].keys() & symbols if entry in quotes else None
        closing = quotes[end].keys() & symbols if end in quotes else None
        common = opening & closing if opening is not None and closing is not None else None
        rows.append({
            'signal': month['signal_date'], 'opening': entry, 'ending_mark': end,
            'ending_rule': 'proposed_terminal' if end == terminal else 'next_scheduled_close',
            'dated_issues': int(month['dated_s02_issues']), 'unique_literal_tickers': len(symbols),
            'frozen_conditional_signal_width': int(month['conditional_nominal_signal_and_253_closes']),
            'frozen_conditional_width_with_cfo': int(month['conditional_cfo_and_nominal_signal']),
            'cta_primary_at_opening': len(opening) if opening is not None else None,
            'cta_primary_at_end_for_opening_roster': len(closing) if closing is not None else None,
            'cta_primary_both_dates_same_venue': sum(quotes[entry][symbol] == quotes[end][symbol] for symbol in common)
            if common is not None else None,
            'published_strict_paths': int(month['strict_execution_cash_paths']),
        })
    same_venue = None
    if set(tail) <= quotes.keys():
        answer = set.intersection(*(quotes[day].keys() & last_symbols for day in tail))
        same_venue = {symbol for symbol in answer if len({quotes[day][symbol] for day in tail}) == 1}
    ending = rows[-1]
    paired = [row['cta_primary_both_dates_same_venue'] for row in rows
              if row['cta_primary_both_dates_same_venue'] is not None]
    evidence = {
        'scheduled_signals': reserved['scheduled_signals'],
        'calendar_boundaries': len(boundaries),
        'calendar_boundary_sources_read': sum(day in quotes for day in boundaries),
        'intervals_with_both_cta_files_read': len(paired),
        'both_date_primary_mark_range': [min(paired), max(paired)] if paired else None,
        'intervals_with_at_least_200_two_marks': sum(n >= reserved['minimum_primary_width'] for n in paired),
        'terminal_observed_at_opening': ending['cta_primary_at_opening'],
        'terminal_observed_on_proposed_end': ending['cta_primary_at_end_for_opening_roster'],
        'terminal_coverage_dates_required': len(tail),
        'terminal_coverage_dates_read': sum(day in quotes for day in tail),
        'terminal_tickers_with_same_primary_venue_and_all_marks': len(same_venue) if same_venue is not None else None,
        'terminal_tickers_with_complete_marks_by_primary_venue':
            dict(sorted(Counter(quotes[tail[0]][symbol] for symbol in same_venue).items()))
            if same_venue is not None else None,
        'strict_months_in_frozen_release': sum(row['published_strict_paths'] > 0 for row in rows),
        'frozen_gate': {key: reserved[key] for key in ('minimum_common_completed_months', 'minimum_primary_width',
            'fallback_width', 'execution_fee_bps_per_side', 'admission', 'selected_candidate', 'hypothesis_status')},
        'missing_cta_files': sorted(set(targets) - quotes.keys()),
        'raw_cta_receipts': receipts,
    }
    out = StringIO(newline='')
    writer = csv.DictWriter(out, rows[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue(), json.dumps(evidence, ensure_ascii=False, indent=2) + '\n'


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--out', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, value in zip(('calendar.csv', 'evidence.json'), audit(args.root, args.raw), strict=True):
        path = args.out / name
        if args.check:
            assert path.read_text() == value, name
        else:
            path.write_text(value, encoding='utf-8')


if __name__ == '__main__':
    main()
