"""Build date-local nominal price candidates from published SPY valuations."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import pyarrow


ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/stage_close/s04_causal'
S02 = ROOT / 'research/stage_close/s02/local'
V1 = ROOT / 'data/release_v1'
START, END = '2010-07-01', '2021-12-31'
MAX_ANCHOR_AGE_DAYS = 440
MAX_ANCHOR_RELATIVE_ERROR = 0.0005
ANCHORS_REQUIRED = 2
OHLC = [f'{field}_provider' for field in ('open', 'high', 'low', 'close')]
FILES = {
    'calendar': V1 / 'market_inputs/sessions.csv',
    'extension_calendar': ROOT / 'data/long_history/market/sessions.csv',
    'holdings': S02 / 'primary_schedule_holdings.parquet',
    'eligibility': S02 / 'eligibility.parquet',
    'identity_bridge': S02 / 'conditional_v1_cik_bridge.parquet',
    'bars': V1 / 'prices/daily_panel.parquet',
    'events': V1 / 'prices/events.csv.gz',
    'v1_mask': V1 / 'execution_bridge/eligible_monthly_keys.parquet',
    's02_manifest': S02.parent / 'build_manifest.json',
    'source_register': V1 / 'prices/source_register.csv',
}


def digest(path):
    with path.open('rb') as file:
        h = sha256()
        for block in iter(lambda: file.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def inputs():
    calendar = pd.read_csv(FILES['calendar'], parse_dates=['session_date']).set_index('session_date')
    calendar['bar_ready'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True)
    calendar['monthly_signal'] = pd.to_datetime(calendar.monthly_signal_at_utc, utc=True)
    calendar['open_at'] = pd.to_datetime(calendar.open_at_utc, utc=True)
    calendar['next_session'] = calendar.index.to_series().shift(-1)
    extension = pd.read_csv(FILES['extension_calendar'], usecols=['date'], parse_dates=['date'])
    calendar.loc[calendar.index[-1], 'next_session'] = extension.date.loc[
        extension.date.gt(calendar.index[-1])].min()
    signals = pd.read_parquet(FILES['eligibility'])
    signals = signals.loc[signals.analytical_eligible & signals.signal_date.between(START, END)]
    signals = signals.merge(pd.read_parquet(FILES['identity_bridge']), on=['signal_date', 'security_id'],
                           how='left', validate='one_to_one')
    holdings = pd.read_parquet(FILES['holdings'])
    holdings['anchor_session'] = calendar.index[calendar.index.get_indexer(
        holdings.report_date, method='pad').clip(min=0)]
    holdings = holdings.loc[holdings.report_date.ge(calendar.index[0])]
    events = pd.read_csv(FILES['events'], parse_dates=['event_date'], low_memory=False)
    bars = pd.read_parquet(FILES['bars'], columns=['date', 'security_id', 'source_symbol', 'source_kind',
                                                 'provider_symbol', 'volume', *OHLC])
    bars['date'] = pd.to_datetime(bars.date)
    bars = bars.loc[bars.source_kind.eq('yahoo_1d')]
    bars = bars.drop(columns='source_kind')
    bars['quote_valid'] = (np.isfinite(bars[OHLC]).all(axis=1) & bars[OHLC].gt(0).all(axis=1)
                           & bars.high_provider.ge(bars[OHLC].max(axis=1) - 0.000001)
                           & bars.low_provider.le(bars[OHLC].min(axis=1) + 0.000001)
                           & np.isfinite(bars.volume) & bars.volume.gt(0))
    return calendar, signals, holdings, events, bars


def anchor_lookup(holdings):
    report_meta = (holdings[['accession', 'report_date', 'available_at_utc', 'form']]
                   .drop_duplicates()
                   .sort_values(['report_date', 'available_at_utc', 'accession']))
    lookup = {}
    for accession, frame in holdings.groupby('accession', sort=False):
        key = 'cusip' if frame.form.iat[0].startswith('NPORT-P') else 'issuer_key'
        by_key = frame.loc[frame[key].notna() & ~frame.duplicated(key, keep=False)].set_index(key)
        lookup[accession] = {
            getattr(row, 'Index'): (row.anchor_session, row.price_reported)
            for row in by_key.itertuples()
        }
    names = holdings.set_index(['accession', 'holding_key']).issuer_key.to_dict()
    return report_meta, lookup, names


def select_scale(reports, report_lookup, quote_days, cusip, issuer_name, day, split_day):
    """Use at most the latest three consecutive agreeing anchors in this price unit."""
    anchors = []
    for report in reports:
        if len(anchors) == 3 or (day - report.report_date).days > MAX_ANCHOR_AGE_DAYS:
            break
        value = report_lookup[report.accession].get(cusip if report.form.startswith('NPORT-P') else issuer_name)
        if value is None:
            break
        quote_day, price = value
        if split_day is not None and quote_day < split_day:
            break
        quote = quote_days.get(quote_day)
        if quote is None or not quote.quote_valid or not np.isfinite(price) or price <= 0:
            break
        anchors.append((report, quote_day, price / quote.close_provider))
    if len(anchors) < ANCHORS_REQUIRED:
        return None, anchors, 'insufficient_published_nominal_anchors'
    ratios = np.asarray([item[2] for item in anchors])
    scale = float(np.median(ratios))
    if np.max(np.abs(ratios / scale - 1)) > MAX_ANCHOR_RELATIVE_ERROR:
        return None, anchors, 'provider_to_nominal_scale_conflict'
    return scale, anchors, 'conditional_nominal_close'


def grouped_bars(bars):
    keys = ['security_id', 'source_symbol']
    return {key: {row.date: row for row in table.itertuples(index=False)}
            for key, table in bars.groupby(keys, sort=False)}


def split_dates(events):
    result = defaultdict(list)
    for row in events.loc[events.event_type.eq('splits')].itertuples(index=False):
        result[(row.security_id, row.source_symbol)].append(row.event_date)
    return {key: sorted(days) for key, days in result.items()}


def build_signals(calendar, signals, holdings, events, bars):
    """Reconstruct eligibility from the signal date only; outcomes use another table."""
    report_meta, report_lookup, names = anchor_lookup(holdings)
    bases = split_dates(events)
    quotes = grouped_bars(bars)
    records = []
    outcome_ids = []
    for day, group in signals.groupby('signal_date', sort=True):
        signal_at = calendar.at[day, 'monthly_signal']
        reports = list(report_meta.loc[report_meta.available_at_utc.le(signal_at)
                                       & report_meta.report_date.le(day)]
                       .drop_duplicates('report_date', keep='last').iloc[::-1].itertuples(index=False))
        next_session = calendar.at[day, 'next_session']
        for row in group.itertuples(index=False):
            record = {
                'signal_date': day, 'signal_at_utc': signal_at, 'security_id': row.security_id,
                'source_symbol': row.source_symbol, 'v1_security_id': row.v1_security_id,
                'membership_accession': row.membership_accession, 'ticker_accession': row.ticker_evidence_accession,
                'nominal_mark_admitted': False, 'execution_status': 'unconfirmed_regular_way_and_event_outcomes',
                'next_scheduled_session': next_session,
            }
            key = (row.v1_security_id, row.source_symbol)
            quote_days = quotes.get(key, {})
            quote = quote_days.get(day)
            record['mark_status'] = 'missing_conditional_v1_identity_link'
            if pd.notna(row.v1_security_id):
                record['mark_status'] = 'missing_or_invalid_current_provider_bar'
                if quote is not None and quote.quote_valid and calendar.at[day, 'bar_ready'] <= signal_at:
                    last_split = max((d for d in bases.get(key, ()) if d <= day), default=None)
                    issuer = names.get((row.membership_accession, row.holding_key))
                    scale, anchors, status = select_scale(
                        reports, report_lookup, quote_days, row.security_id.removeprefix('CUSIP.'), issuer,
                        day, last_split)
                    record.update(
                        mark_status=status, anchor_count=len(anchors),
                        last_provider_basis_event=last_split,
                        anchor_accessions='|'.join(item[0].accession for item in anchors),
                        latest_anchor_session=anchors[0][1] if anchors else None,
                        latest_anchor_published_at_utc=max((item[0].available_at_utc for item in anchors), default=None),
                    )
                    if scale is not None:
                        close = float(np.round(quote.close_provider * scale, 2))
                        record.update(nominal_mark_admitted=True, close_nominal_candidate_usd=close,
                                      provider_to_nominal_scale=scale,
                                      max_relative_anchor_error=max(abs(item[2] / scale - 1) for item in anchors))
            records.append(record)
            if record['nominal_mark_admitted']:
                outcome_ids.append((record, key))
    return pd.DataFrame(records), outcome_ids


def outcome_diagnostics(outcome_ids, events, bars):
    quotes = grouped_bars(bars)
    events_today = set(zip(events.security_id, events.source_symbol, events.event_date))
    rows = []
    for signal, key in outcome_ids:
        next_session = signal['next_scheduled_session']
        quote = quotes[key].get(next_session)
        nominal = None
        status = 'next_session_outside_snapshot' if pd.isna(next_session) or next_session > pd.Timestamp(END) else (
            'open_missing_or_invalid'
        )
        if pd.notna(next_session) and (*key, next_session) in events_today:
            status = 'event_at_execution_requires_separate_review'
        elif quote is not None and quote.quote_valid:
            status = 'open_candidate_only_no_independent_status_or_fill'
            nominal = float(np.round(quote.open_provider * signal['provider_to_nominal_scale'], 2))
        rows.append({'signal_date': signal['signal_date'], 'security_id': signal['security_id'],
                     'next_scheduled_session': next_session, 'nominal_open_candidate_usd': nominal,
                     'outcome_status': status, 'filled': False})
    return pd.DataFrame(rows)


def main():
    calendar, signals, holdings, events, bars = inputs()
    marks, next_ids = build_signals(calendar, signals, holdings, events, bars)
    outcomes = outcome_diagnostics(next_ids, events, bars)
    v1 = pd.read_parquet(FILES['v1_mask'], columns=['signal_date', 'security_id'])
    v1['signal_date'] = pd.to_datetime(v1.signal_date)
    matched_v1 = marks.merge(v1, left_on=['signal_date', 'v1_security_id'],
                             right_on=['signal_date', 'security_id'], how='left', indicator=True)
    coverage = (marks.groupby('signal_date').agg(s02_analytical_rows=('security_id', 'size'),
                                                conditional_nominal_marks=('nominal_mark_admitted', 'sum')))
    coverage['v1_mask_intersection'] = matched_v1._merge.eq('both').groupby(matched_v1.signal_date).sum()
    covered = marks.loc[marks.nominal_mark_admitted]
    assert not marks.duplicated(['signal_date', 'security_id']).any()
    assert covered.latest_anchor_published_at_utc.le(covered.signal_at_utc).all()
    assert covered.latest_anchor_session.lt(covered.signal_date).all()
    assert covered.anchor_count.ge(ANCHORS_REQUIRED).all()
    assert covered.max_relative_anchor_error.le(MAX_ANCHOR_RELATIVE_ERROR).all()
    outputs = {'nominal_signal_marks.parquet': marks, 'next_open_diagnostics.parquet': outcomes,
               'coverage_by_signal.csv': coverage.reset_index()}
    for filename, table in outputs.items():
        if filename.endswith('.parquet'):
            table.to_parquet(OUT / filename, index=False, compression='zstd')
        else:
            table.to_csv(OUT / filename, index=False)
    metrics = {
        'signal_dates': len(coverage), 's02_analytical_rows': len(marks),
        'conditional_nominal_marks': len(covered), 'conditional_nominal_issues': covered.security_id.nunique(),
        'min_median_max_counts': [int(coverage.conditional_nominal_marks.min()),
                                  float(coverage.conditional_nominal_marks.median()),
                                  int(coverage.conditional_nominal_marks.max())],
        'dates_with_at_least_200_candidates': int(coverage.conditional_nominal_marks.ge(200).sum()),
        'v1_mask_intersection_rows': int((matched_v1._merge == 'both').sum()),
        'nominal_candidates_absent_from_v1_mask': int(
            (matched_v1._merge.eq('left_only') & matched_v1.nominal_mark_admitted).sum()),
        'mark_status_counts': marks.mark_status.value_counts().to_dict(),
        'next_open_status_counts': outcomes.outcome_status.value_counts().to_dict(),
        'fdx_candidate_signals': int(covered.source_symbol.eq('FDX').sum()),
        'models_trained': 0, 'confirmed_fills_wide_panel': 0,
    }
    receipt = {
        'run_id': 's04-causal-nominal-candidates-v1', 'stage': 'S04', 'status': 'executed',
        'reason_for_run': 'Test date-local nominal price units on S02 without the V1 retrospective suffix',
        'code_version_or_hash': digest(Path(__file__)), 'data_period': [START, END],
        'fit_label_cutoff': None, 'seed': None, 'configuration': {
            'max_anchor_age_days': MAX_ANCHOR_AGE_DAYS,
            'max_anchor_relative_error': MAX_ANCHOR_RELATIVE_ERROR, 'required_anchors': ANCHORS_REQUIRED,
        },
        'input_hashes': {path.relative_to(ROOT).as_posix(): digest(path) for path in FILES.values()},
        'outputs': {filename: digest(OUT / filename) for filename in outputs},
        'environment': {'python': platform.python_version(), 'pandas': pd.__version__,
                        'numpy': np.__version__, 'pyarrow': pyarrow.__version__},
        'metrics': metrics, 'errors': [],
        'review': {'unresolved': ['first provider revision', 'regular-way opening status',
                                  'broad corporate actions and terminal cash outcomes']},
    }
    (OUT / 'build_result.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
