"""Build the S04 held-position continuation and conditional sale evidence."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
import tempfile

import pandas as pd

from tools.data_foundation import s04_close_paths as paths
from tools.data_foundation import s04_status_coverage as status
from tools.data_foundation import s04_status_verify as halt_audit
from tools.data_foundation.sources_cta_summary import OUT as CTA_DIR, audit_day
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/cash_continuity/exits'
BASE = ROOT / 'research/stages/s04/close_acceptance'
BASE_PATHS = paths.OUT / 'development_daily_paths.parquet'
VOLUME = BASE / 'status/daily_volume_matches.csv.gz'
VOLUME_RECEIPTS = BASE / 'status/volume_luld_run.json'
RSS = BASE / 'status/nasdaq_rss_observations.csv.gz'
TERMINAL = BASE / 'terminal/verified_claims.csv'
FINAL_CASES = ROOT / 'research/stages/s04/final/case_terms.json'
EXTRA_TERMS = BASE / 'dividend_terms.csv'
CTA_INDEX = CTA_DIR / 'cta_index_development.csv'
FOCUSED = {
    date(2018, 6, 1): 'AEE', date(2018, 6, 4): 'AEE',
    date(2020, 4, 1): 'AMG', date(2020, 4, 2): 'AMG',
    date(2020, 5, 1): 'AMG', date(2020, 6, 1): 'AMG',
}
FOCUSED_ID = {'AEE': 'CUSIP.023608102', 'AMG': 'CUSIP.008252108'}
FOCUSED_SALE = {date(2018, 6, 1): ('FNSQ', 'FNYX'), date(2020, 4, 1): ('CNMS',),
                date(2020, 5, 1): ('CNMS',), date(2020, 6, 1): ('CNMS',)}
CARRY_CYCLES = 2
KEY = ['date', 'security_id']
IDENTITY_KEY = ['date', 'source_symbol']


def key_index(frame, columns=KEY):
    return pd.MultiIndex.from_frame(frame[columns])


def scope(planned, buy_keys, cutoff):
    # Use a fixed calendar horizon with no condition on what later happens to the security.
    sessions = pd.Series(sorted(planned.entry.dropna().unique()))
    following = sessions.shift(-CARRY_CYCLES).set_axis(sessions)
    old = planned.loc[planned.entry.notna() & planned.end.notna()].copy()
    old['first_exit_session'] = old.end
    old = old.loc[~key_index(old.rename(columns={'first_exit_session': 'date'})).isin(buy_keys)].copy()
    old['end'] = old.first_exit_session.map(following).fillna(cutoff)
    return old


def terminal_intervals(cutoff):
    source = pd.read_csv(TERMINAL, parse_dates=['first_inactive_regular_session']).drop_duplicates('security_id')
    first_inactive = dict(zip(source.security_id, source.first_inactive_regular_session))
    for case in load_json(FINAL_CASES):
        inactive = pd.Timestamp(case['first_inactive_open'])
        if inactive <= cutoff:
            key = case['old_id']
            first_inactive[key] = min(inactive, first_inactive.get(key, inactive))
    assert all(inactive <= cutoff for inactive in first_inactive.values())
    return first_inactive


def continuations(cutoff, buy_keys):
    signals, bars, events, calendar, special, identity, terms, source_cutoff = paths.sources()
    assert cutoff == source_cutoff
    supplemental_terms = pd.read_csv(EXTRA_TERMS, dtype=str, keep_default_na=False)
    supplemental_terms['date'] = pd.to_datetime(supplemental_terms.event_date)
    terms = pd.concat([terms, supplemental_terms], ignore_index=True)
    assert not terms.duplicated(['source_symbol', 'date', 'event_type']).any()
    planned = paths.planned_paths(signals, calendar)
    old = scope(planned, buy_keys, cutoff)
    fresh = paths.mark_paths(old, bars, events, calendar, special, identity, terms, cutoff)
    fresh = (fresh.loc[fresh.date.ge(fresh.first_exit_session)].sort_values('signal_date')
                  .drop_duplicates(KEY, keep='last').copy())
    assert not fresh.duplicated(KEY).any()
    assert fresh.signal_date.lt(fresh.date).all() and fresh.date.le(cutoff).all()
    base = pd.read_parquet(BASE_PATHS, columns=[*KEY, 'signal_date', 'nominal_close_candidate_usd'])
    symbols = planned[[*paths.KEY, 'source_symbol']]
    competing = base[[*KEY, 'signal_date']].merge(symbols, on=paths.KEY, validate='many_to_one')
    same_symbol = fresh[[*KEY, 'source_symbol']].merge(competing.drop(columns='signal_date'),
                                                      on=IDENTITY_KEY, suffixes=('', '_base'))
    collisions = same_symbol.loc[same_symbol.security_id.ne(same_symbol.security_id_base)]
    scheduled = fresh.date.isin(planned.entry)
    old_collision = fresh.duplicated(IDENTITY_KEY, keep=False)
    new_collision = key_index(fresh).isin(key_index(collisions))
    inactive = fresh.date.ge(fresh.security_id.map(terminal_intervals(cutoff)))
    fresh['identity_for_exit'] = ~(inactive | old_collision | new_collision | fresh.identity_failure)
    fresh.loc[old_collision | new_collision, 'quote_status'] = 'conflicting_dated_ticker_identity'
    fresh.loc[inactive, 'quote_status'] = 'confirmed_old_issue_inactive'
    fresh.loc[~fresh.identity_for_exit, 'nominal_close_candidate_usd'] = None
    execute = fresh.loc[scheduled & ~key_index(fresh).isin(buy_keys)].copy()
    original = base.sort_values('signal_date').drop_duplicates(KEY, keep='last').set_index(KEY)
    execute = execute.merge(original[['nominal_close_candidate_usd']].rename(columns={
        'nominal_close_candidate_usd': 'baseline_nominal_close_usd'}), left_on=KEY, right_index=True,
        how='left', validate='one_to_one')
    paired = execute.baseline_nominal_close_usd.notna() & execute.nominal_close_candidate_usd.notna()
    assert (execute.loc[paired, 'baseline_nominal_close_usd'] ==
            execute.loc[paired, 'nominal_close_candidate_usd']).all()
    return old, fresh, execute, original


def direct_evidence(offline, workers):
    cta_snapshots = OUT / 'cta'
    finra_snapshots = OUT / 'finra_focused'
    cta_snapshots.mkdir(exist_ok=True)
    finra_snapshots.mkdir(exist_ok=True)
    index = pd.read_csv(CTA_INDEX, index_col='session')

    def cta_get(item):
        day, symbol = item
        filename, size = index.loc[str(day), ['published_filename', 'file_size_bytes']]
        receipt, (row,) = audit_day(day, {symbol}, filename, int(size), cta_snapshots, offline)
        return {'date': pd.Timestamp(day), 'security_id': FOCUSED_ID[symbol], **row,
                'cta_url': receipt['url'], 'cta_source_sha256': receipt['sha256']}

    def finra_get(item):
        day, symbol, prefix = item
        stem = f'{prefix}shvol{day:%Y%m%d}'
        raw, receipt = status.fetch(finra_snapshots, stem, status.FINRA + stem + '.txt', offline)
        assert receipt['http_status'] == 200
        totals = status.volume_rows(raw, day, {symbol})
        total, market = totals[symbol]
        assert total > 0
        return {'date': pd.Timestamp(day), 'security_id': FOCUSED_ID[symbol], 'source_symbol': symbol,
                'source': prefix, 'total_volume': total, 'market': market, 'url': receipt['url'],
                'source_sha256': receipt['sha256']}

    finra_tasks = [(day, FOCUSED[day], prefix) for day, prefixes in FOCUSED_SALE.items() for prefix in prefixes]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        cta_jobs = pool.map(cta_get, FOCUSED.items())
        finra_jobs = pool.map(finra_get, finra_tasks)
        return pd.DataFrame(cta_jobs), pd.DataFrame(finra_jobs)


def volume_and_halts(execute, cache, offline, workers):
    receipts = {(row['name'], row['url']): row for row in load_json(VOLUME_RECEIPTS)['source_receipts']}
    nasdaq = pd.read_csv(RSS, keep_default_na=False)
    intervals = list(halt_audit.each_interval(nasdaq))
    clocks = halt_audit.market_clock()
    volumes, halt_rows, source_used = [], [], []
    symbols_by_day = [(day.date(), set(group.source_symbol)) for day, group in execute.groupby('date')]

    def fetch_session(item):
        day, symbols = item
        return status.daily_job(cache, day, symbols, offline)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for day, local_volumes, day_receipts, luld in pool.map(fetch_session, symbols_by_day):
            for receipt in day_receipts:
                previous = receipts[(receipt['name'], receipt['url'])]
                assert receipt['sha256'] == previous['sha256']
                assert receipt['http_status'] == previous['http_status']
                source_used.append(receipt)
            source_by_name = {row['name'].removesuffix(f'_{day:%Y%m%d}'): row for row in day_receipts}
            for name, by_symbol in local_volumes.items():
                if not name.startswith('finra_'):
                    continue
                receipt = source_by_name[name]
                for symbol, (total, market) in by_symbol.items():
                    if total > 0:
                        volumes.append({'date': pd.Timestamp(day), 'source_symbol': symbol,
                                        'source': name, 'total_volume': total, 'market': market,
                                        'url': receipt['url'], 'source_sha256': receipt['sha256']})
            intervals.extend(('nyse_luld_outside_buy_keys', item['source_symbol'], item['trigger_date'],
                              item['halt_time_et'], item['trigger_date'], item['resume_time_et'], 'LULD')
                             for item in luld)

    by_symbol = defaultdict(list)
    for row in execute.itertuples(index=False):
        by_symbol[row.source_symbol].append((row.date, row.security_id))
    for source, symbol, start_day, start_clock, end_day, end_clock, reason in set(intervals):
        start = halt_audit.as_datetime(start_day, start_clock)
        end = halt_audit.as_datetime(end_day, end_clock)
        if start is None or end is None or end <= start or end.date() > status.CUTOFF:
            continue
        for day, key in by_symbol[symbol]:
            _, market_close = clocks[day.date().isoformat()]
            if start <= market_close < end:
                halt_rows.append({'date': day, 'security_id': key, 'source_symbol': symbol,
                                  'source': source, 'halt_at_et': start, 'resume_at_et': end, 'reason': reason})
    volume = pd.DataFrame(volumes).sort_values(['date', 'source_symbol', 'source'])
    halt_blocks = pd.DataFrame(halt_rows, columns=[*KEY, 'source_symbol', 'source', 'halt_at_et',
                                                   'resume_at_et', 'reason']).sort_values([*KEY, 'source'])
    return volume, halt_blocks, source_used


def export_csv(frame, filename, sort=KEY):
    path = OUT / filename
    frame.sort_values(sort).to_csv(path, index=False, lineterminator='\n')
    return file_info(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--workers', type=int, default=5)
    parser.add_argument('--status-cache', type=Path, default=Path(tempfile.gettempdir()) / 'vkr-s04-status')
    args = parser.parse_args()
    started_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    OUT.mkdir(parents=True, exist_ok=True)
    args.status_cache.mkdir(exist_ok=True)
    cutoff = pd.Timestamp(status.CUTOFF)
    buys = pd.read_csv(VOLUME, usecols=['day', 'security_id'], parse_dates=['day']).rename(columns={'day': 'date'})
    buy_keys = key_index(buys)
    assert buy_keys.is_unique and buys.date.le(cutoff).all()
    old, full, execute, original = continuations(cutoff, buy_keys)
    cta, focused_finra = direct_evidence(args.offline, args.workers)
    observations, halts, receipts = volume_and_halts(execute, args.status_cache, args.offline, args.workers)
    eligible_volume = execute.loc[execute.identity_for_exit, [*KEY, 'source_symbol']].merge(
        observations, on=IDENTITY_KEY, validate='one_to_many')
    assert (focused_finra.merge(eligible_volume, on=[*KEY, 'total_volume', 'source_sha256'],
                               validate='one_to_one').shape[0] == len(focused_finra))
    positive_by_key = eligible_volume.groupby(KEY).size().rename('positive_finra_sources')
    execute = execute.merge(positive_by_key, on=KEY, how='left', validate='one_to_one')
    execute['positive_finra_sources'] = execute.positive_finra_sources.fillna(0).astype(int)
    tape_cols = [*KEY, 'cta_consolidated_close_usd', 'cta_consolidated_volume', 'cta_url', 'cta_source_sha256']
    execute = execute.merge(cta[tape_cols], on=KEY, how='left', validate='one_to_one')
    execute['blocks_close'] = key_index(execute).isin(key_index(halts))
    execute['positive_regular_session_volume'] = execute.positive_finra_sources.gt(0)
    execute['is_first_exit'] = execute.date.eq(execute.first_exit_session)
    execute['sell_reference_supported'] = (execute.positive_regular_session_volume & ~execute.blocks_close &
        execute.identity_for_exit & execute.nominal_close_candidate_usd.notna() & ~execute.cash_failure &
        ~execute.basis_failure & execute.split_ratio.eq(1.0))
    assert not key_index(execute).isin(buy_keys).any()
    continuation = full.loc[~key_index(full).isin(original.index)].copy()
    assert not key_index(continuation).isin(buy_keys).any()
    cta_scale = full.merge(cta, on=[*KEY, 'source_symbol'], validate='one_to_one')
    difference = (cta_scale.nominal_close_candidate_usd - cta_scale.cta_consolidated_close_usd).abs()
    assert len(cta_scale) == len(FOCUSED) and difference.round(6).le(.01).all()
    assert not cta_scale.cash_failure.any() and not cta_scale.basis_failure.any()
    output_cols = ['signal_date', 'first_exit_session', 'source_symbol', 'v1_security_id', 'membership_accession',
                   'latest_anchor_published_at_utc', 'provider_to_nominal_scale', 'share_factor_from_anchor',
                   'nominal_close_candidate_usd', 'quote_status', 'cash_failure', 'basis_failure', 'identity_for_exit']
    daily = continuation[[*KEY, *output_cols]]
    event_cols = ['event_type', 'event_status', 'cash_usd', 'split_ratio', 'payable_on', 'event_evidence',
                  'cash_source_grade']
    added_events = continuation.loc[continuation.event_status.ne('no_recorded_event'),
                                   [*KEY, 'signal_date', 'source_symbol', 'cash_failure', 'basis_failure', *event_cols]]
    assert set(key_index(added_events)).issubset(key_index(daily))
    outputs = [export_csv(execute[[*KEY, *output_cols, 'baseline_nominal_close_usd', 'is_first_exit',
                                  'positive_finra_sources', 'positive_regular_session_volume', 'blocks_close',
                                  'sell_reference_supported', *tape_cols[2:]]], 'exit_execution.csv'),
               export_csv(daily, 'continuation_marks.csv'), export_csv(added_events, 'continuation_events.csv'),
               export_csv(eligible_volume, 'exit_finra_evidence.csv', [*KEY, 'source']),
               export_csv(halts, 'exit_halt_evidence.csv', [*KEY, 'source']),
               export_csv(cta, 'focused_cta_close.csv'), export_csv(focused_finra, 'focused_finra_volume.csv',
                                                                  [*KEY, 'source'])]
    source_inputs = [BASE_PATHS, VOLUME, VOLUME_RECEIPTS, RSS, TERMINAL, FINAL_CASES, EXTRA_TERMS,
                     CTA_INDEX, paths.PROTOCOL, paths.MARKS, paths.BARS, paths.EVENTS, paths.SESSIONS,
                     paths.TERMS, paths.IDENTITIES, paths.DISTRIBUTIONS, halt_audit.CALENDAR,
                     halt_audit.NYSE_HISTORICAL, halt_audit.OUT / 'nyse_luld_matches.csv']
    source_inputs.extend(sorted((OUT / 'cta').glob('*')) + sorted((OUT / 'finra_focused').glob('*')))
    code_files = [Path(__file__), Path(paths.__file__), Path(status.__file__), Path(halt_audit.__file__),
                  ROOT / 'tools/data_foundation/sources_cta_summary.py']
    metrics = {'expired_anchor_paths': len(old), 'buy_keys_original': len(buys), 'buy_keys_added': 0,
               'extra_scheduled_keys': len(execute), 'extra_scheduled_sessions': int(execute.date.nunique()),
               'positive_volume_keys': int(execute.positive_regular_session_volume.sum()),
               'sell_reference_supported': int(execute.sell_reference_supported.sum()),
               'blocks_close': int(execute.blocks_close.sum()), 'new_daily_keys': len(daily),
               'new_fresh_mark_keys': int(daily.nominal_close_candidate_usd.notna().sum()),
               'new_corporate_event_rows': len(added_events), 'focused_cta_close_matches': len(cta_scale),
               'strict_auction_admissions': 0}
    manifest = {'run_id': 's04-cash-continuity-exits-r1', 'stage': 'development', 'data_period_end': str(cutoff.date()),
                'configuration': {'carry_cycles_after_first_exit': CARRY_CYCLES, 'buy_mask_unchanged': True,
                                  'continued_trigger': 'prior admitted CUSIP absent from next volume population',
                                  'reserved_outcomes_read': False},
                'seed': None, 'started_at': started_at,
                'ended_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'inputs': [file_info(path) for path in source_inputs], 'code': [file_info(path) for path in code_files],
                'source_receipts': receipts, 'outputs': outputs, 'metrics': metrics}
    save_json(OUT / 'manifest.json', manifest)
    print(metrics, flush=True)


if __name__ == '__main__':
    main()
