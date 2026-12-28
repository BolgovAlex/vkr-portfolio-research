"""Audit next scheduled session's close, without fitting or simulating a policy."""

import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import pyarrow


ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
END = pd.Timestamp('2021-12-31')
TARGET_WIDTH = 200
TARGET_ROW_COVERAGE = 0.98
EXPLORATORY_COVERAGE_GRID = (0.95, 0.97, 0.98, 0.99, 1.0)
CENT_TOLERANCE = 0.01
OHLC = [f'{field}_provider' for field in ('open', 'high', 'low', 'close')]
FILES = {
    'marks': ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet',
    'opens': ROOT / 'research/stage_close/s04_causal/next_open_diagnostics.parquet',
    'bars': ROOT / 'data/release_v1/prices/daily_panel.parquet',
    'events': ROOT / 'data/release_v1/prices/events.csv.gz',
    'calendar': ROOT / 'data/release_v1/market_inputs/sessions.csv',
    'bvl': ROOT / 'research/stages/s04/followup/quote_matches.csv',
}


def sha(path):
    digest = sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def load():
    keys = ['signal_date', 'security_id', 'next_scheduled_session']
    marks = pd.read_parquet(FILES['marks'], columns=[*keys, 'source_symbol', 'v1_security_id',
        'nominal_mark_admitted', 'provider_to_nominal_scale'])
    opens = pd.read_parquet(FILES['opens'], columns=[*keys, 'outcome_status', 'filled'])
    rows = marks.loc[marks.nominal_mark_admitted].merge(opens, on=keys, validate='one_to_one')
    assert len(rows) == len(opens) and rows.signal_date.max() == END and not rows.filled.any()
    calendar = pd.read_csv(FILES['calendar'], usecols=['session_date', 'close_at_utc'],
                           parse_dates=['session_date'])
    assert calendar.session_date.max() == END
    next_day = calendar.session_date.shift(-1).set_axis(calendar.session_date)
    in_window = rows.next_scheduled_session.le(END)
    assert rows.loc[in_window, 'signal_date'].map(next_day).equals(
        rows.loc[in_window, 'next_scheduled_session'])
    bars = pd.read_parquet(FILES['bars'], columns=['date', 'security_id', 'source_symbol',
                                                  'source_kind', 'volume', *OHLC])
    bars['date'] = pd.to_datetime(bars.date)
    assert bars.date.max() <= END
    bars = bars.loc[bars.source_kind.eq('yahoo_1d')].drop(columns='source_kind')
    bars['positive_close_volume'] = (np.isfinite(bars.close_provider) & bars.close_provider.gt(0)
                                     & np.isfinite(bars.volume) & bars.volume.gt(0))
    bars['full_bar_valid'] = (bars.positive_close_volume & np.isfinite(bars[OHLC]).all(axis=1)
        & bars[OHLC].gt(0).all(axis=1)
        & bars.high_provider.ge(bars[OHLC].max(axis=1) - 0.000001)
        & bars.low_provider.le(bars[OHLC].min(axis=1) + 0.000001))
    bars = bars.drop(columns=['volume', *[name for name in OHLC if name != 'close_provider']])
    bars = bars.rename(columns={'date': 'next_scheduled_session', 'security_id': 'v1_security_id'})
    link = ['next_scheduled_session', 'v1_security_id', 'source_symbol']
    rows = rows.merge(bars, on=link, how='left', validate='one_to_one')
    with gzip.open(FILES['events'], mode='rt', encoding='utf-8', newline='') as source:
        fields = ('event_date', 'security_id', 'source_symbol', 'event_type')
        cutoff = END.date().isoformat()
        events = pd.DataFrame([{field: row[field] for field in fields}
                               for row in csv.DictReader(source) if row['event_date'] <= cutoff])
    events['event_date'] = pd.to_datetime(events.event_date)
    events = events.rename(columns={'event_date': 'next_scheduled_session', 'security_id': 'v1_security_id'})
    events = (events.groupby(link).event_type.agg(lambda group: '|'.join(sorted(set(group))))
              .rename('event_types').reset_index())
    rows = rows.merge(events, on=link, how='left', validate='one_to_one')
    return rows


