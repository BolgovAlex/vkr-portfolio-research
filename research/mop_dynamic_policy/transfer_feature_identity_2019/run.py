"""Rebuild four bounded S03 features for fourteen quarantined 2019 identities."""

import argparse
from collections import Counter
from gzip import decompress
from hashlib import file_digest, sha256
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from research.mop_dynamic_policy.transfer_successor_2019 import run as successor
from tools.data_foundation import market_features as features
from tools.data_foundation import s02_identity_round2 as identity
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
ROOT = features.ROOT
BASE = readiness.HERE / 'result.json'
PROTOCOL = HERE / 'PROTOCOL.md'
PROTOCOL_SHA = 'fa84108a769e85d506a57f63311fed904ca692dbf75d776589f07c35b8d83ba6'
QUARANTINE = identity.OUT / 'admission_quarantine_keys.csv'
LEGAL = identity.OUT / 'protocol.json'
LEGAL_MANIFEST = identity.OUT / 'manifest.json'
MOVES = successor.identity_receipt.MOVES
SESSIONS = ROOT / 'data/release_v1/market_inputs/sessions.csv'
ADMISSIONS = features.S02 / 'admissions.parquet'
WINDOWS = features.S02_DAILY / 'development_signal_windows.parquet'
WARMUP = features.S02_DAILY / 'development_warmup_closes.parquet'
BROAD = features.OUT / 'broad_development_features.parquet'
BROAD_MANIFEST = features.OUT / 'manifest.json'
LEGACY = features.OUT / 'development_features.parquet'
RELEASED = ROOT / 'research/stages/s03/feature_release/development_features.parquet'
SNAPSHOT = HERE / 'snapshot.json'
EXTRACT = HERE / 'archive_excerpt.csv'
FLAG_ARCHIVE = HERE / 'no_trade_days.csv.gz'
EXIT_ARCHIVE = HERE / 'exit_gaps.csv.gz'
NAMES = ('momentum_21', 'volatility_21_annualized', 'relative_volume_20', 'atr_14_pct')
BAR_COLS = ('open', 'high', 'low', 'close', 'volume', 'stock_splits', 'adj_close')
BAR_INDEX = ('ticker', 'date')
N = 64
RTOL = 1e-6
ATOL = 1e-12


def scope():
    report = load_json(BASE)['signals']
    pairs = {(pd.Timestamp(signal), key)
             for signal, row in report.items() for key in row['wide']['gaps'].get('market_features', ())}
    quarantine = pd.read_csv(QUARANTINE, parse_dates=['signal_date', 'signal_at_utc', 'first_safe_new_session',
                                                       'first_session', 'known_at_utc'])
    q = quarantine.set_index(['signal_date', 'security_id'], verify_integrity=True).loc[sorted(pairs)].reset_index()
    if Counter(q.provider_ticker) != {'AVGO': 9, 'TPR': 5} or not q.reason.eq('old_issue_after_published_change').all():
        raise ValueError('Расходятся 14 датированных причин исключения')
    cal = features.xcals.get_calendar('XNYS', start=features.T0, end='2022-01-10')
    sessions = cal.sessions_in_range(features.T0, q.signal_date.max()).tz_localize(None)
    windows = {}
    for row in q.itertuples(index=False):
        last = sessions.get_loc(row.signal_date)
        days = sessions[last + 1 - N:last + 1]
        if len(days) != N or days[0] < row.first_safe_new_session:
            raise ValueError(f'Окно пересекает недопущенный выпуск {row.provider_ticker}/{row.signal_date}')
        windows[row.signal_date, row.security_id] = days
    requested = pd.MultiIndex.from_tuples(sorted({
        (row.provider_ticker, day)
        for row in q.itertuples(index=False) for day in windows[row.signal_date, row.security_id]
    }), names=BAR_INDEX)
    return report, q, sessions, windows, requested


def legal_moves(targets):
    protocol = load_json(LEGAL)
    events = identity.load_events(protocol).set_index('id').loc[sorted(set(targets.event_id))].reset_index()
    wanted = {item for row in events.itertuples(index=False)
              for item in (row.edgar_index, *row.dated_evidence, *row.identification_evidence)}
    scoped = protocol | {'sources': [item for item in protocol['sources'] if item['id'] in wanted]}
    source_receipts = identity.source_receipts(scoped, events)
    original = {row['id']: row for row in load_json(LEGAL_MANIFEST)['source_receipts']}
    if any(original[row['id']] != row for row in source_receipts):
        raise ValueError('Изменились первичные документы о переходах')
    bridge = successor.IdentityBridge.read(MOVES)
    legal_by_id = events.set_index('id', verify_integrity=True)
    for row in targets.itertuples(index=False):
        event = legal_by_id.loc[row.event_id]
        move = bridge.by_old[row.security_id]
        if (not event.known_at_utc < row.signal_at_utc or event.known_at_utc != row.known_at_utc
                or event.first_safe_new_session != row.first_safe_new_session or event.ticker != row.provider_ticker
                or event.old != row.security_id or event.new != row.successor_security_id
                or event.new != move.new_id or move.first_session != row.first_safe_new_session.date()
                or bridge.issue(row.signal_date.date(), row.security_id) != event.new):
            raise ValueError(f'Расходится датированный переход {row.event_id}')
    return source_receipts


