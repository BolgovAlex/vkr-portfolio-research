"""Build conditional nominal marks and holder outcomes for a next-close mode."""

from pathlib import Path
from statistics import median

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/data_foundation/s04'
PROTOCOL = OUT / 'protocol.json'
TERMS = OUT / 'primary_event_terms.csv'
MARKS = ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
BARS = ROOT / 'data/release_v1/prices/daily_panel.parquet'
EVENTS = ROOT / 'data/release_v1/prices/events.csv.gz'
SESSIONS = ROOT / 'data/release_v1/market_inputs/sessions.csv'
IDENTITIES = ROOT / 'research/stages/s02/final/identity_adjudications.csv'
DISTRIBUTIONS = ROOT / 'research/stages/s02/final/corporate_action_adjudications.csv'
KEY = ['signal_date', 'security_id']
PROVIDER = ['v1_security_id', 'source_symbol']
OHLC = [f'{field}_provider' for field in ('open', 'high', 'low', 'close')]


def sources():
    cutoff = pd.Timestamp(load_json(PROTOCOL)['development_end'])
    marks = pd.read_parquet(MARKS, columns=[*KEY, *PROVIDER, 'signal_at_utc', 'membership_accession',
                          'latest_anchor_published_at_utc', 'provider_to_nominal_scale',
                          'nominal_mark_admitted', 'next_scheduled_session'])
    signals = marks.loc[marks.nominal_mark_admitted].drop(columns='nominal_mark_admitted').sort_values(KEY)
    assert len(signals) == 31672 and not signals.duplicated(KEY).any()
    assert pd.to_datetime(signals.latest_anchor_published_at_utc, utc=True).le(
        pd.to_datetime(signals.signal_at_utc, utc=True)).all()
    assert signals.signal_date.max() == cutoff
    bars = pd.read_parquet(BARS, columns=['date', 'security_id', 'source_symbol', 'source_kind', 'volume', *OHLC],
                           filters=[('date', '<=', cutoff.strftime('%Y-%m-%d'))])
    bars['date'] = pd.to_datetime(bars.date)
    assert bars.date.max() <= cutoff
    bars = bars.loc[bars.source_kind.eq('yahoo_1d')].rename(columns={'security_id': 'v1_security_id'})
    bars['bar_ok'] = (np.isfinite(bars[[*OHLC, 'volume']]).all(axis=1) & bars[[*OHLC, 'volume']].gt(0).all(axis=1)
                      & bars.high_provider.ge(bars[OHLC].max(axis=1)-1e-6)
                      & bars.low_provider.le(bars[OHLC].min(axis=1)+1e-6))
    bars = bars[['date', *PROVIDER, 'close_provider', 'bar_ok']]
    events = pd.read_csv(EVENTS, dtype=str, keep_default_na=False).rename(
        columns={'security_id': 'v1_security_id', 'event_date': 'date'})
    events['date'] = pd.to_datetime(events.date)
    events = events.loc[events.date.le(cutoff)].copy()
    calendar = pd.read_csv(SESSIONS, dtype=str)
    calendar['date'] = pd.to_datetime(calendar.session_date)
    assert calendar.date.max() == cutoff
    special = pd.read_csv(DISTRIBUTIONS, dtype=str)
    identity = pd.read_csv(IDENTITIES, dtype=str)
    terms = pd.read_csv(TERMS, dtype=str, keep_default_na=False).rename(columns={'symbol': 'source_symbol'})
    terms['date'] = pd.to_datetime(terms.event_date)
    assert not terms.duplicated(['source_symbol', 'date', 'event_type']).any()
    return signals, bars, events, calendar, special, identity, terms, cutoff


def planned_paths(signals, calendar):
    clocks = calendar.loc[calendar.monthly_signal_at_utc.notna(), ['date']].copy()
    next_session = calendar.date.shift(-1).set_axis(calendar.date)
    clocks['entry'] = clocks.date.map(next_session)
    clocks['end'] = clocks.entry.shift(-1)
    schedule = clocks.rename(columns={'date': 'signal_date'})
    planned = signals.merge(schedule, on='signal_date', validate='many_to_one')
    matched = planned.entry.notna()
    assert planned.loc[matched, 'entry'].equals(planned.loc[matched, 'next_scheduled_session'])
    return planned