def audit(rows):
    inside = rows.next_scheduled_session.le(END)
    has_event = rows.event_types.notna()
    has_close = rows.positive_close_volume.eq(True)
    has_bar = rows.full_bar_valid.eq(True)
    rows['inside'] = inside
    rows['event_day'] = inside & has_event
    rows['close_proxy'] = inside & has_close & has_bar & ~has_event
    rows['close_only_extra'] = inside & has_close & ~has_bar & ~has_event
    rows['missing_close_or_volume'] = inside & ~has_close & ~has_event
    rows['proxy_close_usd'] = (rows.close_provider * rows.provider_to_nominal_scale).round(2).where(
        rows.close_proxy)
    assert rows.loc[rows.close_proxy, 'proxy_close_usd'].gt(0).all()
    open_available = rows.outcome_status.eq('open_candidate_only_no_independent_status_or_fill')
    assert rows.close_proxy.equals(open_available)
    coverage = rows.groupby('signal_date').agg(
        next_scheduled_session=('next_scheduled_session', 'first'),
        eligible_keys=('security_id', 'size'), in_development=('inside', 'sum'),
        close_proxy_keys=('close_proxy', 'sum'), event_day_review=('event_day', 'sum'),
        extra_close_if_relax_full_bar=('close_only_extra', 'sum'),
        missing_close_or_volume=('missing_close_or_volume', 'sum'),
    )
    coverage['row_coverage'] = coverage.close_proxy_keys / coverage.in_development.replace(0, np.nan)
    coverage['mechanical_threshold_met'] = (coverage.close_proxy_keys.ge(TARGET_WIDTH)
                                            & coverage.row_coverage.ge(TARGET_ROW_COVERAGE))
    event_counts = rows.loc[rows.event_day, 'event_types'].value_counts().to_dict()
    return coverage, event_counts


def longest_range(coverage, available, width_counts, row_fractions):
    flags = available & width_counts.ge(TARGET_WIDTH) & row_fractions
    regions = flags.ne(flags.shift()).cumsum()
    longest = max((group for _, group in coverage.loc[flags].groupby(regions)), key=len)
    widths = width_counts.loc[longest.index]
    return {
        'dates_at_threshold': int(flags.sum()), 'signal_months': len(longest),
        'first_signal': str(longest.index.min().date()), 'last_signal': str(longest.index.max().date()),
        'first_reference': str(longest.next_scheduled_session.min().date()),
        'last_reference': str(longest.next_scheduled_session.max().date()),
        'min_and_max_width': [int(widths.min()), int(widths.max())],
        'minimum_unresolved_row_coverage': float(longest.row_coverage.min()),
    }


def bvl_check(rows):
    bvl = pd.read_csv(FILES['bvl'], usecols=['signal_date', 'session', 'security_id', 'symbol',
        'previous_day', 'close', 'identity_check', 'open', 'candidate_open_usd', 'source_url'],
        parse_dates=['signal_date', 'session', 'previous_day'])
    exact = bvl.identity_check.eq('dated_cusip_match') & bvl.signal_date.eq(bvl.previous_day)
    proxied = rows.loc[rows.close_proxy, ['signal_date', 'security_id', 'proxy_close_usd',
                                        'next_scheduled_session']]
    compared = bvl.loc[exact].merge(proxied, on=['signal_date', 'security_id'], validate='one_to_one')
    assert compared.session.equals(compared.next_scheduled_session)
    compared['absolute_close_delta_usd'] = (compared.close - compared.proxy_close_usd).abs().round(6)
    compared['close_matches'] = compared.absolute_close_delta_usd.le(CENT_TOLERANCE)
    compared['open_matches'] = (compared.open - compared.candidate_open_usd).abs().round(6).le(CENT_TOLERANCE)
    return compared