def archive_frame(raw_path, requested):
    capture = load_json(SNAPSHOT)
    parquet = pq.ParquetFile(raw_path)
    with raw_path.open('rb') as stream:
        digest = file_digest(stream, 'sha256').hexdigest()
    if (digest != capture['sha256'] or raw_path.stat().st_size != capture['bytes']
            or parquet.metadata.num_rows != capture['raw_rows']):
        raise ValueError('Изменился полный снимок Johnbrick')
    stamps = requested.get_level_values('date')
    tickers = requested.get_level_values('ticker').unique().tolist()
    raw = pd.read_parquet(raw_path, columns=[*BAR_INDEX, 'source', *BAR_COLS],
                          filters=[('date', '>=', stamps.min()), ('date', '<=', stamps.max()),
                                   ('ticker', 'in', tickers)])
    return raw.set_index(list(BAR_INDEX), verify_integrity=True).loc[requested, ['source', *BAR_COLS]]


def csv_bytes(archive):
    return archive.to_csv(float_format='%.17g', date_format='%Y-%m-%d', lineterminator='\n').encode('utf-8')


def frozen_archive(requested, verify_raw=None):
    archive = pd.read_csv(EXTRACT, parse_dates=['date'], float_precision='round_trip').set_index(
        list(BAR_INDEX), verify_integrity=True)
    if not archive.index.equals(requested) or tuple(archive.columns) != ('source', *BAR_COLS):
        raise ValueError('Компактная выдержка не повторяет точные ключи')
    if verify_raw is not None and csv_bytes(archive_frame(verify_raw, requested)) != EXTRACT.read_bytes():
        raise ValueError('Выдержка не совпадает с полным проверенным снимком')
    return archive


def table_keys(path, targets, columns=()):
    keys = sorted(set(targets.security_id) | set(targets.successor_security_id))
    dates = sorted(set(targets.signal_date))
    frame = pd.read_parquet(path, columns=['signal_date', 'security_id', *columns],
                            filters=[('signal_date', 'in', dates), ('security_id', 'in', keys)])
    return frame.set_index(['signal_date', 'security_id'], verify_integrity=True)


def release_checks(report, targets):
    admissions = table_keys(ADMISSIONS, targets, ['provider_ticker', 'signal_at_utc'])
    windows = table_keys(WINDOWS, targets, ['provider_ticker', 'first_session'])
    old_s03 = table_keys(LEGACY, targets)
    published = table_keys(RELEASED, targets)
    tape, _ = readiness.source_tape(readiness.FIRST, readiness.LAST, load_json(readiness.checks.RULE))
    trading = tape[7]
    results = {}
    for row in targets.itertuples(index=False):
        old = row.signal_date, row.security_id
        new = row.signal_date, row.successor_security_id
        execution = pd.Timestamp(report[row.signal_date.date().isoformat()]['execution']).date()
        if (old not in admissions.index or old not in windows.index or new in admissions.index or new in windows.index
                or any(old in catalog.index or new in catalog.index for catalog in (old_s03, published))
                or admissions.at[old, 'signal_at_utc'] != row.signal_at_utc
                or admissions.at[old, 'provider_ticker'] != row.provider_ticker
                or windows.at[old, 'first_session'] != row.first_session
                or windows.at[old, 'provider_ticker'] != row.provider_ticker
                or (execution, new[1]) in trading):
            raise ValueError(f'Изменились исходные допуски, признаки или торговые ключи {old}')
        results[old] = {'execution_date': execution.isoformat(),
                        'old_admission_and_253_window_present': True,
                        'successor_admission_and_253_window_present': False,
                        'any_legacy_s03_row_for_old_or_successor': False,
                        'any_released_s03_row_for_old_or_successor': False,
                        'old_execution_trade_key': (execution, old[1]) in trading,
                        'successor_execution_trade_key': False}
    return results


