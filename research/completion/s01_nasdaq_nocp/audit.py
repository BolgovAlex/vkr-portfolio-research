"""Сверка датированных котировок Nasdaq и права CMCSA на VSNT."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as reference
from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters
from research.completion.s01_reserved_recovery.audit_tapec import fetch, parse_prefix


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DATES = ('2025-11-28', '2025-12-08', '2025-12-09', '2025-12-10',
         '2025-12-11', '2025-12-12')
PARENT, CHILD = 'CMCSA', 'VSNT'
EX_SESSION = '2026-01-05'
LAST_SIGNAL = '2025-12-31'
PORTAL = 'https://api.nasdaq.com/api/company/{symbol}/historical-nocp?timeframe=y1'


def dated_issues(itch, schedules, lookups, groups):
    receipts = {}
    issues = []
    for session in DATES:
        code = date.fromisoformat(session).strftime('%m%d%y')
        if not (itch / f'{code}.json').is_file() or not (itch / f'{code}.gz.prefix').is_file():
            raise FileNotFoundError(f'Нет сохраненной квитанции или фрагмента ITCH за {session}')
        receipt, compressed = fetch(code, itch)
        types, directory, opening = parse_prefix(compressed)
        receipts[session] = {**receipt, 'message_counts': dict(types)}
        for signal, sessions in schedules.items():
            if session not in sessions:
                continue
            for security in sorted(groups[signal]['pre_signal']):
                symbol, market = lookups[signal, session].get(security, (None, None))
                issue = directory.get(symbol)
                if not issue or issue['category'] not in {'Q', 'G', 'S'} or issue['authenticity'] != 'P':
                    continue
                assert market in (None, 'NASDAQ'), (session, security, market)
                open_state = opening.get(issue['locate'], ('', ''))[1]
                issues.append({
                    'signal': signal, 'session': session, 'security_id': security, 'symbol': symbol,
                    'itch_market_category': issue['category'], 'itch_locate': issue['locate'],
                    'itch_opening_state': open_state,
                })
    return receipts, issues


def read_nocp(raw, symbol):
    body = (raw / f'{symbol}.json').read_bytes()
    reply = json.loads(body)
    doc = reply.get('data') or {}
    rows = (doc.get('nocp') or {}).get('nocpTable') or []
    prices = {}
    repeated, conflicting = set(), set()
    if rows:
        assert not reply['status']['bCodeMessage']
        assert doc['headers'] == {'date': 'Trade Date', 'price': 'Nasdaq Closing Price'}
    for row in rows:
        day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
        price = Decimal(row['price'].removeprefix('$').replace(',', ''))
        assert price.is_finite() and price > 0, (symbol, day)
        if day in prices:
            repeated.add(day)
            if prices[day] != price:
                conflicting.add(day)
        prices.setdefault(day, price)
    for day in conflicting:
        del prices[day]
    return prices, {
        'url': PORTAL.format(symbol=symbol), 'bytes': len(body), 'sha256': sha256(body).hexdigest(),
        'source_status': reply['status']['rCode'], 'source_message': reply['status']['bCodeMessage'],
        'raw_quote_rows': len(rows), 'unambiguous_quote_dates': len(prices),
        'repeated_date_keys': sorted(repeated), 'conflicting_date_keys': sorted(conflicting),
        'first': min(prices, default=None), 'last': max(prices, default=None),
    }


def comcast(sessions, nocp):
    assert sessions[0] == '2026-01-02' and sessions[1] == EX_SESSION and sessions[-1] == '2026-02-02'
    rows = []
    for session in sessions:
        parent = nocp[PARENT].get(session)
        assert parent is not None, session
        separated = session >= EX_SESSION
        child = nocp[CHILD].get(session) if separated else None
        assert not separated or child is not None, session
        shares = 1 if separated else 0
        known_mark = 25 * parent + (child if separated else Decimal(0))
        rows.append({
            'signal': LAST_SIGNAL, 'session': session, 'parent_cusip': '20030N101',
            'child_cusip': '925283103', 'parent_shares': 25,
            'parent_nocp_usd': parent, 'parent_market': 'ex_distribution' if separated else 'cum_distribution',
            'child_distribution_units_in_mark': shares, 'child_regular_nocp_usd': child,
            'bundle_mark_usd': known_mark,
        })
    return rows


def boundary_quotes(schedules, lookups, groups, dated, nocp):
    witnessed = {}
    for row in dated:
        key = row['security_id'], row['symbol']
        witnessed.setdefault(key, set()).add(row['session'])
    rows = []
    for signal in ('2025-11-28', LAST_SIGNAL):
        entry, exit = schedules[signal][0], schedules[signal][-1]
        for day, side in ((entry, 'entry'), (exit, 'exit')):
            for issue in sorted(groups[signal]['pre_signal']):
                symbol, venue = lookups[signal, day].get(issue, (None, None))
                witnesses = {d for d in witnessed.get((issue, symbol), ()) if d <= day}
                if witnesses and venue in (None, 'NASDAQ'):
                    rows.append({
                        'signal': signal, 'boundary': side, 'session': day,
                        'security_id': issue, 'symbol': symbol,
                        'prior_sample_dates_with_itch_listing': '|'.join(sorted(witnesses)),
                        'nasdaq_nocp_usd': nocp[symbol].get(day),
                    })
    return rows


def audit(raw):
    freeze, months, rosters = frozen_rosters(ROOT)
    schedules, _ = reference.schedules_from_calendar(months)
    groups = reference.groups_for_signals(ROOT, months, rosters)
    _, lookups, _ = reference.dated_assignments(ROOT, rosters, schedules)
    itch_receipts, issues = dated_issues(raw / 'itch', schedules, lookups, groups)
    symbols = sorted({row['symbol'] for row in issues} | {PARENT, CHILD, 'CMCSV', 'VSNTV', 'DD', 'Q'})
    nocp, receipts = {}, {}
    for symbol in symbols:
        nocp[symbol], receipts[symbol] = read_nocp(raw, symbol)
    priced = []
    for row in issues:
        price = nocp[row['symbol']].get(row['session'])
        priced.append({**row, 'nasdaq_nocp_usd': price})
    counts = Counter(row['session'] for row in priced)
    marks = Counter(row['session'] for row in priced if row['nasdaq_nocp_usd'] is not None)
    by_day = [{'session': day, 'dated_nasdaq_issues': counts[day], 'matched_nocp': marks[day]}
              for day in DATES]
    boundaries = boundary_quotes(schedules, lookups, groups, issues, nocp)

    assert 'CUSIP.20030N101' in groups[LAST_SIGNAL]['pre_signal']
    versant_path = comcast(schedules[LAST_SIGNAL], nocp)
    pre_regular_rows = sum(day < EX_SESSION for day in nocp[CHILD])
    evidence = {
        'dated_itch_sessions': len(itch_receipts), 'dated_issues': len(issues),
        'matched_nocp_rows': sum(marks.values()),
        'all_nocp_present_sessions': sum(row['matched_nocp'] == row['dated_nasdaq_issues'] for row in by_day),
        'dated_itch_rows_on_monthly_execution_boundary': sum(
            row['session'] in (schedules[row['signal']][0], schedules[row['signal']][-1]) for row in issues),
        'held_window_boundaries_with_nocp_scope': len({(row['signal'], row['boundary']) for row in boundaries}),
        'boundary_issue_rows_with_nocp': sum(row['nasdaq_nocp_usd'] is not None for row in boundaries),
        'boundary_issue_rows': len(boundaries),
        'unique_issue_dates_with_boundary_nocp': len({
            (row['security_id'], row['session']) for row in boundaries if row['nasdaq_nocp_usd'] is not None}),
        'cmcsa_versant_sessions': len(versant_path),
        'cmcsa_versant_ex_distribution_paired_marks': sum(
            row['child_regular_nocp_usd'] is not None for row in versant_path),
        'excluded_pre_regular_vsnt_rows': pre_regular_rows,
        'strict_months_in_frozen_release': sum(
            int(row['strict_execution_cash_paths']) >= freeze['minimum_primary_width'] for row in months.values()),
        'portfolio_outcomes_read': False, 'itch_receipts': itch_receipts, 'nocp_receipts': receipts,
    }
    return {
        'dated_nocp.csv': csv_text(priced), 'by_session.csv': csv_text(by_day),
        'boundary_nocp.csv': csv_text(boundaries),
        'cmcsa_versant.csv': csv_text(versant_path),
        'evidence.json': json.dumps(evidence, ensure_ascii=False, indent=2) + '\n',
    }, evidence


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outputs, evidence = audit(args.raw)
    for name, value in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != value:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(value)
    print({key: value for key, value in evidence.items() if not key.endswith('_receipts')})


if __name__ == '__main__':
    main()
