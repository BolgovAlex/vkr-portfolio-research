"""Recompute valuation-only S04 anchors for the first 24 reserved S02 dates."""

import argparse
from collections import defaultdict
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from tools.data_foundation import jan2022_cfo_nport, m02_january_2022 as jan, m02_reserved_quotes as base
from tools.stage_close.s03 import ROOT, load_json
from tools.stage_close.s04_causal import build as causal

START, END = '2022-01-01', '2023-12-31'
OUT = ROOT / 'research/completion/m02_reserved_anchor_supplement'
SEC = OUT.parent / 'm02_reserved_nport'
OLD_REPORTS = ('0001752724-21-119080', '0001752724-21-189808', '0001752724-21-258706')


def receipt(path, label=None):
    absolute = path.resolve()
    local = absolute.relative_to(ROOT).as_posix() if absolute.is_relative_to(ROOT) else str(absolute)
    return {'path': label or local, 'sha256': sha256(absolute.read_bytes()).hexdigest(),
            'bytes': absolute.stat().st_size}


def exact_valuations(rows):
    result = {}
    for cusip, shares, value in rows:
        shares, value = Decimal(shares), Decimal(value)
        if shares.is_finite() and value.is_finite() and shares > 0 and value > 0:
            assert cusip not in result, cusip
            result[cusip] = float(value / shares)
    return result


def sec_reports(calendar, supplemental, legacy):
    manifest = load_json(base.REPORTS)
    by_accession = {row['accession']: row for row in manifest['nport']}
    earlier = json.loads(gzip.decompress(jan2022_cfo_nport.DEFAULT_SOURCES.read_bytes()))
    earlier = {row['accession']: row for row in earlier['filings']}
    source_files = []
    reports, lookup = [], {}
    sec_receipt = supplemental / 'receipt.json'
    source_files.append(receipt(sec_receipt))
    new = {row['accession']: row for row in load_json(sec_receipt)['reports']}
    assert len(new) == 9
    for acc in (*OLD_REPORTS, *new):
        record = by_accession[acc]
        if acc in new:
            item = new[acc]
            path = supplemental / item['file']
            info = receipt(path)
            assert info['sha256'] == item['sha256'] and info['bytes'] == item['bytes']
            archive = load_json(path)
            assert acc == archive['id'] and record['report_date'] == archive['date']
            rows = ((cusip, shares, value) for cusip, shares, value, _ in archive['holdings'])
        else:
            path = legacy / f'nport_{acc.rsplit("-", 1)[1]}_extracted.json'
            info = receipt(path)
            assert info['sha256'] == earlier[acc]['precompact_extraction_sha256']
            archive = load_json(path)
            assert archive['accession'] == acc
            rows = ((r['cusip'], r['balance'], r['valUSD']) for r in archive['records']
                    if (r['assetCat'], r['curCd'], r['units'], r['payoffProfile']) == ('EC', 'USD', 'NS', 'Long')
                    and isinstance(r['cusip'], str) and len(r['cusip']) == 9 and r['cusip'] != '000000000')
        assert archive.get('url', archive.get('source')).rsplit('/', 1)[0] == record['url'].rsplit('/', 1)[0]
        report_date = pd.Timestamp(record['report_date'])
        available = jan2022_cfo_nport.asof_time(record)
        quote_date = calendar[calendar.get_indexer([record['report_date']], method='pad')[0]]
        valuations = exact_valuations(rows)
        assert len(valuations) >= 450
        reports.append(SimpleNamespace(accession=acc, form=record['form'], report_date=report_date,
                                       quote_date=quote_date, available_at_utc=available))
        lookup[acc] = {cusip: (quote_date, value) for cusip, value in valuations.items()}
        source_files.append({**info, 'accession': acc, 'report_date': record['report_date'],
                             'reference_session': quote_date, 'available_at_utc': available.isoformat(),
                             'source_url': archive.get('url', archive.get('source')),
                             'exact_equity_valuations': len(valuations)})
    return sorted(reports, key=lambda row: row.report_date, reverse=True), lookup, source_files