def check_barriers(symbols, requested):
    frozen_inputs = {row['path']: row for row in load_json(BROAD_MANIFEST)['inputs']}
    receipts = []
    for original, copy in ((features.FLAGS, FLAG_ARCHIVE), (features.EXITS, EXIT_ARCHIVE)):
        pinned = frozen_inputs[original.relative_to(ROOT).as_posix()]
        content = decompress(copy.read_bytes())
        if (len(content) != pinned['bytes'] or sha256(content).hexdigest() != pinned['sha256']):
            raise ValueError(f'Изменился исходный реестр барьеров {original.name}')
        rows = pd.read_csv(BytesIO(content), usecols=['ticker'])
        scoped = rows.ticker.isin(symbols)
        if scoped.any():
            raise ValueError(f'Требуется разбор барьеров в {original.name}')
        receipts.append(pinned | {'rows': len(rows), 'matching_ticker_rows': int(scoped.sum())})
    blocks = pd.read_csv(features.BLOCKS, parse_dates=['date'],
                         usecols=['archive_ticker', 'date', 'ordinary_bar_admitted'])
    excluded = blocks.loc[~blocks.ordinary_bar_admitted].set_index(['archive_ticker', 'date'])
    hits = excluded.index.isin(requested)
    if hits.any():
        raise ValueError('Есть пересечение с исходным карантином дневных свечей')
    receipts.append(file_info(features.BLOCKS) | {'rows': len(blocks), 'matching_blocked_days': int(hits.sum())})
    return receipts


def close_features_21(prices):
    close = prices[-22:]
    returns = close[1:] / close[:-1] - 1
    return {'momentum_21': float(close[-1] / close[0] - 1),
            'volatility_21_annualized': float(returns.std(ddof=1) * np.sqrt(252))}


def compare_features(report, targets, dates_per_window, requested, archive):
    dates, symbols = sorted(set(targets.signal_date)), sorted(set(targets.provider_ticker))
    broad = pd.read_parquet(BROAD, columns=['signal_date', 'archive_ticker', 'signal_archive_source', *NAMES],
                            filters=[('signal_date', 'in', dates), ('archive_ticker', 'in', symbols)]).set_index(
                                ['archive_ticker', 'signal_date'], verify_integrity=True)
    warm = pd.read_parquet(WARMUP, columns=['provider_ticker', 'session_date', features.PRICE, 'source',
                                           'assumed_available_at_utc'],
                           filters=[('provider_ticker', 'in', symbols),
                                    ('session_date', '>=', requested.get_level_values('date').min()),
                                    ('session_date', '<=', dates[-1])]).set_index(
                                        ['provider_ticker', 'session_date'], verify_integrity=True)
    published_clock = pd.read_csv(SESSIONS, usecols=['session_date', 'daily_bar_available_at_utc'],
                                   parse_dates=['session_date']).set_index('session_date', verify_integrity=True)
    clock = pd.to_datetime(published_clock.daily_bar_available_at_utc, utc=True)
    rows = []
    for q in targets.itertuples(index=False):
        key = q.signal_date, q.security_id
        trading_days = dates_per_window[key]
        ticker = q.provider_ticker
        now = archive.loc[ticker].loc[trading_days]
        old = warm.loc[ticker].loc[trading_days]
        expected = broad.loc[(ticker, q.signal_date)]
        available = old.assumed_available_at_utc
        if (not clock.loc[trading_days].eq(available).all() or not available.le(q.signal_at_utc).all()
                or now.source.isna().any() or not now.source.eq(expected.signal_archive_source).all()
                or not np.isfinite(old[features.PRICE]).all() or not old[features.PRICE].gt(0).all()
                or not np.isfinite(now.adj_close).all() or not now.adj_close.gt(0).all()):
            raise ValueError(f'Нарушена связка окна, поставщика или даты {ticker}/{q.signal_date}')

        adjusted, replay = now.adj_close.to_numpy(), old[features.PRICE].to_numpy()
        archive_sources = now.source.map(features.SOURCE_CODES).to_numpy()[:, None]
        replay_sources = old.source.map(features.SOURCE_CODES).to_numpy()[:, None]
        archive_bars = [now[k].to_numpy()[:, None] for k in BAR_COLS] + [archive_sources]
        reconstructed = close_features_21(adjusted) | {field: float(value[0]) for field, value in
                        features.candle_features(archive_bars).items() if field in NAMES}
        gated = features.candle_features(archive_bars, replay[:, None], replay_sources)
        normalized, saved = adjusted / adjusted[-1], replay / replay[-1]
        matches = np.isclose(normalized, saved, rtol=RTOL, atol=0) & (archive_sources[:, 0] == replay_sources[:, 0])
        value_diff = {}
        for field in NAMES:
            value, baseline = reconstructed[field], float(expected[field])
            finite = np.isfinite(value) and np.isfinite(baseline)
            value_diff[field] = {
                'computed': value if np.isfinite(value) else None,
                'broad_s03': baseline if np.isfinite(baseline) else None,
                'absolute_difference': abs(value - baseline) if finite else None,
                'matches_published_tolerance': bool(finite and np.isclose(value, baseline, rtol=RTOL, atol=ATOL)),
            }
        rows.append({
            'signal_date': q.signal_date.date().isoformat(), 'ticker': ticker, 'prior_cusip': q.security_id,
            'active_cusip': q.successor_security_id, 'identity_public_at_utc': q.known_at_utc.isoformat(),
            'active_first_session': q.first_safe_new_session.date().isoformat(), 'signal_at_utc': q.signal_at_utc.isoformat(),
            'existing_253_start': q.first_session.date().isoformat(),
            'first_of_64': trading_days[0].date().isoformat(), 'last_of_64': trading_days[-1].date().isoformat(),
            'latest_assumed_bar_available_at_utc': available.max().isoformat(), 'source': expected.signal_archive_source,
            'normalized_close_and_vendor_matches': int(matches.sum()),
            'normalized_close_max_relative_difference': float(np.max(np.abs(normalized / saved - 1))),
            'mismatched_reference_sessions': [day.date().isoformat() for day in trading_days[~matches]],
            'old_warmup_21_close_features': close_features_21(replay),
            'relative_volume_20_passes_existing_warmup_gate': bool(np.isfinite(gated['relative_volume_20'][0])),
            'atr_14_pct_passes_existing_warmup_gate': bool(np.isfinite(gated['atr_14_pct'][0])),
            'features': value_diff, **report[key],
        })
    return rows


