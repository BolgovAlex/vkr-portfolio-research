"""Сверка совершенных сделок закрытия NYSE с датированным составом и отметкой CTA."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha1, sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())


def file_digest(path):
    digest = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def check_file(path, size, digest):
    assert path.stat().st_size == size
    assert file_digest(path) == digest


def scan_corrections(raw):
    by_day = {}
    for day, fingerprint in PLAN['cta_correction_files'].items():
        path = raw / f"CTA.Summary.CXE.{day.replace('-', '')}.csv"
        check_file(path, fingerprint['bytes'], fingerprint['sha256'])
        with path.open(newline='', encoding='ascii') as stream:
            next(stream)  # Дата выгрузки перед заголовком CSV
            *rows, trailer = csv.DictReader(stream)
        assert trailer['Msg Cat/Type'] == f'total {len(rows)}'
        closing = sum(any(flag in row['saleCondition'] + row['origSaleCondition'] for flag in ('6', 'M', '9'))
                      for row in rows)
        by_day[day] = {'published_rows': len(rows), 'closing_condition_rows': closing}
    return by_day


def roster(root):
    import pandas as pd

    path = root / 'research/data_foundation/s02/admissions.parquet'
    assert file_digest(path) == PLAN['s02_sha256']
    fields = ['signal_date', 'signal_at_utc', 'ticker', 'security_id', 'ticker_known_at_utc', 'cusip_known_at_utc']
    rows = pd.read_parquet(path, columns=fields)
    rows = rows.loc[pd.to_datetime(rows.signal_date).eq(PLAN['signal'])]
    assert not rows.duplicated('security_id').any()
    known = rows.loc[rows.ticker.notna() & rows.ticker.ne('') & ~rows.ticker.duplicated(keep=False)]
    assert known.ticker_known_at_utc.le(known.signal_at_utc).all()
    assert known.cusip_known_at_utc.le(known.signal_at_utc).all()
    identifiers = dict(zip(known.ticker, known.security_id))
    case = PLAN['cash_posting_fixture']
    assert identifiers[case['ticker']] == case['security_id']
    return len(rows), identifiers


def scan_trades(path, tickers):
    counts, close_flags, official_flags = Counter(), Counter(), Counter()
    quotes, official = defaultdict(dict), set()
    listings, status_updates = defaultdict(set), defaultdict(list)
    with gzip.open(path, 'rt', encoding='ascii', newline='') as stream:
        for line in stream:
            fields = line.rstrip('\r\n').split(',')
            kind = fields[0]
            counts[kind] += 1
            if kind == '3':
                if fields[2] in tickers:
                    listings[fields[2]].add((fields[3], fields[5]))
                continue
            if kind == '34':
                symbol = fields[3]
                if symbol in tickers:
                    code, condition = fields[5:7]
                    if code in ('4', '5', '6'):
                        status_updates[symbol].append((fields[2], int(fields[4]), code != '5'))
                    elif code in ('P', 'B', 'E', 'O', 'L', 'X'):
                        halted = condition != '~' if condition else None
                        status_updates[symbol].append((fields[2], int(fields[4]), halted))
                continue
            if kind in ('221', '222'):
                raise ValueError('В файле есть отмена или исправление, требуется отдельная сверка')
            if kind != '220' or len(fields) != 12:
                raise ValueError(f'Неизвестная строка формата TAQ Trades {kind}')
            close, marked = fields[9] == '6', fields[11] == 'M'
            if not (close or marked):
                continue
            _, _, source_time, symbol, symbol_seq, trade_id, value, size, *_ = fields
            price, quantity = Decimal(value), int(size)
            if close:
                close_flags['records'] += 1
                close_flags['positive'] += price > 0 and quantity > 0
            if marked:
                official_flags['records'] += 1
                official_flags['zero_quantity'] += quantity == 0
            if symbol not in tickers:
                continue
            if close and price > 0 and quantity > 0:
                assert trade_id not in quotes[symbol]
                quotes[symbol][trade_id] = (source_time, int(symbol_seq), price, quantity)
            if marked and price > 0:
                official.add(symbol)
    return counts, close_flags, official_flags, quotes, official, listings, status_updates


def match_day(root, raw, day, identifiers, conditional):
    from tools.data_foundation import sources_cta_summary as cta

    source_parser = root / 'tools/data_foundation/sources_cta_summary.py'
    assert source_parser.resolve() == Path(cta.__file__).resolve()
    code = source_parser.read_bytes()
    assert sha1(f'blob {len(code)}\0'.encode() + code).hexdigest() == PLAN['cta_parser_git_blob']
    compact = day.replace('-', '')
    paths = {'trades': raw / f'EQY_US_TAQ_NYSE_TRADES_{compact}.gz',
             'cta': raw / f'CTA.Summary.EODSUM.{compact}.csv'}
    inputs = PLAN['days'][day]
    for label, path in paths.items():
        check_file(path, inputs[f'{label}_bytes'], inputs[f'{label}_sha256'])
    records, closing, official_rows, prints, official, listings, updates = scan_trades(paths['trades'], identifiers)
    marks, _, _, _ = cta.parse_summary(paths['cta'].read_bytes(), set(identifiers), date.fromisoformat(day))
    venue = {row['source_symbol']: row for row in marks
             if row['cta_primary_listing_market'] == PLAN['cta_decoded_primary_venue']
             and row['cta_primary_close_usd'] is not None}
    printed = prints.keys() & venue.keys()
    agreed = {}
    price_disagreement = unresolved_halt = missing_status = listing_disagreement = 0
    for symbol in sorted(printed):
        if listings[symbol] != {('1', 'N')}:
            listing_disagreement += 1
            continue
        observed = sorted(prints[symbol].values())
        prices = {row[2] for row in observed}
        if prices != {Decimal(str(venue[symbol]['cta_primary_close_usd']))}:
            price_disagreement += 1
            continue
        before_print = [max((row for row in updates[symbol] if row[:2] <= trade[:2]), default=None)
                        for trade in observed]
        if any(latest is None or latest[-1] is None for latest in before_print):
            missing_status += 1
            continue
        if any(latest[-1] for latest in before_print):
            unresolved_halt += 1
            continue
        agreed[symbol] = {'security_id': identifiers[symbol], 'price_usd': str(observed[0][2]),
                          'closing_prints': len(observed), 'closing_volume': sum(row[3] for row in observed),
                          'first_source_time': observed[0][0], 'last_source_time': observed[-1][0],
                          'cta_primary_close_usd': str(venue[symbol]['cta_primary_close_usd']),
                          'cta_primary_source_line': venue[symbol]['cta_primary_source_line'],
                          'latest_status_time_before_first_print': before_print[0][0],
                          'nyse_primary_listing_directory_match': True}
    case = agreed.get(PLAN['cash_posting_fixture']['ticker'])
    return {'inputs': inputs, 'trade_feed_message_counts': dict(sorted(records.items())),
            'whole_feed_closing_flags': dict(closing), 'whole_feed_official_close_flags': dict(official_rows),
            's02_fresh_nyse_primary_marks': len(venue), 's02_marks_with_closing_trade': len(printed),
            's02_nyse_official_m_with_no_closing_trade': len((official & venue.keys()) - prints.keys()),
            's02_nyse_listing_disagreements': listing_disagreement,
            's02_nyse_close_price_disagreements': price_disagreement,
            's02_nyse_closing_trades_without_known_status': missing_status,
            's02_nyse_observed_unresolved_halts': unresolved_halt,
            's02_joined_unchanged_market_closes': len(agreed),
            'conditional_candidates_with_market_close': len(agreed.keys() & conditional),
            'fixture_market_print': case}, set(agreed)


def audit(root, raw):
    from tools.data_foundation.m02_reserved_roster import coverage
    from tools.stage_close.s03 import ROOT

    assert root.resolve() == ROOT.resolve()
    freeze = root / 'research/completion/m06_freeze/protocol.json'
    assert file_digest(freeze) == PLAN['s01_protocol_sha256']
    reserved = json.loads(freeze.read_text())['reserved']
    calendar = root / 'research/completion/m06_reserved_release_review/by_month.csv'
    assert file_digest(calendar) == PLAN['s01_calendar_sha256']
    with calendar.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == reserved['scheduled_signals']
    day, = [row for row in rows if row['signal_date'] == PLAN['signal']]
    assert day['scheduled_trade_date'] == PLAN['scheduled_execution']
    assert day['settlement_date'] == PLAN['settlement']
    assert day['first_open_with_sale_proceeds'] == PLAN['first_spendable_open']
    assert reserved['execution_fee_bps_per_side'] == PLAN['cash_posting_fixture']['commission_bps']
    total, identifiers = roster(root)
    assert total == int(day['dated_s02_issues'])
    conditional_roster = coverage(PLAN['signal'])
    assert conditional_roster.ticker.to_dict() == {key: ticker for ticker, key in identifiers.items()}
    conditional = set(conditional_roster.loc[conditional_roster.joint_candidate, 'ticker'])
    assert len(conditional) == int(day['conditional_cfo_and_next_mark'])
    corrections = scan_corrections(raw)
    assert all(not row['closing_condition_rows'] for row in corrections.values())
    days, eligible = {}, []
    for mark_day in PLAN['days']:
        days[mark_day], matching = match_day(root, raw, mark_day, identifiers, conditional)
        eligible.append(matching)
    both_days = set.intersection(*eligible)
    return {'dated_issues': total, 'unique_literal_tickers': len(identifiers), 'days': days,
            's02_joined_on_both_dates': len(both_days),
            'conditional_cfo_and_next_mark': len(conditional),
            'conditional_candidates_joined_on_both_dates': len(both_days & conditional),
            'cta_correction_files': corrections,
            'admission': reserved['admission'], 'candidate': reserved['selected_candidate'],
            'scheduled_months': len(rows),
            'published_strict_months': sum(int(row['strict_execution_cash_paths']) > 0 for row in rows),
            'hypothesis_status': reserved['hypothesis_status']}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.root, args.raw)
    if args.check and result != json.loads((HERE / 'evidence.json').read_text()):
        raise SystemExit('Квитанция не совпала')
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