def cash_and_splits(rows, events, terms):
    fields = ['date', *PROVIDER, 'event_type', 'provider_amount', 'provider_ratio', 'payment_date',
              'cash_match', 'cash_amount_independent', 'cash_currency_independent', 'cash_source_file',
              'cash_source_sha256', 'cash_source_tier', 'cash_primary_url', 'quantity_event_primary_verified',
              'source_file', 'source_sha256']
    events = events[fields]
    counts = events.groupby(['date', *PROVIDER], sort=False).size().rename('event_count').reset_index()
    from_vendor = events.drop_duplicates(['date', *PROVIDER], keep='first').merge(
        counts, on=['date', *PROVIDER], validate='one_to_one')
    summaries = rows.merge(from_vendor, on=['date', *PROVIDER], how='left', validate='many_to_one')
    summaries = summaries.merge(terms, on=['source_symbol', 'date', 'event_type'], how='left', validate='many_to_one')
    summaries['split_ratio'] = 1.0
    summaries['cash_usd'] = 0.0
    summaries['payable_on'] = pd.NaT
    summaries['event_status'] = 'no_recorded_event'
    summaries['event_evidence'] = ''
    summaries['basis_failure'] = False
    summaries['cash_failure'] = False
    split_codes = summaries.event_type.eq('splits')
    unique = summaries.event_count.eq(1)
    provider_ratio = pd.to_numeric(summaries.provider_ratio, errors='coerce')
    cited_ratio = pd.to_numeric(summaries.amount_or_ratio, errors='coerce')
    primary_split = split_codes & unique & cited_ratio.gt(0) & cited_ratio.eq(provider_ratio)
    known_split = split_codes & unique & provider_ratio.gt(0) & (
        primary_split | summaries.quantity_event_primary_verified.eq('True'))
    summaries.loc[known_split, 'split_ratio'] = provider_ratio
    summaries.loc[known_split, 'event_status'] = 'quantity_split_with_document'
    summaries.loc[known_split, 'event_evidence'] = summaries.source_url.fillna(summaries.source_file)
    unknown = (summaries.event_type.notna() & ~summaries.event_type.isin(['splits', 'dividends'])) | (split_codes & ~known_split)
    unknown |= summaries.event_count.gt(1)
    summaries.loc[unknown, 'basis_failure'] = True
    summaries.loc[unknown, 'event_status'] = 'unresolved_basis_distribution_or_multiple_actions'
    return summaries


def mark_paths(planned, bars, events, calendar, special, identity, terms, cutoff):
    sessions = calendar.date.to_numpy(dtype='datetime64[ns]')
    scheduled = planned.loc[planned.entry.notna()].reset_index(drop=True)
    ends = scheduled.end.fillna(cutoff)
    starts = np.searchsorted(sessions, scheduled.entry)
    stops = np.searchsorted(sessions, ends, side='right')
    width = stops-starts
    assert (width > 0).all()
    repeated = np.repeat(np.arange(len(width)), width)
    path = scheduled.iloc[repeated].reset_index(drop=True)
    offset = np.arange(width.sum()) - np.repeat(np.r_[0, np.cumsum(width)[:-1]], width)
    path['date'] = sessions[starts[repeated]+offset]
    path = path.merge(bars, on=['date', *PROVIDER], how='left', validate='many_to_one')
    path = cash_and_splits(path, events, terms).sort_values([*KEY, 'date'], ignore_index=True)
    for event in special.itertuples():
        affected = path.security_id.eq(event.security_id) & path.date.eq(pd.Timestamp(event.first_regular_way_date))
        path.loc[affected, 'event_status'] = 'primary_distribution_outside_simple_cash_ledger'
        path.loc[affected, 'event_evidence'] = event.primary_source
        path.loc[affected, 'basis_failure'] = True
    path['identity_failure'] = False
    for item in identity.itertuples():
        affected = path.security_id.eq(item.security_id) & path.signal_date.lt(pd.Timestamp(item.end_date_exclusive))
        path.loc[affected, 'identity_failure'] = True
    grouped = path.groupby(KEY, sort=False)
    cumulative_split = grouped.split_ratio.cumprod()
    scale = path.provider_to_nominal_scale / cumulative_split
    basis_unknown = grouped.basis_failure.cummax() | path.identity_failure
    raw_close = (path.close_provider*scale).round(2)
    path['nominal_close_candidate_usd'] = raw_close.where(path.bar_ok.eq(True) & ~basis_unknown & raw_close.gt(0))
    path['share_factor_from_anchor'] = cumulative_split
    path['quote_status'] = np.select([path.identity_failure, basis_unknown, ~path.bar_ok.eq(True)],
                                     ['historical_identity_disputed', 'unresolved_price_basis', 'invalid_or_missing_archive_bar'],
                                     default='conditional_nominal_vendor_close')

    cash = path.event_type.eq('dividends') & ~path.basis_failure
    provider_cash = pd.to_numeric(path.provider_amount, errors='coerce') * scale
    primary_amount = pd.to_numeric(path.amount_or_ratio, errors='coerce')
    independent_cash = pd.to_numeric(path.cash_amount_independent, errors='coerce')
    witnessed_cash = primary_amount.combine_first(independent_cash)
    quote_scale_agrees = (provider_cash - witnessed_cash).abs().le(np.maximum(0.00051, witnessed_cash*0.0005))
    payable = pd.to_datetime(path.pay_date.where(path.pay_date.notna(), path.payment_date), errors='coerce')
    primary = cash & primary_amount.gt(0)
    compatible_currency = primary | path.cash_currency_independent.eq('USD')
    sources_pinned = primary | (path.cash_source_sha256.notna() & path.cash_source_sha256.ne('') & path.cash_source_tier.ne(''))
    confirmed_cash = (cash & ~path.identity_failure & ~basis_unknown & witnessed_cash.gt(0) & quote_scale_agrees &
                      payable.ge(path.date) & compatible_currency & sources_pinned)
    path.loc[cash & ~confirmed_cash, 'event_status'] = 'unresolved_cash_amount_or_payment'
    path.loc[cash & ~confirmed_cash, 'cash_failure'] = True
    path.loc[confirmed_cash, 'cash_usd'] = witnessed_cash
    path.loc[confirmed_cash & payable.le(cutoff), 'payable_on'] = payable
    path.loc[confirmed_cash & payable.gt(cutoff), 'cash_failure'] = True
    path.loc[confirmed_cash, 'event_status'] = 'cash_amount_and_payable_supported'
    path.loc[confirmed_cash & payable.gt(cutoff), 'event_status'] = 'payment_outside_development'
    path.loc[confirmed_cash, 'event_evidence'] = path.source_url.combine_first(
        path.cash_primary_url.where(path.cash_primary_url.ne(''), path.cash_source_file))
    path['independent_cash_amount_usd'] = witnessed_cash.where(cash)
    path['scaled_provider_cash_usd'] = provider_cash.where(cash)
    path['cash_source_grade'] = np.where(primary, 'issuer_or_official_case', path.cash_source_tier.fillna(''))
    return path


