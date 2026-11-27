"""Встречная сверка выплат в датированном составе S01."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import defaultdict
import csv
from hashlib import sha256
from fractions import Fraction
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_dividend_basis import audit as basis


def bzx_distribution(pages, day, symbol):
    name = f"bzx_equities_distribution_rpt_{day.replace('-', '')}.txt"
    payload = (pages / name).read_bytes()
    header, *lines = payload.decode('utf-8-sig').splitlines()
    rows = list(csv.DictReader(lines, delimiter='|'))
    assert header == f'Environment=PROD|Report Date={day}|Record Count={len(lines) + 1}'
    assert len(lines) == len(rows) + 1
    row, = (row for row in rows if row['Symbol'] == symbol and row['Ex-Date'] == day
            and row['Corporate Action Type'] == 'Cash Dividend')
    assert row['Currency'] == 'USD' and row['Issue Type'] == 'Primary Equity'
    assert row['Corporate Action Status'] == 'Unchanged' and not row['Cancellation Reason']
    return row, f'ftp://ftp.batstrading.com/bzx-equities/distribution/{name}', sha256(payload).hexdigest()


def audit(pages, bzx_pages):
    _, months, rosters = source.panel.monthly_paths.frozen_rosters(basis.ROOT)
    schedules, _ = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(basis.ROOT, months, rosters)
    _, assignments, _ = source.dated_assignments(basis.ROOT, rosters, schedules)
    yahoo_flags, _ = basis.dividend_keys()
    secondary = basis.secondary_terms(pages)
    dates_with_terms = {symbol: terms for symbol, terms in secondary.items() if terms}
    located = defaultdict(set)
    pre_signal_symbols_with_history = set()
    for (signal, day), issues in assignments.items():
        eligible = groups[signal]['pre_signal']
        for issue, (symbol, _) in issues.items():
            if issue not in eligible or symbol not in dates_with_terms:
                continue
            pre_signal_symbols_with_history.add(symbol)
            key = issue, day
            if day in dates_with_terms[symbol] and key not in yahoo_flags:
                located[key].add((signal, symbol))

    issuer = {(row['security_id'], row['stockanalysis_ex_date']): row
              for row in basis.csv_rows(basis.HERE / 'unflagged_issuer_terms.csv')}
    if located.keys() != issuer.keys():
        raise ValueError(f'Выплаты для проверки у эмитента: {sorted(located.keys() ^ issuer.keys())}')
    archives, receipts = basis.vendor_archives({
        row['archive_ticker']: {row['archive_ticker']} for row in issuer.values()
    })
    settlement, _, _ = basis.settlement_calendar()
    due = [row['candidate_settlement_date'] for row in settlement]
    rows = []
    for (issue, day), connections in sorted(located.items()):
        terms = issuer[issue, day]
        symbol, ticker = terms['symbol'], terms['archive_ticker']
        dividends, splits = archives[ticker]
        assert day not in dividends and day not in splits
        record, pay, amount = terms['issuer_record_date'], terms['scheduled_pay_date'], terms['issuer_gross_usd']
        assert dates_with_terms[symbol][day] == {(record, pay, Fraction(amount))}
        primary, bzx_url, bzx_sha = bzx_distribution(bzx_pages, day, symbol)
        assert primary['Issue Name'] == terms['issuer_name']
        assert primary['CUSIP'] in ('', issue.removeprefix('CUSIP.'))
        assert (primary['Record Date'], primary['Payment Date'], Fraction(primary['Cash Amount'])) == (
            record, pay, Fraction(amount))
        assert due[0] <= record < due[-1]
        standard_ex = settlement[bisect_right(due, record)]['trade_date']
        for signal, route in sorted(connections):
            assert route == symbol
            sessions = schedules[signal]
            rows.append({
                **terms,
                'signal': signal,
                'edge': 'entry' if day == sessions[0] else 'exit' if day == sessions[-1] else 'inside',
                'standard_ex_date_by_settlement': standard_ex,
                'bzx_ex_date': primary['Ex-Date'],
                'bzx_action_id': primary['Corporate Action ID'],
                'bzx_report_url': bzx_url,
                'bzx_report_sha256': bzx_sha,
                'yahoo_archive_sha256': receipts[ticker]['sha256'],
            })
    return rows, {
        'signals': len(months),
        'secondary_symbols_with_dividend_rows': len(dates_with_terms),
        'dated_pre_signal_symbols_with_dividend_rows': len(pre_signal_symbols_with_history),
        'unique_dividend_issue_dates_missing_from_yahoo_archive': len(located),
        'verified_account_credit_rows': 0,
        'portfolio_outcomes_read': False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--pages', required=True, type=Path)
    parser.add_argument('--bzx-pages', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, summary = audit(args.pages, args.bzx_pages)
    for name, value in {
        'unflagged_cash_terms.csv': basis.csv_text(rows),
        'unflagged_evidence.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
    }.items():
        path = basis.HERE / name
        if args.check:
            if path.read_bytes() != value.encode():
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_bytes(value.encode())
    print(summary)


if __name__ == '__main__':
    main()
