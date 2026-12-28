"""Independent coverage checks for S04 next-session Close, through 2021 only."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
FOUNDATION = ROOT / 'research/data_foundation'
RELEASE = FOUNDATION / 's04'
OUT = ROOT / 'research/stages/s04/close_acceptance/review'
END = pd.Timestamp('2021-12-31')
KEY = ['signal_date', 'security_id']
QUOTE_KEY = [*KEY, 'date', 'v1_security_id', 'source_symbol']
INPUTS = {
    'admissions': FOUNDATION / 's02/admissions.parquet',
    'fundamental': FOUNDATION / 's03/features_development.parquet',
    'entry': RELEASE / 'scheduled_close_candidates.parquet',
    'labels': RELEASE / 'development_holder_labels.parquet',
    'paths': RELEASE / 'development_daily_paths.parquet',
    'events': RELEASE / 'development_path_events.parquet',
    'cta': FOUNDATION / 'sources/cta_summary_all_rows.csv.gz',
    'bars': ROOT / 'data/release_v1/prices/daily_panel.parquet',
}


def development_parquet(name, columns, *, date_field='signal_date', string_date=False):
    bound = END.strftime('%Y-%m-%d') if string_date else END
    frame = pd.read_parquet(INPUTS[name], columns=columns, filters=[(date_field, '<=', bound)])
    for field in {'signal_date', 'date', 'entry', 'end'} & set(frame.columns):
        frame[field] = pd.to_datetime(frame[field])
        assert frame[field].dropna().le(END).all(), (name, field)
    return frame


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def entry_checks():
    entry = development_parquet('entry', [*QUOTE_KEY, 'nominal_close_candidate_usd',
                                          'quote_status', 'event_status', 'event_candidate'])
    cta = pd.read_csv(INPUTS['cta'], usecols=[*QUOTE_KEY[:2], *QUOTE_KEY[3:], 'next_scheduled_session',
                      'cta_consolidated_close_usd', 'cta_consolidated_volume', 'cta_primary_close_usd'],
                      parse_dates=['signal_date', 'next_scheduled_session']).rename(columns={'next_scheduled_session': 'date'})
    assert cta[['signal_date', 'date']].le(END).all().all()
    entry = entry.merge(cta, on=QUOTE_KEY, how='left', validate='one_to_one', indicator='cta_in_scope')
    assert entry.cta_in_scope.eq('both').sum() == len(cta)
    entry['proxy_entry_quote'] = entry.nominal_close_candidate_usd.notna()
    entry['proxy_entry_day_event'] = entry.event_candidate
    entry['cta_session_scope'] = entry.cta_in_scope.eq('both')
    entry['cta_reported'] = entry.cta_consolidated_close_usd.notna()
    entry['cta_primary_eod'] = entry.cta_primary_close_usd.notna()
    entry['cta_with_supported_proxy_event'] = entry.cta_reported & entry.event_candidate
    difference = (entry.cta_consolidated_close_usd - entry.nominal_close_candidate_usd).abs().round(6)
    entry['cta_proxy_cent_and_supported_event'] = entry.cta_with_supported_proxy_event & difference.le(0.01)
    entry['cta_or_proxy_available'] = entry.cta_reported | entry.proxy_entry_quote
    assert entry.loc[entry.cta_reported, 'cta_consolidated_volume'].gt(0).all()
    assert not entry.duplicated(KEY).any()
    return entry


def period_counts(monthly, metric, denominator, min_width, fraction):
    eligible = monthly[metric].ge(min_width) & monthly[metric].div(monthly[denominator]).ge(fraction - 1e-12)
    periods = monthly.index.to_period('M').asi8
    assert len(periods) > 0 and (np.diff(periods) == 1).all()
    qualifying = monthly.loc[eligible]
    if qualifying.empty:
        return {'months': 0, 'longest': 0}
    group_ids = eligible.ne(eligible.shift()).cumsum()
    segment = max((block for _, block in qualifying.groupby(group_ids)), key=len)
    return {'months': len(qualifying), 'longest': len(segment),
            'from': str(segment.index.min().date()), 'to': str(segment.index.max().date()),
            'width': [int(segment[metric].min()), int(segment[metric].max())]}


def open_dependence(entry):
    ohlc = [f'{field}_provider' for field in ('open', 'high', 'low', 'close')]
    bars = development_parquet('bars', ['date', 'security_id', 'source_symbol', 'source_kind', 'volume', *ohlc],
                               date_field='date', string_date=True)
    bars = bars.loc[bars.source_kind.eq('yahoo_1d')].rename(columns={'security_id': 'v1_security_id'})
    joined = entry.merge(bars.drop(columns='source_kind'), on=['date', *QUOTE_KEY[3:]],
                         how='left', validate='one_to_one', indicator='bar_in_scope')
    present = joined.bar_in_scope.eq('both')
    quote_only = np.isfinite(joined.close_provider) & joined.close_provider.gt(0)
    by_mark = {'close_only': ['close_provider'], 'exclude_open': ohlc[1:], 'all_ohlc': ohlc}
    stats = {'rows_with_yahoo_bar': int(present.sum()), 'rows_with_positive_finite_provider_close': int(quote_only.sum())}
    all_checks = {}
    for name, price_fields in by_mark.items():
        fields = [*price_fields, 'volume']
        valid = np.isfinite(joined[fields]).all(axis=1) & joined[fields].gt(0).all(axis=1)
        if name != 'close_only':
            valid &= joined.high_provider.ge(joined[price_fields].max(axis=1) - 1e-6)
            valid &= joined.low_provider.le(joined[price_fields].min(axis=1) + 1e-6)
        all_checks[name] = valid
        stats[f'positive_consistent_{name}_and_volume'] = int(valid.sum())
    stats['otherwise_consistent_bars_lost_only_to_open'] = int((all_checks['exclude_open'] & ~all_checks['all_ohlc']).sum())
    stats['provider_close_without_positive_volume'] = int((quote_only & ~joined.volume.gt(0)).sum())
    stats['quote_statuses'] = entry.quote_status.value_counts().to_dict()
    stats['cash_amount_or_payment_unresolved_at_entry_given_proxy_close'] = int((
        entry.proxy_entry_quote & entry.event_status.eq('unresolved_cash_amount_or_payment')).sum())
    return stats


def holder_checks(labels, entry):
    paths = development_parquet('paths', [*KEY, 'date', 'nominal_close_candidate_usd', 'share_factor_from_anchor',
                                         'cash_failure', 'basis_failure'])
    events = development_parquet('events', [*KEY, 'date', 'event_type', 'event_status', 'cash_usd', 'split_ratio',
                                           'payable_on', 'basis_failure', 'cash_failure'])
    assert not paths.duplicated([*KEY, 'date']).any() and not events.duplicated([*KEY, 'date']).any()
    steps = paths.merge(labels[[*KEY, 'entry', 'end']], on=KEY, validate='many_to_one')
    steps['missing_mark'] = steps.nominal_close_candidate_usd.isna()
    steps['post_entry_event_issue'] = steps.date.gt(steps.entry) & (steps.cash_failure | steps.basis_failure)
    counts = steps.groupby(KEY).agg(missing_marks=('missing_mark', 'sum'), event_issues=('post_entry_event_issue', 'sum'))
    rows = labels.merge(counts.reset_index(), on=KEY, how='left', validate='one_to_one')
    assert rows.missing_marks.fillna(-1).eq(rows.unpriced_days.fillna(-1)).all()
    assert rows.event_issues.fillna(-1).eq(rows.blocked_events.fillna(-1)).all()
    complete = rows.end.notna() & rows.missing_marks.eq(0) & rows.event_issues.eq(0)
    assert complete.eq(rows.proxy_full_holder_path).all()

    shared = paths.loc[paths.duplicated(['security_id', 'date'], keep=False)]
    quotes = shared.groupby(['security_id', 'date']).nominal_close_candidate_usd.agg(['min', 'max', 'size', 'count'])
    difference = (quotes['max'] - quotes['min']).round(6)
    event_fields = ['event_type', 'event_status', 'cash_usd', 'split_ratio', 'payable_on']
    shared_events = shared.merge(events[[*KEY, 'date', *event_fields]], on=[*KEY, 'date'],
                                 how='left', validate='one_to_one')
    event_variants = shared_events.groupby(['security_id', 'date'])[[*event_fields, 'cash_failure', 'basis_failure']]
    event_conflicts = event_variants.nunique(dropna=False).gt(1).any(axis=1)
    dates = entry[['date', 'signal_date']].drop_duplicates().set_index('date').signal_date
    assert dates.index.is_unique
    continuation = rows.loc[rows.end.notna(), [*KEY, 'end', 'proxy_full_holder_path']].copy()
    continuation['next_signal'] = continuation.end.map(dates)
    assert continuation.next_signal.notna().all()
    next_keys = entry[['signal_date', 'security_id', 'proxy_entry_quote']].rename(columns={'signal_date': 'next_signal'})
    continuation = continuation.merge(next_keys, on=['next_signal', 'security_id'], how='left',
                                      validate='many_to_one', indicator='next_anchor')
    end_marks = steps.loc[steps.date.eq(steps.end), [*KEY, 'missing_mark']]
    continuation = continuation.merge(end_marks, on=KEY, validate='one_to_one')
    assert len(continuation) == rows.end.notna().sum()
    no_next_anchor = continuation.next_anchor.eq('left_only')
    missing_current = continuation.missing_mark
    unmarked_ends = continuation.loc[missing_current, [*KEY, 'end']].rename(columns={'end': 'date'})
    known_end_events = unmarked_ends.merge(events, on=[*KEY, 'date'], how='left', validate='one_to_one')
    entry_cash_issues = entry.proxy_entry_quote & ~entry.event_candidate
    return {
        'path_rows': len(paths), 'missing_daily_mark_rows': int(paths.nominal_close_candidate_usd.isna().sum()),
        'event_rows': len(events), 'holder_statuses': labels.outcome_status.value_counts().to_dict(),
        'overlapping_security_day_keys': len(quotes), 'shared_prices_differ_at_all': int(difference.gt(0).sum()),
        'shared_prices_differ_above_one_cent': int(difference.gt(0.01).sum()),
        'max_shared_price_difference_usd': float(difference.max()),
        'shared_keys_with_conflicting_event_fields': int(event_conflicts.sum()),
        'shared_keys_with_partial_quote': int(quotes['count'].gt(0).mul(quotes['count'].lt(quotes['size'])).sum()),
        'scheduled_ends': len(continuation), 'scheduled_ends_with_missing_incumbent_mark': int(missing_current.sum()),
        'missing_end_mark_event_statuses': known_end_events.event_status.fillna('no_saved_event_that_day').value_counts().to_dict(),
        'no_next_signal_anchor': int(no_next_anchor.sum()),
        'no_next_signal_anchor_among_complete_holder_paths': int((no_next_anchor & continuation.proxy_full_holder_path).sum()),
        'no_next_signal_anchor_and_missing_incumbent_mark': int((no_next_anchor & missing_current).sum()),
        'proxy_entry_cash_issue_with_complete_holding_outcome': int(entry.loc[entry_cash_issues, KEY].merge(
            rows[[*KEY, 'proxy_full_holder_path']], on=KEY, validate='one_to_one').proxy_full_holder_path.sum()),
    }


def main():
    admissions = development_parquet('admissions', [*KEY, 'admission_pass'])
    assert admissions.admission_pass.all() and not admissions.duplicated(KEY).any()
    fund_field = 'reported_operating_cashflow_total_to_assets_end'
    fundamental = development_parquet('fundamental', [*KEY, fund_field], string_date=True)
    labels = development_parquet('labels', [*KEY, 'entry', 'end', 'outcome_status', 'unpriced_days', 'blocked_events',
                                          'historical_first_version_confirmed'])
    labels['proxy_full_holder_path'] = labels.outcome_status.eq('complete_conditional_holder_path')
    assert not labels.duplicated(KEY).any() and not labels.historical_first_version_confirmed.any()
    entry = entry_checks()
    assert len(entry) == labels.entry.notna().sum()
    assert not labels.merge(admissions[KEY], on=KEY, how='left', indicator=True)._merge.eq('left_only').any()
    metric_fields = ['proxy_entry_quote', 'proxy_entry_day_event', 'cta_session_scope', 'cta_reported', 'cta_primary_eod',
                     'cta_with_supported_proxy_event', 'cta_proxy_cent_and_supported_event', 'cta_or_proxy_available']
    window = admissions.loc[admissions.signal_date.between(entry.signal_date.min(), entry.signal_date.max()), KEY]
    joint = window.merge(labels, on=KEY, how='left', validate='one_to_one', indicator='s04_signal')
    joint = joint.merge(entry[[*KEY, *metric_fields]], on=KEY, how='left', validate='one_to_one')
    joint = joint.merge(fundamental, on=KEY, how='left', validate='one_to_one')
    joint['s04_signal'] = joint.s04_signal.eq('both')
    joint['s02_signal'] = True
    joint['has_fundamentals'] = joint[fund_field].notna()
    metric_fields.extend(['proxy_full_holder_path', 'strict_auction_evidence'])
    joint['strict_auction_evidence'] = False  # EOD rows do not evidence auction execution.
    for field in metric_fields:
        joint[field] = joint[field].eq(True)
    joint['proxy_entry_with_fundamentals'] = joint.proxy_entry_day_event & joint.has_fundamentals
    joint['proxy_full_holder_path_with_fundamentals'] = joint.proxy_full_holder_path & joint.has_fundamentals
    joint['cta_entry_with_fundamentals'] = joint.cta_reported & joint.has_fundamentals
    metric_fields.extend(['proxy_entry_with_fundamentals', 'proxy_full_holder_path_with_fundamentals',
                          'cta_entry_with_fundamentals'])
    monthly = joint.groupby('signal_date')[[*metric_fields, 's04_signal', 's02_signal', 'has_fundamentals']].sum()
    cta_monthly = monthly.loc[monthly.cta_session_scope.gt(0)]
    cta_fractions = cta_monthly.cta_reported / cta_monthly.cta_session_scope
    summary = {
        'window': [str(monthly.index.min().date()), str(monthly.index.max().date())], 'months': len(monthly),
        'cutoff': str(END.date()), 'reserved_outcomes_read': False, 'return_values_read': False,
        'development_s02_signals': len(admissions), 'development_s04_signals': len(labels),
        'entry_scheduled_rows': len(entry), 'window_totals': {field: int(monthly[field].sum()) for field in monthly},
        'cta_sessions': len(cta_monthly), 'cta_min_max_monthly_fraction': [float(cta_fractions.min()), float(cta_fractions.max())],
        'entry_checks': open_dependence(entry), 'holder_checks': holder_checks(labels, entry),
        'coverage_grid': {
            field: {denom: {str(fraction): period_counts(monthly, field, denom, 200, fraction)
                            for fraction in (0, 0.95, 0.99, 1)} for denom in ('s04_signal', 's02_signal')}
            for field in metric_fields},
        'inputs': {path.relative_to(ROOT).as_posix(): sha256(path)
                   for path in INPUTS.values() if path != INPUTS['bars'] and path != INPUTS['admissions']},
        'shared_input_versions': {
            'bars': 'research/data_foundation/s04/verification.json',
            'admissions': 'research/data_foundation/manifest.json',
        },
        'code_sha256': sha256(Path(__file__)),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    monthly.to_csv(OUT / 'coverage_by_month.csv')
    (OUT / 'coverage.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({name: summary[name] for name in ('window', 'months', 'window_totals', 'entry_checks', 'holder_checks')}, indent=2))


if __name__ == '__main__':
    main()