def calculate(raw_path=None):
    published, targets, _, windows, requested = scope()
    capture = load_json(SNAPSHOT)
    pinned_protocol = file_info(PROTOCOL)
    original_archive, = (row for row in load_json(BROAD_MANIFEST)['inputs']
                         if row['path'] == features.PRICES.relative_to(ROOT).as_posix())
    if (pinned_protocol['sha256'] != PROTOCOL_SHA
            or original_archive['sha256'] != capture['original_s03_sha256']
            or original_archive['sha256'] == capture['sha256']):
        raise ValueError('Расходится исходный протокол или винтаж архива')
    if version('exchange-calendars') != '4.13.3':
        raise ValueError('Ожидался календарь exchange-calendars 4.13.3')
    raw_legal = legal_moves(targets)
    metadata = release_checks(published, targets)
    barriers = check_barriers(set(targets.provider_ticker), requested)
    archive = frozen_archive(requested, raw_path)
    result = compare_features(metadata, targets, windows, requested, archive)
    counts = {}
    for name in NAMES:
        field = [row['features'][name] for row in result]
        counts[name] = {'calculated': sum(x['computed'] is not None for x in field),
                        'matches_broad_s03': sum(x['matches_published_tolerance'] for x in field),
                        'max_absolute_difference': max((x['absolute_difference'] for x in field
                                                       if x['absolute_difference'] is not None), default=None)}
    paths = (BASE, QUARANTINE, LEGAL, LEGAL_MANIFEST, MOVES, SESSIONS, ADMISSIONS, WINDOWS, WARMUP,
             BROAD, BROAD_MANIFEST, LEGACY, RELEASED, SNAPSHOT, EXTRACT, FLAG_ARCHIVE, EXIT_ARCHIVE,
             Path(features.__file__), Path(identity.__file__), Path(__file__))
    return {
        'inputs': [pinned_protocol, *map(file_info, paths)], 'legal_sources': raw_legal, 'barriers': barriers,
        'calendar_version': version('exchange-calendars'), 'original_s03_input': original_archive,
        'source_snapshot': capture, 'unique_archive_ticker_days': len(requested), 'target_count': len(result),
        'every_64_window_after_cusip_effective': True,
        'normalized_close_vendor_matches': sum(row['normalized_close_and_vendor_matches'] for row in result),
        'normalized_close_vendor_comparisons': N * len(result), 'feature_comparison': counts,
        'old_253_windows_start_before_cusip_effective': sum(
            row['existing_253_start'] < row['active_first_session'] for row in result),
        'old_execution_trade_keys': sum(row['old_execution_trade_key'] for row in result),
        'successor_execution_trade_keys': sum(row['successor_execution_trade_key'] for row in result),
        'successor_admissions_and_execution_recovered': 0,
        'scope': 'diagnostic_features_only_no_change_to_admissions_labels_or_execution',
        'by_key': result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--archive', type=Path, help='проверить исходный снимок от 28.11.2026')
    args = parser.parse_args()
    content = json.dumps(calculate(args.archive), ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.check:
        if content != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Квитанция признаков AVGO и TPR расходится\n')
        print('Повторились 14 связок, 896 отношений и четыре признака по каждому ключу')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