def quotes_for_days(receipts, needed):
    results, bases = {}, defaultdict(set)
    for row in receipts:
        path = jan.PRICES / 'raw' / row['basename']
        payload = path.read_bytes()
        assert sha256(payload).hexdigest() == row['sha256']
        source, = json.loads(payload)['chart']['result']
        meta = source['meta']
        assert (meta['symbol'], meta['currency'], meta['instrumentType'], meta['dataGranularity']) == (
            row['provider_ticker'], 'USD', 'EQUITY', '1d')
        key = row['ticker'], meta['symbol']
        timezone = meta['exchangeTimezoneName']
        dates = pd.to_datetime(source['timestamp'], unit='s', utc=True).tz_convert(timezone).strftime('%Y-%m-%d')
        quote, = source['indicators']['quote']
        assert dates.is_unique and dates.is_monotonic_increasing
        fields = [*jan.OHLC, 'volume']
        bars = pd.DataFrame({field: quote[field] for field in fields}, index=dates, dtype=float)
        bars = bars.loc[bars.index.intersection(needed, sort=False)]
        results[key] = {date: SimpleNamespace(close_provider=bar.close, quote_valid=jan.valid_bar(bar))
                        for date, bar in bars.iterrows()}
        for kind, events in source.get('events', {}).items():
            event_days = [jan.day_string(event['date'], timezone) for event in events.values()]
            if kind == 'splits':
                bases[key].update(event_days)
            elif len(event_days) != len(set(event_days)):
                bases[key].update(date for date in event_days if event_days.count(date) > 1)
    fields = ['date', 'source_symbol', 'provider_symbol', 'volume', *causal.OHLC]
    past = pd.read_parquet(jan.BARS, columns=fields, filters=[('date', 'in', sorted(day for day in needed if day <= base.LEGACY_END)),
                                                            ('source_kind', '==', 'yahoo_1d')])
    assert not past.duplicated(['date', 'source_symbol', 'provider_symbol']).any()
    marks = past.rename(columns={f'{field}_provider': field for field in jan.OHLC})
    for row in marks.itertuples(index=False):
        key = row.source_symbol, row.provider_symbol
        if key in results:
            bar = pd.Series({field: getattr(row, field) for field in [*jan.OHLC, 'volume']}, dtype=float)
            results[key][row.date] = SimpleNamespace(close_provider=row.close, quote_valid=jan.valid_bar(bar))
    events = pd.read_csv(causal.FILES['events'], usecols=['event_date', 'event_type', 'source_symbol', 'provider_symbol'])
    events = events.loc[events.event_type.eq('splits') & events.event_date.le(base.LEGACY_END)]
    for date, _, ticker, symbol in events.itertuples(index=False, name=None):
        bases[(ticker, symbol)].add(date)
    return results, bases