def main():
    rows = load()
    coverage, event_counts = audit(rows)
    available = coverage.in_development.gt(0)
    sensitivities = {str(value): longest_range(coverage, available, coverage.close_proxy_keys,
                                              coverage.row_coverage.ge(value))
                     for value in EXPLORATORY_COVERAGE_GRID}
    event_projection = longest_range(coverage, available, coverage.close_proxy_keys + coverage.event_day_review,
                                     (coverage.close_proxy_keys + coverage.event_day_review).eq(coverage.in_development))
    compared = bvl_check(rows)
    path_months = OUT / 'execution_close_months.csv'
    path_comparison = OUT / 'execution_close_bvl.csv'
    coverage.to_csv(path_months)
    compared.to_csv(path_comparison, index=False)
    metrics = {
        'keys': len(rows), 'scheduled_by_cutoff': int(rows.inside.sum()),
        'scheduled_after_cutoff': int((~rows.inside).sum()),
        'proxy_close_keys': int(rows.close_proxy.sum()), 'event_day_review': int(rows.event_day.sum()),
        'event_day_types': event_counts, 'extra_close_only': int(rows.close_only_extra.sum()),
        'missing_close_or_volume': int(rows.missing_close_or_volume.sum()),
        'whole_window_reference_fraction': float(rows.close_proxy.sum() / rows.inside.sum()),
        'mechanical_threshold_range': sensitivities[str(TARGET_ROW_COVERAGE)],
        'exploratory_coverage_sensitivities': sensitivities,
        'projection_if_all_event_days_pass': event_projection,
        'close_check': {
            'comparable_bvl_keys': len(compared), 'issues': compared.security_id.nunique(),
            'sessions': compared.session.nunique(), 'close_matches': int(compared.close_matches.sum()),
            'open_matches_on_same_keys': int(compared.open_matches.sum()),
            'both_match': int((compared.close_matches & compared.open_matches).sum()),
            'close_matches_open_disagrees': int((compared.close_matches & ~compared.open_matches).sum()),
            'open_matches_close_disagrees': int((~compared.close_matches & compared.open_matches).sum()),
            'close_differences_above_one_dollar': int(compared.absolute_close_delta_usd.gt(1).sum()),
            'close_differences_above_one_dollar_by_session': {
                str(day.date()): int(count) for day, count in
                compared.loc[compared.absolute_close_delta_usd.gt(1)].groupby('session').size().items()},
        },
    }
    receipt = {
        'run_id': 'depth-s04-next-session-close-feasibility-r1', 'status': 'executed',
        'stage': 'development', 'question_id': 'S04', 'fit_label_cutoff': None, 'seed': None,
        'reason_for_run': 'Measure next-session close reference availability and compare independent publications.',
        'data_period': [str(rows.signal_date.min().date()), str(END.date())],
        'code_version_or_hash': sha(Path(__file__)), 'configuration': {
            'monthly_reference_width': TARGET_WIDTH, 'monthly_reference_fraction': TARGET_ROW_COVERAGE,
            'monthly_exploratory_reference_fractions': EXPLORATORY_COVERAGE_GRID,
            'comparison_tolerance_usd': CENT_TOLERANCE, 'provider': 'Yahoo 1d, signal-date scale',
            'event_day_policy': 'Flag every known provider event for separate review',
        },
        'environment': {'python': platform.python_version(), 'pandas': pd.__version__,
                        'pyarrow': pyarrow.__version__, 'numpy': np.__version__},
        'input_hashes': {path.relative_to(ROOT).as_posix(): sha(path) for path in FILES.values()},
        'outputs': {path.name: sha(path) for path in (path_months, path_comparison)},
        'metrics': metrics, 'errors': [], 'review': {'reviewer': None,
            'checks': ['unique join', 'strict next exchange session', 'development data cutoff',
                       'same full-bar availability as open candidates', 'dated CUSIP and adjacent BVL date'],
            'unresolved': ['first-vintage daily prices', 'venue closing trade/status and size',
                           'coverage of held positions, events and settlements', 'source disagreements']},
    }
    (OUT / 'execution_close_probe.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