def outcomes(planned, path, cutoff):
    dates = path.loc[path.date.eq(path.entry), [*KEY, 'share_factor_from_anchor', 'nominal_close_candidate_usd']]
    dates = dates.rename(columns={'share_factor_from_anchor': 'initial_share_factor',
                                  'nominal_close_candidate_usd': 'entry_close_usd'})
    out = planned[[*KEY, 'next_scheduled_session', 'entry', 'end']].merge(dates, on=KEY, how='left', validate='one_to_one')
    labels = path.merge(dates[[*KEY, 'initial_share_factor']], on=KEY, validate='many_to_one')
    labels['value_cash'] = labels.cash_usd * labels.share_factor_from_anchor / labels.initial_share_factor
    labels.loc[labels.date.eq(labels.entry), 'value_cash'] = 0.0
    labels['unpriced_day'] = labels.nominal_close_candidate_usd.isna()
    labels['bad_holding_event'] = (labels.cash_failure | labels.basis_failure) & labels.date.gt(labels.entry)
    tally = labels.groupby(KEY).agg(windows=('date', 'size'), unpriced_days=('unpriced_day', 'sum'),
        blocked_events=('bad_holding_event', 'sum'), cash_per_entry_unit=('value_cash', 'sum')).reset_index()
    end = labels.loc[labels.date.eq(labels.end), [*KEY, 'nominal_close_candidate_usd',
                                                 'share_factor_from_anchor', 'initial_share_factor']].copy()
    end['units_at_exit'] = end.share_factor_from_anchor / end.initial_share_factor
    end = end.rename(columns={'nominal_close_candidate_usd': 'exit_close_usd'})[[*KEY, 'units_at_exit', 'exit_close_usd']]
    out = out.merge(tally, on=KEY, how='left', validate='one_to_one').merge(end, on=KEY, how='left', validate='one_to_one')
    out['outcome_status'] = np.select([out.end.isna() | out.end.gt(cutoff), out.unpriced_days.gt(0), out.blocked_events.gt(0)],
                                      ['censored_at_development_end', 'daily_price_path_incomplete', 'holder_event_incomplete'],
                                      default='complete_conditional_holder_path')
    eligible = out.outcome_status.eq('complete_conditional_holder_path')
    value = ((out.exit_close_usd*out.units_at_exit + out.cash_per_entry_unit)/out.entry_close_usd-1)
    assert np.isfinite(value[eligible]).all() and value[eligible].gt(-1).all()
    out['gross_holder_return_before_costs'] = value.where(eligible)
    out['historical_first_version_confirmed'] = False
    return out


