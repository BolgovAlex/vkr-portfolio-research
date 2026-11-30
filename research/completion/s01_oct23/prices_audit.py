"""Проверка номинальных дневных отметок октября 2023 по датированному S02."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import file_digest
import json
from math import isfinite
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo

import pandas as pd

from tools.data_foundation import m02_january_2022 as january
from tools.data_foundation import m02_reserved_quotes as quotes
from tools.data_foundation.m02_reserved_roster import archive_records, coverage
from tools.data_foundation.sources_cta_summary import parse_summary
from tools.stage_close.s03 import ROOT


SIGNAL = '2023-09-29'
ENTRY = '2023-10-02'
EXIT = '2023-11-01'
HERE = Path(__file__).resolve().parent
AUDIT = HERE / 'prices_evidence.json'


def sha256(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def daily_inputs(folder, sessions, symbols):
    tables, receipts = {}, {}
    known = json.loads(AUDIT.read_text())['cta_source_receipts']
    assert set(known) == set(sessions)
    for day in sessions:
        fingerprint = known[day]
        path = folder / f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
        assert (fingerprint['file'], fingerprint['day']) == (path.name, day)
        assert (path.stat().st_size, sha256(path)) == (fingerprint['bytes'], fingerprint['sha256'])
        rows, _, accepted_lines, schema = parse_summary(path.read_bytes(), symbols, date.fromisoformat(day))
        table = {row['source_symbol']: row for row in rows}
        assert len(table) == len(rows) == len(symbols)
        assert all(row['cta_primary_close_usd'] is None or
                   (row['cta_primary_close_usd'] > 0 and Decimal(row['cta_primary_volume']) > 0)
                   for row in rows)
        receipts[day] = {**fingerprint, 'schema': schema, 'source_lines_selected': accepted_lines}
        tables[day] = table
    return tables, receipts


def archive_marks(sessions, dated_roster, *, by_signature=False):
    """Только диагностические котировки поставщика и объявленные в снимке сплиты."""
    records = archive_records()
    decoded = {}
    for ticker, provider_ticker, expected_digest in dated_roster[
            ['ticker', 'provider_ticker', 'archive_sha256']].itertuples(index=False, name=None):
        record = records.get(ticker)
        if record is None or record['sha256'] != expected_digest:
            continue
        bars = quotes.read_archive(record, sessions[-1])
        if bars.symbol != provider_ticker:
            continue
        path = january.PRICES / 'raw' / PureWindowsPath(record['file']).name
        chart, = json.loads(path.read_bytes())['chart']['result']
        timezone = ZoneInfo(chart['meta']['exchangeTimezoneName'])

        def day(timestamp):
            return datetime.fromtimestamp(timestamp, tz=timezone).date().isoformat()

        raw, = chart['indicators']['quote']
        closes = dict(zip(map(day, chart['timestamp']), raw['close'], strict=True))
        factors = []
        for event in chart.get('events', {}).get('splits', {}).values():
            ratio = Decimal(str(event['numerator'])) / Decimal(str(event['denominator']))
            assert ratio.is_finite() and ratio > 0
            factors.append((day(event['date']), ratio))
        key = (ticker, provider_ticker, expected_digest) if by_signature else ticker
        decoded[key] = {}
        for session in sessions:
            value = closes.get(session)
            if value is None or not isfinite(value) or not bars.valid_bar.get(session, False):
                continue
            normalized = Decimal(str(value))
            multiplier = Decimal(1)
            for effective, ratio in factors:
                if session < effective:
                    multiplier *= ratio
            decoded[key][session] = (normalized, multiplier, normalized * multiplier)
    return decoded


def calculate(folder):
    calendar = pd.read_csv(january.CALENDAR, dtype={'date': str}).set_index('date', verify_integrity=True)
    assert calendar.index.is_monotonic_increasing
    sessions = calendar.loc[SIGNAL:EXIT].index.tolist()
    hold = sessions[1:]
    assert sessions[0] == SIGNAL and hold[0] == ENTRY and hold[-1] == EXIT and len(hold) == 23
    roster = coverage(SIGNAL).sort_index()
    assert len(roster) == 437 and roster.joint_candidate.sum() == 313
    assert not roster.ticker.duplicated().any()
    assert pd.to_datetime(roster.next_scheduled_session).eq(ENTRY).all()
    assert pd.to_datetime(roster.holder_exit_session).eq(EXIT).all()
    tables, receipts = daily_inputs(folder, sessions, set(roster.ticker))
    archives = archive_marks(sessions, roster)
    daily = {day: Counter() for day in sessions}
    issues, matrix = [], []
    for security_id, row in roster.iterrows():
        ticker = row.ticker
        market = tables[ENTRY][ticker]['cta_primary_listing_market']
        cta_count = archive_count = agreements = comparisons = 0
        fresh_at_entry = tables[ENTRY][ticker]['cta_primary_close_usd'] is not None
        for day in sessions:
            cta = tables[day][ticker]
            fresh_market = cta['cta_primary_listing_market']
            primary = cta['cta_primary_close_usd']
            secondary = archives.get(ticker, {}).get(day)
            certified = primary is not None and fresh_market == market and bool(market)
            if primary is not None:
                daily[day]['fresh_primary'] += 1
                daily[day][f'primary_{fresh_market}'] += 1
                daily[day]['conditional_fresh_primary'] += int(row.joint_candidate)
            if cta['cta_consolidated_close_usd'] is not None:
                daily[day]['fresh_consolidated'] += 1
            if secondary:
                daily[day]['archive_valid_bars'] += 1
            if day != SIGNAL:
                cta_count += certified
                archive_count += secondary is not None
                if certified and secondary:
                    given = Decimal(str(primary))
                    comparisons += 1
                    agreements += abs(secondary[-1] - given) / given <= Decimal('0.0005')
            matrix.append({'security_id': security_id, 'ticker': ticker, 'date': day,
                           'conditional_candidate': bool(row.joint_candidate), 'cta_primary_venue': fresh_market,
                           'cta_primary_fresh_close_usd': primary, 'cta_primary_source_line': cta['cta_primary_source_line'],
                           'vendor_quote_close': None if secondary is None else secondary[0],
                           'vendor_published_later_split_ratio_product': None if secondary is None else secondary[1],
                           'vendor_conditional_price_usd': None if secondary is None else secondary[-1]})
        issues.append({'security_id': security_id, 'ticker': ticker, 'conditional_candidate': bool(row.joint_candidate),
                       'primary_venue_on_entry': market, 'primary_price_on_entry': fresh_at_entry,
                       'cta_same_venue_hold_marks': cta_count, 'vendor_ohlcv_hold_marks': archive_count,
                       'paired_hold_marks': comparisons, 'vendor_held_marks_within_5bps': agreements})
    per_group = {}
    for group, records in (('all', issues), ('m06_conditional', [r for r in issues if r['conditional_candidate']])):
        per_group[group] = {
            'issues': len(records),
            'entry_with_fresh_primary': sum(r['primary_price_on_entry'] for r in records),
            'complete_cta_holding_path': sum(r['cta_same_venue_hold_marks'] == len(hold) for r in records),
            'complete_cta_holding_path_by_venue': dict(sorted(Counter(
                r['primary_venue_on_entry'] for r in records if r['cta_same_venue_hold_marks'] == len(hold)).items())),
            'valid_cta_holding_marks': sum(r['cta_same_venue_hold_marks'] for r in records),
            'complete_vendor_ohlcv_holding_path': sum(r['vendor_ohlcv_hold_marks'] == len(hold) for r in records),
            'paired_holding_marks': sum(r['paired_hold_marks'] for r in records),
            'paired_holding_marks_within_5bps': sum(r['vendor_held_marks_within_5bps'] for r in records),
            'complete_cta_paths_all_paired_within_5bps': sum(
                r['vendor_held_marks_within_5bps'] == len(hold) for r in records),
        }
    result = {'signal': SIGNAL, 'entry': ENTRY, 'exit': EXIT, 'holding_sessions': hold,
              'published_sha256': {str(path.relative_to(ROOT)): sha256(path)
                                   for path in (january.CALENDAR, january.ADMISSIONS, january.FUTURE, january.RETRY)},
              'groups': per_group, 'daily_marks': {day: dict(sorted(counts.items())) for day, counts in daily.items()},
              'cta_source_receipts': receipts,
              'vendor_note': 'Provider closes with later split events in saved payload reversed, comparison only'}
    return result, issues, matrix


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, issues, matrix = calculate(args.raw)
    if args.check and result != json.loads(AUDIT.read_text()):
        raise SystemExit('Квитанция цен не совпала')
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(args.output / 'prices_issues.csv', issues)
    write_csv(args.output / 'prices_matrix.csv', matrix)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
