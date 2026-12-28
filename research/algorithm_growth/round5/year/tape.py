"""Build auditable full-year 2020 nominal tape from dated S04 anchors."""

from types import SimpleNamespace

import numpy as np
import pandas as pd


FIRST = pd.Timestamp('2019-12-31')
LAST = pd.Timestamp('2020-12-31')
MAX_ANCHOR_TICK_ERROR = .0100001
BASIS = ['signal_date', 'security_id', 'date']
BAR_FIELDS = ['open', 'high', 'low', 'close']


def read_panel(archive, flags, symbols):
    filters = [('date', '>=', FIRST), ('date', '<=', LAST), ('ticker', 'in', sorted(symbols))]
    columns = ['date', 'ticker', 'source', 'volume', *BAR_FIELDS, 'stock_splits', 'dividends']
    raw = pd.read_parquet(archive, columns=columns, filters=filters)
    raw = raw.loc[raw.source.eq('yahoo') & np.isfinite(raw[BAR_FIELDS + ['volume']]).all(axis=1)
                  & raw[BAR_FIELDS + ['volume']].gt(0).all(axis=1)]
    raw = raw.loc[(raw.high >= raw[BAR_FIELDS].max(axis=1) - 1e-6)
                  & (raw.low <= raw[BAR_FIELDS].min(axis=1) + 1e-6)]
    halts = pd.read_csv(flags, usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    raw = raw.merge(halts.assign(archive_halt=True), on=['date', 'ticker'], how='left', validate='1:1')
    raw = raw.loc[raw.archive_halt.isna()].drop(columns='archive_halt')
    return raw.rename(columns={'ticker': 'source_symbol'})


def read_events(base, corrected):
    lookup = pd.read_parquet(base, filters=[('date', '>=', FIRST), ('date', '<=', LAST)]).set_index(BASIS)
    update = pd.read_parquet(corrected, filters=[('date', '>=', FIRST), ('date', '<=', LAST)]).set_index(BASIS)
    if len(update):
        assert update.index.isin(lookup.index).all() and lookup.index.is_unique and update.index.is_unique
        lookup.loc[update.index, update.columns] = update
    return lookup.reset_index()


def candidate_paths(s04, blocks, calendar, data, events):
    anchors = s04.merge(data.rename(columns={'date': 'signal_date'})[['signal_date', 'source_symbol', 'close']],
                        on=['signal_date', 'source_symbol'], how='left', validate='m:1')
    anchor_error = ((anchors.close * anchors.provider_to_nominal_scale).round(2)
                    - anchors.close_nominal_candidate_usd).abs()
    certified = anchors.loc[anchor_error <= MAX_ANCHOR_TICK_ERROR].drop(columns='close')
    sessions = calendar.session_date.to_numpy(dtype='datetime64[ns]')
    group = certified.merge(blocks, on=['signal_date', 'next_scheduled_session'], validate='m:1')
    starts = np.searchsorted(sessions, group.next_scheduled_session)
    stops = np.searchsorted(sessions, group.end, side='right')
    sizes = stops - starts
    assert min(sizes) > 0
    indices = np.repeat(np.arange(len(group)), sizes)
    offset = np.arange(sizes.sum()) - np.repeat(np.r_[0, np.cumsum(sizes)[:-1]], sizes)
    path = group.iloc[indices].assign(date=sessions[starts[indices]+offset])
    path = path.merge(data, on=['date', 'source_symbol'], how='left', validate='m:1')
    action_fields = ['split_ratio', 'cash_usd', 'payable_on', 'basis_failure', 'cash_failure', 'event_status', 'event_evidence']
    path = path.merge(events[BASIS + action_fields], on=BASIS, how='left', validate='1:1')
    if (path.dividends.gt(0) & path.event_status.isna()).any():
        raise ValueError('Market archive contains a cash event outside the dated S04 event register')
    path = path.sort_values(BASIS)
    ratio = path.split_ratio.fillna(1.)
    split_matched = path.stock_splits.fillna(0).eq(0) | np.isclose(path.stock_splits.fillna(0), ratio)
    basis_failure = path.basis_failure.eq(True) | ~split_matched
    grouped = [path.signal_date, path.security_id]
    cumulative = ratio.groupby(grouped, sort=False).cumprod()
    unknown_basis = basis_failure.groupby(grouped, sort=False).cummax()
    path['nominal_close_candidate_usd'] = (path.close * path.provider_to_nominal_scale.round(5) / cumulative).round(2)
    path.loc[unknown_basis, 'nominal_close_candidate_usd'] = np.nan
    path['quote_status'] = np.where(path.nominal_close_candidate_usd.notna(), 'reconstructed_nominal_archive_close',
                                    'unresolved_archive_close_or_basis')
    chosen = path.sort_values(BASIS).drop_duplicates(['date', 'security_id'], keep='last')
    metrics = {'s04_anchors': len(anchors), 'matched_archive_anchors': len(certified),
               'marks_built': int(chosen.nominal_close_candidate_usd.notna().sum()),
               'marks_missing': int(chosen.nominal_close_candidate_usd.isna().sum())}
    return chosen, metrics


def action_tape(path, overlay):
    event = path.loc[path.event_status.notna()]
    acts = {}
    for row in event.itertuples(index=False):
        acts.setdefault(row.date.date(), {})[row.security_id] = row
    for row in overlay['actions']:
        stamp = pd.Timestamp(row['ex_date'])
        if FIRST < stamp <= LAST:
            key = row['security_id']
            acts.setdefault(stamp.date(), {})[key] = SimpleNamespace(
                security_id=key, basis_failure=False, cash_failure=False, split_ratio=1.,
                cash_usd=row['amount_usd'], payable_on=pd.Timestamp(row['payable']),
                event_status=row['status'], event_evidence=row['issuer'])
    return acts


def build(*, archive, halts, risk_inputs, market_inputs, trade_dates, overlay, instrument):
    dates = pd.read_csv(risk_inputs / 'sessions.csv', parse_dates=['session_date'])
    dates = dates.loc[dates.session_date.between(FIRST, LAST)].copy()
    clocks = {row.session_date.date(): pd.Timestamp(row.close_at_utc) for row in dates.itertuples(index=False)}
    signal_list = dates.loc[dates.monthly_signal_at_utc.notna(), 'session_date']
    next_date = dates.session_date.shift(-1).set_axis(dates.session_date)
    groups = pd.DataFrame({'signal_date': signal_list, 'next_scheduled_session': signal_list.map(next_date)})
    groups = groups.dropna()
    groups['end'] = groups.next_scheduled_session.shift(-1).fillna(LAST)
    records = pd.read_parquet(risk_inputs / 'nominal_signal_marks.parquet',
                              filters=[('signal_date', '>=', FIRST), ('signal_date', '<', LAST)])
    records = records[records.nominal_mark_admitted].sort_values(['signal_date', 'security_id'])
    assert (pd.to_datetime(records.latest_anchor_published_at_utc, utc=True, format='mixed')
            <= pd.to_datetime(records.signal_at_utc, utc=True, format='mixed')).all()
    records['signal_at_utc'] = pd.to_datetime(records.signal_at_utc, utc=True, format='mixed')
    panel = read_panel(archive, halts, set(records.source_symbol))
    events = read_events(risk_inputs / 'development_path_events.parquet', market_inputs / 'dividend_corrections.parquet')
    path, metrics = candidate_paths(records, groups, dates, panel, events)
    marks = path.set_index(['date', 'security_id']).sort_index()[['nominal_close_candidate_usd', 'quote_status']]
    gaps = pd.read_csv(market_inputs / 's04_nonterminal_bar_gaps.csv', parse_dates=['date'])
    for gap in gaps.loc[gaps.date.between(FIRST, LAST)].dropna(subset=['cta_consolidated_close_usd']).itertuples():
        key = (gap.date, gap.security_id)
        if key in marks.index and pd.isna(marks.at[key, 'nominal_close_candidate_usd']):
            marks.loc[key] = [gap.cta_consolidated_close_usd, 'released_cta_missing_close']
    volume = pd.read_csv(market_inputs / 'daily_volume_matches.csv.gz', parse_dates=['day'])
    mask = volume.loc[volume.day.between(FIRST, LAST)]
    tradeable = {(r.day.date(), r.security_id) for r in mask.itertuples(index=False)}
    blocked_rows = pd.read_csv(market_inputs / 'known_execution_halts.csv')
    blocked = {(pd.Timestamp(r.date).date(), r.security_id)
               for r in blocked_rows.itertuples(index=False) if r.blocks_close}
    settlements = pd.read_csv(trade_dates, parse_dates=['trade_date', 'candidate_first_open_with_proceeds'])
    settlements = settlements.loc[settlements.trade_date.between(FIRST, LAST)]
    proceeds = {row.trade_date.date(): row.candidate_first_open_with_proceeds.date()
                for row in settlements.itertuples(index=False)}
    decisions = {stamp.date(): group for stamp, group in records.groupby('signal_date')}
    universe = [instrument(key, key) for key in sorted(records.security_id.unique())]
    return (marks, action_tape(path, overlay), decisions, clocks, proceeds, {}, blocked, tradeable, universe, ()), metrics


CONTINUITY = 'research/stages/s04/cash_continuity/exits'
CONTINUITY_SHA = {
    'continuation_marks.csv': 'a100f8294f25c5409beba9688dac8bc9ca21797bf4f5a223f652680b949f4ed2',
    'continuation_events.csv': '0e316bf4f8f8b2d9c4f67170bf05df73d9bdd02d4f37091be5a1fafb46a57b2e',
    'exit_execution.csv': '0e0c10adff78f8b56653c254d948b3d2f26aab14a9155aa9bb807ab96171b085',
}


def continuation(tape, sources, signals):
    marks, actions, decisions, clocks, releases, quotes, halts, trade, instruments, files = tape
    date_key = ['date', 'security_id']
    permitted = {item.instrument_id for item in instruments}
    extensions = pd.read_csv(sources['continuation_marks.csv'], parse_dates=['date', 'signal_date'])
    extensions = extensions.loc[extensions.date.between(FIRST, LAST) & extensions.security_id.isin(permitted)]
    anchor = pd.read_parquet(signals, columns=['signal_date', 'security_id', 'signal_at_utc'])
    dated = extensions.merge(anchor, on=['signal_date', 'security_id'], validate='m:1')
    assert len(dated) == len(extensions)
    assert pd.to_datetime(dated.latest_anchor_published_at_utc, utc=True, format='mixed').le(
        pd.to_datetime(dated.signal_at_utc, utc=True, format='mixed')).all()
    extensions = extensions.set_index(date_key, verify_integrity=True)
    assert extensions.index.intersection(marks.index).empty
    marks = pd.concat([marks, extensions[marks.columns]]).sort_index()
    events = pd.read_csv(sources['continuation_events.csv'], parse_dates=['date', 'payable_on'])
    selected_events = events.loc[pd.MultiIndex.from_frame(events[date_key]).isin(extensions.index)]
    for row in selected_events.fillna({'event_evidence': ''}).itertuples(index=False):
        actions.setdefault(row.date.date(), {})[row.security_id] = row
    executions = pd.read_csv(sources['exit_execution.csv'], parse_dates=['date'])
    executions = executions.loc[executions.date.between(FIRST, LAST) & executions.security_id.isin(permitted)]
    supported = executions.loc[executions.sell_reference_supported & executions.positive_regular_session_volume]
    extra = {(row.date.date(), row.security_id) for row in supported.itertuples(index=False)}
    assert trade.isdisjoint(extra)
    blocked = halts | {(row.date.date(), row.security_id)
                       for row in executions.loc[executions.blocks_close].itertuples(index=False)}
    return (marks, actions, decisions, clocks, releases, quotes, blocked, trade | extra, instruments, files), {
        'documented_continuation_rows': len(extensions), 'documented_continuation_events': len(selected_events),
        'documented_exit_session_admissions': len(extra),
        'documented_exit_keys': sorted((str(day), security) for day, security in extra),
    }