def build_signals(keys, reports, valuations, quotes, bases, exact_ids, known_actions):
    results = []
    for day, month in keys.groupby('signal_date', sort=True):
        now = pd.Timestamp(month.signal_at_utc.iat[0]); date = pd.Timestamp(day)
        allowed = [report for report in reports if report.available_at_utc <= now and report.report_date < date]
        assert len(allowed) >= 2
        for row in month.itertuples(index=False):
            key = row.ticker, row.provider_ticker
            sid = row.security_id
            status = 'no_qualified_signal_bar'
            scale, anchors, nominal_close = None, [], None
            actual_bases = set(bases.get(key, ()))
            actual_bases.update(event.ex_date for event in known_actions.get(sid, ()) if event.announced_date <= day)
            last_basis = max((event for event in actual_bases if event <= day), default=None)
            quote_grid = quotes.get(key, {})
            today = quote_grid.get(day)
            if today and today.quote_valid and row.provider_symbol_matches:
                # The anchor day uses the recorded issue and alias of that past signal.
                as_of_quote_days = {report.quote_date: quote_grid.get(report.quote_date) for report in allowed
                                    if exact_ids.get((report.quote_date, row.ticker)) == (sid, row.provider_ticker)}
                scale, anchors, status = causal.select_scale(allowed, valuations, as_of_quote_days,
                                                            sid.removeprefix('CUSIP.'), None, date, last_basis)
                if scale is not None:
                    nominal_close = float(np.round(today.close_provider * scale, 2))
                    assert nominal_close > 0
            results.append({'signal_date': day, 'security_id': sid, 'ticker': row.ticker,
                            'provider_ticker': row.provider_ticker, 'anchor_status': status,
                            'conditional_signal_nominal_usd': nominal_close,
                            'exact_positive_close_window': row.exact_positive_close_window,
                            'same_issue_anchor_n': len(anchors), 'last_basis_event_by_signal': last_basis,
                            'anchor_accessions': '|'.join(item[0].accession for item in anchors),
                            'anchor_sessions': '|'.join(item[1] for item in anchors),
                            'latest_anchor_available_at_utc': max((a[0].available_at_utc.isoformat() for a in anchors), default=None),
                            'provider_to_nominal_scale': scale,
                            'max_relative_anchor_error': max((abs(a[2] / scale - 1) for a in anchors), default=None)
                            if scale is not None else None})
    return pd.DataFrame(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--new-sec', type=Path, default=SEC)
    parser.add_argument('--legacy-sec', type=Path, default=OUT / 'legacy_sec')
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    calendar = pd.read_csv(jan.CALENDAR, usecols=['date']).set_index('date', verify_integrity=True).index
    reports, valuations, sources = sec_reports(calendar, args.new_sec, args.legacy_sec)
    sig = base.OUT / 'signal_coverage.parquet'
    exe = base.OUT / 'execution_coverage.parquet'
    baseline_manifest = base.OUT / 'verification.json'
    results_receipt = load_json(baseline_manifest)
    for path in (sig, exe):
        info = receipt(path, path.relative_to(ROOT).as_posix())
        assert info in results_receipt['artifacts']
    signals = pd.read_parquet(sig, filters=[('signal_date', '>=', START), ('signal_date', '<=', END)])
    executions = pd.read_parquet(exe, filters=[('signal_date', '>=', START), ('signal_date', '<=', END)])
    assert signals.signal_date.nunique() == 24
    assert not signals.duplicated(['signal_date', 'security_id']).any()
    admissions = pd.read_parquet(jan.ADMISSIONS, columns=['signal_date', 'ticker', 'provider_ticker', 'security_id',
                                                        'ticker_known_at_utc', 'cusip_known_at_utc', 'signal_at_utc'],
                                 filters=[('signal_date', '>=', pd.Timestamp('2021-03-01')),
                                          ('signal_date', '<=', pd.Timestamp(END))])
    assert admissions.ticker_known_at_utc.le(admissions.signal_at_utc).all()
    assert admissions.cusip_known_at_utc.le(admissions.signal_at_utc).all()
    assert not admissions.duplicated(['signal_date', 'ticker']).any()
    exact_ids = {(date.date().isoformat(), ticker): (sid, provider) for date, ticker, provider, sid in
                 admissions[['signal_date', 'ticker', 'provider_ticker', 'security_id']].itertuples(index=False, name=None)}
    needed = set(signals.signal_date) | {report.quote_date for report in reports if report.report_date <= pd.Timestamp(END)}
    quotes, bases = quotes_for_days(results_receipt['archive_receipts'], needed)
    actions = pd.read_csv(jan.ACTIONS, dtype=str)
    known_actions = {key: list(group.itertuples(index=False))
                     for key, group in actions.loc[actions.kind.ne('cash')].groupby('security_id')}
    marks = build_signals(signals, reports, valuations, quotes, bases, exact_ids, known_actions)
    for day in ('2022-06-30', '2023-12-29'):
        sample = signals.loc[signals.signal_date.eq(day)]
        past_quotes = {key: {date: bar for date, bar in grid.items() if date <= day} for key, grid in quotes.items()}
        past_bases = {key: {date for date in dates if date <= day} for key, dates in bases.items()}
        past_reports = [r for r in reports if r.available_at_utc <= pd.Timestamp(sample.signal_at_utc.iat[0])]
        check = build_signals(sample, past_reports, valuations, past_quotes, past_bases, exact_ids, known_actions)
        pd.testing.assert_frame_equal(marks.loc[marks.signal_date.eq(day)].reset_index(drop=True), check,
                                      check_dtype=False)
    baseline = signals[['signal_date', 'security_id', 'signal_nominal_candidate']]
    execution = executions[['signal_date', 'security_id', 'next_valid_ohlcv', 'next_cash_event', 'next_basis_event',
                            'raw_holder_path_complete', 'holder_provider_or_known_event_days',
                            'holder_ticker_cusip_change_observed_in_s02']]
    result = marks.merge(baseline, on=['signal_date', 'security_id'], validate='one_to_one').merge(
        execution, on=['signal_date', 'security_id'], validate='one_to_one')
    assert len(result) == len(signals)
    result['signal_nominal_and_window'] = result.conditional_signal_nominal_usd.notna() & result.exact_positive_close_window
    result['potential_next_mark'] = result.signal_nominal_and_window & result.next_valid_ohlcv & ~result.next_basis_event
    result['conditional_path_without_flagged_events'] = (result.potential_next_mark & result.raw_holder_path_complete
        & result.holder_provider_or_known_event_days.eq(0) & ~result.holder_ticker_cusip_change_observed_in_s02)
    january_reference = jan.OUT / 'signal.csv'
    pilot = pd.read_csv(january_reference, usecols=['security_id', 'signal_nominal_close'])
    first = result.loc[result.signal_date.eq(base.JAN)].merge(pilot, on='security_id', validate='one_to_one')
    prior = first.signal_nominal_close.notna()
    current = first.conditional_signal_nominal_usd.notna()
    shared = first.loc[prior & current]
    assert len(shared) and shared.conditional_signal_nominal_usd.eq(shared.signal_nominal_close).all()
    january_match = {'shared_identical_close': len(shared), 'published_january_only': int((prior & ~current).sum()),
                     'supplement_only': int((current & ~prior).sum())}
    summary = result.groupby('signal_date').agg(
        s02_keys=('security_id', 'size'), baseline_carried_marks=('signal_nominal_candidate', 'sum'),
        nominal_and_253_closes=('signal_nominal_and_window', 'sum'), next_mark_candidates=('potential_next_mark', 'sum'),
        path_without_flagged_events=('conditional_path_without_flagged_events', 'sum'),
    ).reset_index()
    paths = {'by_month.csv': summary, 'valuation_candidates.parquet': result}
    args.out.mkdir(parents=True, exist_ok=True)
    for name, table in paths.items():
        file = args.out / name
        if name.endswith('.csv'):
            payload = table.to_csv(index=False, lineterminator='\n').encode()
            if args.check:
                assert file.read_bytes() == payload
            else:
                file.write_bytes(payload)
        elif args.check:
            pd.testing.assert_frame_equal(pd.read_parquet(file), table)
        else:
            table.to_parquet(file, index=False, compression='zstd')
    inputs = [jan.ADMISSIONS, jan.CALENDAR, jan.BARS, jan.ACTIONS, causal.FILES['events'], base.REPORTS,
              baseline_manifest, sig, exe, january_reference, jan2022_cfo_nport.DEFAULT_SOURCES,
              ROOT / 'tools/stage_close/s04_causal/build.py']
    data = {'scope': 'Valuation-only conditional same-CUSIP coverage; no return or execution evaluation',
            'first_signal': summary.signal_date.iat[0], 'last_signal': summary.signal_date.iat[-1],
            'months': len(summary), 'source_extraction': 'Evidence is selected numbered SEC text fields, not hashed raw XML.',
            'january_match': january_match, 'strict_ledger_released': False, 'prefix_tests': ['2022-06-30', '2023-12-29'],
            'rows': len(result), 'total_nominal_and_253_closes': int(summary.nominal_and_253_closes.sum()),
            'status_counts': {str(key): int(count) for key, count in result.anchor_status.value_counts().items()},
            'inputs': [receipt(path, path.relative_to(ROOT).as_posix()) for path in inputs],
            'sec_extracts': sources, 'code': receipt(Path(__file__).resolve()),
            'outputs': [receipt(args.out / name, name) for name in paths]}
    payload = (json.dumps(data, indent=2) + '\n').encode()
    file = args.out / 'verification.json'
    if args.check:
        assert file.read_bytes() == payload
    else:
        file.write_bytes(payload)
    print(summary.to_string(index=False))


if __name__ == '__main__':
    main()
