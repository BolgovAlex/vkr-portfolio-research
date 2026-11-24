"""Check dense pre-origin prices and V1 event evidence for the unchanged 268-issue M03 roster."""

import argparse
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json

OUT = ROOT / 'research/completion/m05_broad_source_audit'
CASH_OVERLAY = OUT / 'cash_overlay.csv'
ORIGIN = '2019-12-31'
CLOSES = 253
ROSTER = ROOT / 'research/completion/wide_2020_first_trade.json'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
S02 = ROOT / 'research/data_foundation/s02/admissions.parquet'
S02_MANIFEST = S02.with_name('run.json')
ANCHORS = ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
PRICES = ROOT / 'data/release_v1/prices'
BARS = PRICES / 'daily_panel.parquet'
EVENTS = PRICES / 'events.csv.gz'
SOURCES = PRICES / 'source_register.csv'
V1_MANIFEST = PRICES / 'component_manifest.json'
OHLC = ['open_provider', 'high_provider', 'low_provider', 'close_provider']


def source_inputs():
    receipt = [file_info(path) for path in (ROSTER, CALENDAR, S02, S02_MANIFEST, ANCHORS,
                                           BARS, EVENTS, SOURCES, V1_MANIFEST)]
    by_file = {row['path']: row for row in receipt}
    s02_meta = load_json(S02_MANIFEST)
    path = S02.relative_to(ROOT).as_posix()
    assert by_file[path]['sha256'] == s02_meta['outputs'][path]
    v1 = load_json(V1_MANIFEST)
    v1_evidence = {item['path']: item for item in v1['files'].values()}
    for path in (BARS, EVENTS, SOURCES):
        relative = path.relative_to(ROOT).as_posix()
        assert by_file[relative] == v1_evidence[relative]
    return receipt


def donor_support(return_dates, unsupported_dates):
    assert unsupported_dates <= set(return_dates)
    invalid = return_dates.isin(unsupported_dates)
    edges = np.flatnonzero(np.diff(np.r_[False, ~invalid, False]))
    segments = list(zip(edges[::2], edges[1::2], strict=True))
    begin, end = max(segments, key=lambda bounds: bounds[1] - bounds[0], default=(0, 0))
    return {
        'unmatched_cash_event_dates': len(unsupported_dates),
        'max_consecutive_without_v1_unmatched_cash': int(end - begin),
        'longest_segment_first_return_date': return_dates[begin] if end else None,
        'longest_segment_last_return_date': return_dates[end - 1] if end else None,
        'blocks': {str(width): {'price_only': len(return_dates) - width + 1,
                               'without_any_v1_unmatched_cash_event': int((~np.lib.stride_tricks.sliding_window_view(
                                   invalid, width).any(axis=1)).sum())}
                   for width in (21, 63, 252)},
    }


def minimum_cash_gaps(close_dates, unmatched_events):
    event_rows = pd.DataFrame(unmatched_events)
    return_dates = close_dates[1:]
    per_session = event_rows.groupby('date').size().reindex(return_dates, fill_value=0).to_numpy()
    result = {}
    for width in (21, 63):
        gaps = np.lib.stride_tricks.sliding_window_view(per_session, width).sum(axis=1)
        first = int(np.argmin(gaps))
        last = first + width - 1
        result[str(width)] = {
            'minimum_unmatched_cash_rows': int(gaps[first]),
            'number_of_minimum_starts': int(np.count_nonzero(gaps == gaps[first])),
            'start_base_close': close_dates[first],
            'first_return_date': return_dates[first],
            'last_return_date': return_dates[last],
        }
        if width == 21:
            rows = event_rows.loc[event_rows.date.between(return_dates[first], return_dates[last])]
            assert len(rows) == gaps[first]
            result[str(width)]['unmatched_event_keys'] = rows.sort_values(['date', 'security_id']).to_dict('records')
    return result


def cash_overlay_support(path, close_dates, unmatched_events, unmatched_terms):
    overlay = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert not overlay.duplicated(['security_id', 'ex_date']).any()
    reviewed = set()
    for item in overlay.itertuples(index=False):
        key = item.security_id, item.ex_date
        event = unmatched_terms[key]
        assert item.ticker == event.source_symbol
        assert item.pay_date == event.payment_date
        assert item.declared_date < item.ex_date < item.record_date < item.pay_date <= ORIGIN
        amount = Decimal(item.amount_usd)
        assert amount == Decimal(str(event.cash_amount_independent))
        assert amount.quantize(Decimal('.001'), rounding=ROUND_HALF_UP) == Decimal(str(event.nominal_amount))
        assert item.issuer_source.startswith('https://') and item.ex_date_source.startswith('https://')
        reviewed.add(key)
    left = [row for row in unmatched_events if (row['security_id'], row['date']) not in reviewed]
    assert len(unmatched_events) - len(left) == len(overlay)
    dates = {row['date'] for row in left}
    support = donor_support(close_dates[1:], dates)
    invalid = close_dates[1:].isin(dates)
    starts = {}
    for width in (21, 63):
        valid = np.flatnonzero(~np.lib.stride_tricks.sliding_window_view(invalid, width).any(axis=1))
        starts[str(width)] = [{'base_close': close_dates[index], 'first_return': close_dates[index + 1],
                               'last_return': close_dates[index + width]} for index in valid]
    return {'source': file_info(path.resolve()), 'original_terms_retained_in_v1': True,
            'reviewed_event_count': len(reviewed), 'remaining_unmatched_cash_event_count': len(left),
            'terms': overlay.to_dict('records'), **support, 'supported_starts': starts}