def coverage(planned, paths, labels):
    marks = paths.loc[paths.date.eq(paths.entry)].copy()
    marks['price_candidate'] = marks.nominal_close_candidate_usd.notna()
    marks['event_candidate'] = marks.price_candidate & ~marks.cash_failure & ~marks.basis_failure
    observed = labels.gross_holder_return_before_costs.notna().groupby(labels.signal_date).sum()
    month = planned.groupby('signal_date').size().rename('eligible_signals').to_frame()
    ready = marks.groupby('signal_date').agg(conditional_close=('price_candidate', 'sum'),
                  day_event_and_price_ready=('event_candidate', 'sum'))
    month = month.join(ready).join(observed.rename('complete_conditional_holder_paths')).fillna(0).astype(int)
    month['event_aware_entry_fraction'] = month.day_event_and_price_ready / month.eligible_signals
    longest = {}
    for threshold in load_json(PROTOCOL)['quality_grid']['minimum_row_coverage']:
        good = month.day_event_and_price_ready.ge(200) & month.event_aware_entry_fraction.ge(threshold-1e-12)
        groups = [group for _, group in month.loc[good].groupby(good.ne(good.shift()).cumsum())]
        if groups:
            group = max(groups, key=len)
            longest[str(threshold)] = {'qualifying_dates': int(good.sum()), 'longest_months': len(group),
                                        'from': str(group.index.min().date()), 'to': str(group.index.max().date()),
                                        'width': [int(group.day_event_and_price_ready.min()), int(group.day_event_and_price_ready.max())]}
        else:
            longest[str(threshold)] = {'qualifying_dates': 0, 'longest_months': 0}
    return marks, month, longest


def main():
    signals, bars, events, calendar, special, identity, terms, cutoff = sources()
    planned = planned_paths(signals, calendar)
    path = mark_paths(planned, bars, events, calendar, special, identity, terms, cutoff)
    assert not path.duplicated([*KEY, 'date']).any()
    outcomes_table = outcomes(planned, path, cutoff)
    entry, monthly, longest = coverage(planned, path, outcomes_table)
    sample = entry.loc[entry.event_status.ne('no_recorded_event')].copy()
    assert len(sample) == 290
    events_local = path.loc[path.event_status.ne('no_recorded_event'),
        [*KEY, 'date', *PROVIDER, 'event_type', 'event_status', 'cash_usd', 'split_ratio', 'payable_on',
         'event_evidence', 'basis_failure', 'cash_failure', 'cash_source_grade']]
    saved_daily = path[[*KEY, 'date', 'nominal_close_candidate_usd', 'quote_status', 'share_factor_from_anchor',
                        'cash_failure', 'basis_failure']].copy()
    saved_daily.to_parquet(OUT / 'development_daily_paths.parquet', index=False)
    events_local.to_parquet(OUT / 'development_path_events.parquet', index=False)
    outcomes_table.to_parquet(OUT / 'development_holder_labels.parquet', index=False)
    entry[[*KEY, *PROVIDER, 'date', 'nominal_close_candidate_usd', 'quote_status', 'event_status',
           'cash_source_grade', 'event_candidate']].to_parquet(OUT / 'scheduled_close_candidates.parquet', index=False)
    monthly.to_csv(OUT / 'coverage_by_signal.csv')
    sample[[*KEY, *PROVIDER, 'date', 'event_type', 'event_status', 'event_evidence', 'cash_source_grade',
            'nominal_close_candidate_usd', 'independent_cash_amount_usd', 'scaled_provider_cash_usd',
            'cash_usd', 'payable_on', 'split_ratio', 'event_candidate']].to_csv(OUT / 'event_day_review.csv', index=False)
    summary = {'signal_keys': len(planned), 'planned_reference_keys': len(entry),
               'dates_with_events_on_reference': int(sample.signal_date.nunique()),
               'reference_event_status': sample.event_status.value_counts().to_dict(),
               'reference_event_keys_ready': int(sample.event_candidate.sum()),
               'reference_prices': int(entry.price_candidate.sum()), 'event_ready_close_candidates': int(entry.event_candidate.sum()),
               'daily_path_rows': len(saved_daily), 'day_rows_with_candidate_close': int(saved_daily.nominal_close_candidate_usd.notna().sum()),
               'holder_status': outcomes_table.outcome_status.value_counts().to_dict(),
               'median_move_rows_for_complete_outcome': median(outcomes_table.loc[
                   outcomes_table.gross_holder_return_before_costs.notna(), 'windows']),
               'coverage_by_threshold': longest, 'strict_open_added': 0, 'reserved_outcomes_read': False,
               'inputs': [file_info(item) for item in (PROTOCOL, TERMS, MARKS, BARS, EVENTS, SESSIONS, IDENTITIES, DISTRIBUTIONS)],
               'code': file_info(Path(__file__)),
               'outputs': [file_info(OUT / name) for name in (
                   'scheduled_close_candidates.parquet', 'development_holder_labels.parquet',
                   'coverage_by_signal.csv', 'event_day_review.csv',
                   'development_daily_paths.parquet', 'development_path_events.parquet')]}
    save_json(OUT / 'verification.json', summary)
    print({key: value for key, value in summary.items() if key not in ('inputs', 'outputs', 'code')})


if __name__ == '__main__':
    main()
