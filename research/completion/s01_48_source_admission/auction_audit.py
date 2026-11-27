"""Проверка совершенных сделок закрытия в биржевых образцах NYSE."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from research.completion.s01_48_source_admission.audit import (
    COMPLETION, HERE, dated_assignments, groups_for_signals, schedules_from_calendar,
)
from research.completion.s01_close_trade_probe.audit_trades import file_digest, scan_trades
from research.completion.s01_primary_price_panel import audit as panel


def sources_by_session():
    evidence = json.loads((HERE / 'exchange_index_evidence.json').read_text())
    result = {}
    for page in evidence['nyse_subdirectories']:
        for match in page['matches'] or []:
            name, compact = match['file'], match['date']
            if name not in (f'EQY_US_TAQ_NYSE_TRADES_{compact}.gz', f'EQY_US_TAQ_NYSE_4_TRADES_{compact}.gz'):
                continue
            day = f'{compact[:4]}-{compact[4:6]}-{compact[6:]}'
            assert day not in result
            result[day] = (name, page['index'] + name)
    return result


def match_market_prints(path, marks, trade_to_cta):
    counts, flags, closing_marks, prints, _, listings, statuses = scan_trades(path, trade_to_cta.keys())
    rows = {}
    for symbol in sorted(prints):
        cta_symbol = trade_to_cta[symbol]
        venue, close_price = marks.get(cta_symbol, (None, None))
        if venue != 'NYSE' or listings[symbol] != {('1', 'N')}:
            continue
        trades = sorted(prints[symbol].items(), key=lambda pair: pair[1][:2])
        if {trade[1][2] for trade in trades} != {Decimal(str(close_price))}:
            continue
        last_statuses = [max((item for item in statuses[symbol] if item[:2] <= detail[:2]), default=None)
                         for _, detail in trades]
        if any(status is None or status[-1] is not False for status in last_statuses):
            continue
        rows[cta_symbol] = {
            'nyse_trade_symbol': symbol, 'price_usd': str(trades[0][1][2]),
            'volume': sum(detail[3] for _, detail in trades),
            'market_trade_ids': '|'.join(trade_id for trade_id, _ in trades),
            'first_trade_time_et': trades[0][1][0], 'last_trade_time_et': trades[-1][1][0],
            'latest_status_before_first_trade_et': last_statuses[0][0],
        }
    return rows, {'record_types': dict(counts), 'positive_condition_6_records': flags['positive'],
                  'condition_m_zero_quantity': closing_marks['zero_quantity']}


def correction_audit(folder, sessions):
    sources, closing_changes = {}, []
    for day in sessions:
        path = folder / f"CTA.Summary.CXE.{day.replace('-', '')}.csv"
        counts = Counter()
        fields = ('Msg Cat/Type', 'ParticipandID', 'Symbol', 'TransTime', 'Prn', 'origPrn',
                  'saleCondition', 'origSaleCondition', 'lastTradePrice', 'origTradePrice',
                  'tradeVolume', 'origTradeVolume', 'primaryListingMarketPartiId')
        with path.open(newline='', encoding='ascii') as stream:
            banner = ' '.join(next(stream).split()).replace(' 0', ' ')
            expected = date.fromisoformat(day)
            assert f'{expected:%b} {expected.day} ' in banner and str(expected.year) in banner
            reader = csv.DictReader(stream)
            assert set(fields) <= set(reader.fieldnames)
            for row in reader:
                kind = row['Msg Cat/Type']
                if kind.startswith('total '):
                    assert kind == f'total {sum(counts.values())}' and next(reader, None) is None
                    break
                counts[kind] += 1
                assert kind in ('TradeCorrection', 'TradeCancelError')
                if any(row[field][1:2] == '6' for field in ('saleCondition', 'origSaleCondition')):
                    closing_changes.append({'session': day, **{field: row[field] for field in fields}})
            else:
                raise ValueError(f'Исходный файл не завершен: {path.name}')
        sources[day] = {'file': path.name, 'bytes': path.stat().st_size, 'sha256': file_digest(path),
                        'message_types': dict(counts)}
    return {'files': sources, 'closing_changes': closing_changes}


def chicago_identity_check(folder, groups, rosters, market_rows):
    session = '2025-04-01'
    path = folder / 'EQY_US_CHICAGO_SUM_CLOSE_20250401.txt'
    by_cusip = defaultdict(set)
    with path.open(newline='', encoding='ascii') as stream:
        for row in csv.reader(stream, delimiter='|'):
            assert len(row) == 14
            symbol, cusip = row[:2]
            by_cusip['CUSIP.' + cusip].add(symbol)
    rows = [row for row in market_rows if row['session'] == session]
    cohorts = {}
    for signal in sorted({row['signal'] for row in rows}):
        keys = groups[signal]['pre_signal']
        exact = {key for key in keys if by_cusip.get(key) == {rosters[signal][key]}}
        cohorts[signal] = {'pre_signal_issues': len(keys), 'exact_cusip_and_symbol': len(exact),
                           'market_prints_with_exact_cusip_and_symbol': sum(
                               row['security_id'] in exact for row in rows if row['signal'] == signal)}
    return {'session': session, 'file': path.name, 'bytes': path.stat().st_size, 'sha256': file_digest(path),
            'url': 'https://ftp.nyse.com/Historical%20Data%20Samples/TAQ%20CLOSING%20PRICES/' + path.name,
            'cohorts': cohorts}


def audit(root, trade_folder, cta_folder):
    monthly = panel.monthly_paths
    _, months, rosters = monthly.frozen_rosters(root)
    schedules, _ = schedules_from_calendar(months)
    groups = groups_for_signals(root, months, rosters)
    archive = panel.verify(root / COMPLETION / 's01_calendar_evidence/evidence.json', 'calendar_evidence')
    source = sources_by_session()
    routes = defaultdict(list)
    boundaries = {}
    for signal, sessions in schedules.items():
        boundaries[signal] = [day for day in (sessions[0], sessions[-1]) if day in source]
        for label, day in (('entry', sessions[0]), ('exit', sessions[-1])):
            if day in source:
                routes[day].append((signal, label))
    targets, lookups, _ = dated_assignments(root, rosters, boundaries)
    marks, cta_receipts = monthly.load_cta(cta_folder, targets, archive['raw_cta_receipts'])
    assert marks.keys() == source.keys()
    aliases = json.loads((HERE / 'cta_aliases.json').read_text())

    by_boundary, issues, receipts = [], [], {}
    for day, (name, url) in sorted(source.items()):
        path = trade_folder / name
        identities = defaultdict(set)
        for signal, _ in routes[day]:
            for security, (symbol, _) in lookups[signal, day].items():
                identities[symbol].add(security)
        cta_to_trade = {symbol: aliases.get(next(iter(ids)), {}).get('nyse_trade_symbol', symbol)
                        for symbol, ids in identities.items() if len(ids) == 1}
        trade_to_cta = {trade: symbol for symbol, trade in cta_to_trade.items()}
        assert len(trade_to_cta) == len(cta_to_trade)
        verified, counts = match_market_prints(path, marks[day], trade_to_cta)
        receipts[day] = {'file': name, 'url': url, 'bytes': path.stat().st_size, 'sha256': file_digest(path),
                         'cta': cta_receipts[day], **counts}
        for signal, label in routes[day]:
            pre_signal = groups[signal]['pre_signal']
            matched = []
            for security, (symbol, expected) in sorted(lookups[signal, day].items()):
                if security not in pre_signal or expected not in (None, 'NYSE') or symbol not in verified:
                    continue
                matched.append({'session': day, 'signal': signal, 'side_of_interval': label, 'security_id': security,
                                'cta_symbol': symbol, **verified[symbol]})
            issues.extend(matched)
            by_boundary.append({'session': day, 'signal': signal, 'side_of_interval': label,
                                'pre_signal_issues': len(pre_signal), 'confirmed_nyse_market_prints': len(matched)})
    return by_boundary, issues, receipts, chicago_identity_check(trade_folder, groups, rosters, issues)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--trades', type=Path, required=True)
    parser.add_argument('--cta', type=Path, required=True)
    parser.add_argument('--corrections', type=Path, required=True)
    parser.add_argument('--out', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    boundaries, issues, receipts, identity = audit(Path.cwd(), args.trades, args.cta)
    index = json.loads((HERE / 'exchange_index_evidence.json').read_text())
    sessions = [date(int(day[:4]), int(day[4:6]), int(day[6:])).isoformat() for day in index['boundary_dates']]
    corrections = correction_audit(args.corrections, sessions)
    outputs = {'trade_boundaries.csv': panel.monthly_paths.csv_text(boundaries),
               'trade_issue_rows.csv': panel.monthly_paths.csv_text(issues),
               'trade_receipts.json': json.dumps(receipts, ensure_ascii=False, indent=2) + '\n',
               'chicago_identity_receipt.json': json.dumps(identity, ensure_ascii=False, indent=2) + '\n',
               'correction_receipts.json': json.dumps(corrections, ensure_ascii=False, indent=2) + '\n'}
    for name, text in outputs.items():
        path = args.out / name
        if args.check:
            if path.read_text() != text:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(text)
    print(f'Торговых дат: {len(receipts)}, связей сигнал–граница: {len(boundaries)}, сверенных пар: {len(issues)}')


if __name__ == '__main__':
    main()