def build(overlay_path):
    roster = load_json(ROSTER)['roster']
    assert roster == sorted(set(roster)) and len(roster) == 268
    calendar = pd.read_csv(CALENDAR, usecols=['date', 'daily_bar_available_at_utc']).set_index(
        'date', verify_integrity=True)
    assert calendar.index.is_monotonic_increasing
    dates = calendar.loc[:ORIGIN].tail(CLOSES).index
    assert len(dates) == CLOSES and dates[-1] == ORIGIN
    first = dates[0]
    selection = [('signal_date', '==', pd.Timestamp(ORIGIN))]
    ids = pd.read_parquet(S02, filters=selection).set_index('security_id', verify_integrity=True).loc[roster]
    for name in ('membership_available_at_utc', 'cusip_known_at_utc', 'ticker_known_at_utc'):
        assert ids[name].le(ids.signal_at_utc).all(), name
    assert ids.signal_at_utc.nunique() == 1
    signal = ids.signal_at_utc.iat[0]
    available = pd.to_datetime(calendar.loc[dates, 'daily_bar_available_at_utc'], utc=True, format='mixed')
    assert available.le(signal).all()
    anchors = pd.read_parquet(ANCHORS, filters=selection).set_index('security_id', verify_integrity=True).loc[roster]
    assert anchors.nominal_mark_admitted.all()
    assert anchors.latest_anchor_published_at_utc.le(anchors.signal_at_utc).all()
    assert anchors.source_symbol.eq(ids.ticker).all() and anchors.signal_at_utc.eq(ids.signal_at_utc).all()

    filters = [('date', '>=', first), ('date', '<=', ORIGIN), ('source_symbol', 'in', ids.ticker.tolist())]
    columns = ['date', 'security_id', 'source_symbol', 'provider_symbol', 'source_kind', 'volume', *OHLC]
    bars = pd.read_parquet(BARS, columns=columns, filters=filters)
    bars['valid'] = (np.isfinite(bars[OHLC]).all(axis=1) & bars[OHLC].gt(0).all(axis=1)
                     & bars.volume.gt(0) & np.isfinite(bars.volume)
                     & bars.high_provider.ge(bars[OHLC].max(axis=1) - 1e-6)
                     & bars.low_provider.le(bars[OHLC].min(axis=1) + 1e-6)
                     & bars.source_kind.eq('yahoo_1d'))
    key_columns = ['security_id', 'source_symbol', 'provider_symbol']
    series = {key: group.set_index('date', verify_integrity=True)
              for key, group in bars.groupby(key_columns, sort=False)}
    event_cols = [*key_columns, 'event_date', 'event_type', 'cash_match', 'payment_date',
                  'cash_amount_independent', 'nominal_amount']
    terms = pd.read_csv(EVENTS, usecols=event_cols, low_memory=False)
    terms = terms.loc[terms.event_date.gt(first) & terms.event_date.le(ORIGIN)]
    events = {key: group for key, group in terms.groupby(key_columns, sort=False)}
    register = pd.read_csv(SOURCES, dtype=str, keep_default_na=False).set_index('source_symbol', verify_integrity=True)
    rows, unmatched_by_issue, unmatched_events = [], {}, []
    unmatched_terms = {}
    for item in ids.itertuples():
        anchor = anchors.loc[item.Index]
        key = (anchor.v1_security_id, item.ticker, item.provider_ticker)
        price = series.get(key)
        valid = int(price.valid.reindex(dates, fill_value=False).sum()) if price is not None else 0
        origin_close = (float(np.round(price.at[ORIGIN, 'close_provider'] * anchor.provider_to_nominal_scale, 2))
                        if price is not None and ORIGIN in price.index else None)
        selected = events.get(key, terms.iloc[:0])
        cash = selected.loc[selected.event_type.eq('dividends')]
        unresolved = cash.loc[cash.cash_match.ne(True)]
        unmatched_by_issue[item.Index] = set(unresolved.event_date)
        for event in unresolved.itertuples(index=False):
            event_key = item.Index, event.event_date
            assert event_key not in unmatched_terms
            unmatched_terms[event_key] = event
        unmatched_events.extend({'date': day, 'security_id': item.Index, 'ticker': item.ticker}
                                for day in unresolved.event_date)
        rows.append({
            'security_id': item.Index, 'ticker': item.ticker, 'provider_ticker': item.provider_ticker,
            'v1_security_id': anchor.v1_security_id,
            'oldest_s02_identity_anchor': item.oldest_anchor.date().isoformat(),
            'origin_basis_last_published_at_utc': anchor.latest_anchor_published_at_utc.isoformat(),
            'legacy_archive_sha256': register.at[item.ticker, 'source_sha256'],
            'identity_anchor_by_history_start': bool(item.oldest_anchor <= pd.Timestamp(first)),
            'positive_valid_yahoo_ohlcv_sessions': valid,
            'nominal_origin_close_matches_s04': origin_close == anchor.close_nominal_candidate_usd,
            'provider_basis_events': int(selected.event_type.eq('splits').sum()),
            'provider_cash_events': len(cash), 'cash_events_without_v1_match': len(unresolved),
        })
    frame = pd.DataFrame(rows)
    assert frame.legacy_archive_sha256.str.fullmatch(r'[0-9a-f]{64}').all()
    complete = (frame.identity_anchor_by_history_start & frame.positive_valid_yahoo_ohlcv_sessions.eq(CLOSES)
                & frame.nominal_origin_close_matches_s04)
    source_returns = dates[1:]
    unsupported_dates = set().union(*unmatched_by_issue.values())
    full_support = donor_support(source_returns, unsupported_dates)
    first_12 = roster[:12]
    fixed_pilot_support = donor_support(source_returns, set().union(*(unmatched_by_issue[key] for key in first_12)))
    clear_issues = frame.loc[frame.cash_events_without_v1_match.eq(0), 'security_id']
    diagnostic_support = donor_support(source_returns, set().union(*(unmatched_by_issue[key] for key in clear_issues)))
    assert complete.all(), 'Full-roster window fails the declared OHLCV and origin-basis checks'
    overlay_support = cash_overlay_support(overlay_path, dates, unmatched_events, unmatched_terms)
    summary = {
        'scope': 'Pre-origin data availability audit. No simulations, forecast labels, or trade admissions.',
        'signal_at_utc': signal.isoformat(), 'first_close': first, 'last_close': ORIGIN,
        'close_sessions': len(dates), 'one_session_source_returns': len(source_returns), 'pit_roster': len(frame),
        'exact_link_positive_ohlcv_and_origin_basis': int(complete.sum()),
        'in_window_provider_basis_events': int(frame.provider_basis_events.sum()),
        'cash_events': int(frame.provider_cash_events.sum()),
        'cash_events_without_v1_match': int(frame.cash_events_without_v1_match.sum()),
        'issues_with_cash_events_without_v1_match': int(frame.cash_events_without_v1_match.gt(0).sum()),
        'sessions_with_cash_events_without_v1_match': len(unsupported_dates),
        'issues_without_flagged_cash_events': int(frame.cash_events_without_v1_match.eq(0).sum()),
        'fixed_full_roster_moving_block_support': full_support,
        'full_roster_minimum_unmatched_cash_repair_targets': minimum_cash_gaps(dates, unmatched_events),
        'full_roster_after_reviewed_cash_overlay': overlay_support,
        'fixed_first_12_moving_block_support': {'security_ids': first_12, **fixed_pilot_support},
        'diagnostic_subset_moving_block_support': {'rows': len(clear_issues),
                                                   'portfolio_selection_changed': False, **diagnostic_support},
        'limits': [
            'Source quote vintages are retrospective. S02 dates and the origin S04 scale are audited as of the signal.',
            'V1 cash-match flags describe source evidence. No strict cash settlement or held-right readiness is inferred.',
            'The full roster stays intact. Block counts without unmatched cash describe pre-origin archive diagnostics.',
            'The first observed Close initializes the window. No return or event is paired to a time before that Close.',
        ],
    }
    return frame, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--cash-overlay', type=Path, default=CASH_OVERLAY)
    args = parser.parse_args()
    inputs = source_inputs()
    frame, summary = build(args.cash_overlay)
    table = frame.to_csv(index=False, lineterminator='\n').encode()
    summary['inputs'] = inputs
    summary['code'] = file_info(Path(__file__))
    summary['coverage_csv_sha256'] = sha256(table).hexdigest()
    result = (json.dumps(summary, indent=2, ensure_ascii=False) + '\n').encode()
    OUT.mkdir(parents=True, exist_ok=True)
    for name, payload in [('coverage.csv', table), ('verification.json', result)]:
        path = OUT / name
        if args.check:
            assert path.read_bytes() == payload, path
        else:
            path.write_bytes(payload)
    print(summary['pit_roster'], summary['close_sessions'], summary['cash_events_without_v1_match'],
          summary['fixed_full_roster_moving_block_support'])


if __name__ == '__main__':
    main()
