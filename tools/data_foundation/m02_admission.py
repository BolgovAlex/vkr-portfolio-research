"""Register the development window and evaluate the held-out data admission gates."""

from argparse import ArgumentParser
from pathlib import Path

import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


BASE = ROOT / 'research/data_foundation'
OUT = ROOT / 'research/completion'
DEV_FIRST, DEV_LAST = '2017-03', '2021-11'
RESERVE_FIRST, RESERVE_LAST = '2022-01', '2025-12'
WIDTHS = (200, 150)
MONTHS = 24


def signal_table(path, first, last):
    table = pd.read_csv(path, index_col='signal_date')
    table.index = pd.to_datetime(table.index)
    assert table.index.is_unique and table.index.is_monotonic_increasing
    table = table.loc[first:last]
    assert table.index.to_period('M').equals(pd.period_range(first, last, freq='M'))
    return table


def support(column):
    return {
        'min': int(column.min()), 'max': int(column.max()),
        'rows': int(column.sum()),
        'months_at_width': {str(width): int(column.ge(width).sum()) for width in WIDTHS},
    }


def status_counts(frame, key):
    values = frame.groupby(['signal_date', key], dropna=False).size().unstack(fill_value=0)
    values.columns = [f'{key}:{value}' for value in values.columns]
    return values


def run():
    monthly = BASE / 'coverage_by_month.csv'
    s04 = BASE / 's04'
    conditional = s04 / 'coverage_by_signal.csv'
    next_close = s04 / 'scheduled_close_candidates.parquet'
    marks = s04 / 'development_daily_paths.parquet'
    events = s04 / 'development_path_events.parquet'
    labels = s04 / 'development_holder_labels.parquet'
    quotes = OUT / 'm02_reserved_quotes/by_month.csv'
    quote_receipt = OUT / 'm02_reserved_quotes/verification.json'
    fundamentals = OUT / 'm02_reserved_fundamental.csv'
    fundamental_receipt = OUT / 'm02_reserved_fundamental.json'

    calendar = signal_table(monthly, DEV_FIRST, DEV_LAST)
    cash = signal_table(conditional, DEV_FIRST, DEV_LAST)
    assert calendar.index.equals(cash.index)
    assert calendar.next_close_candidate.eq(cash.day_event_and_price_ready).all()
    assert calendar.holder_outcome_observed.eq(cash.complete_conditional_holder_paths).all()

    counts = calendar.assign(s04_signals=cash.eligible_signals)
    filters = [('signal_date', '>=', calendar.index[0]), ('signal_date', '<=', calendar.index[-1])]
    reads = {'next': (next_close, ['quote_status']), 'mark': (marks, ['quote_status']),
             'event': (events, ['event_status']), 'holder': (labels, ['outcome_status'])}
    for scope, (path, fields) in reads.items():
        current = pd.read_parquet(path, columns=['signal_date', *fields], filters=filters)
        current['signal_date'] = pd.to_datetime(current.signal_date)
        counts = counts.join(status_counts(current, fields[0]).add_prefix(f'{scope}/'))
    counts = counts.fillna(0).astype('int64')
    assert counts.filter(like='holder/').to_numpy().sum() > 0

    reserve = signal_table(quotes, RESERVE_FIRST, RESERVE_LAST)
    cfo = signal_table(fundamentals, RESERVE_FIRST, RESERVE_LAST)
    assert reserve.index.equals(cfo.index)
    assert reserve.s02_keys.eq(cfo.s02_pit_price_keys).all()
    quote = load_json(quote_receipt)
    financial = load_json(fundamental_receipt)
    assert len(reserve) == quote['months'] == financial['full_reserved']['months']
    assert reserve.s02_keys.sum() == quote['s02_keys'] == financial['full_reserved']['price_keys']
    assert reserve.strict_ledger_available.sum() == quote['strict_ledger_available_keys'] == 0
    assert reserve.window_and_next_raw.sum() == quote['full_windows_with_next_raw_close']
    development = {
        'decision': 'registered_for_development',
        'first_signal': calendar.index[0].date().isoformat(),
        'last_signal': calendar.index[-1].date().isoformat(),
        'scheduled_signal_months': len(calendar),
        'markets': {key: support(calendar[key]) for key in (
            'admission', 'price_features', 'prices_and_reference_candidate',
            'prices_and_cfo_assets', 'prices_cfo_and_reference_candidate',
            'holder_outcome_observed', 'prices_cfo_and_holder_outcome')},
        'holder_label_rows_are_post_signal_diagnostic_only': True,
        'common_dollar_ledger_acceptance_is_separate_m03': True,
    }
    reserve_result = {
        'decision': 'not_admitted',
        'admission_scope': '2022–2025 final common-dollar historical comparison',
        'first_signal': reserve.index[0].date().isoformat(),
        'last_signal': reserve.index[-1].date().isoformat(),
        'scheduled_signal_months': len(reserve),
        'markets': {key: support(reserve[key]) for key in (
            's02_keys', 'exact_positive_close_window', 'window_and_next_raw',
            'window_and_next_nominal_candidate', 'candidate_path_without_flagged_events',
            'strict_ledger_available')},
        'original_cfo_row_replay_dates': financial['months_with_independent_row_evidence'],
        'cfo_published_counts': support(cfo.published_cfo_rows),
        'minimum_candidate_missing_holdings_accessions': financial['minimum_candidate']['history_and_membership_filings_missing'],
        'reasons': [
            'No released strict execution and continuous economic holder ledger.',
            'Conditional December 2021 scale cannot be rolled forward from June 2022.',
            'Missing clean-room holdings, dated issuer identity and row CFO evidence beyond the January pilot.',
        ],
        'minimum_months_with_strict_ledger': MONTHS,
        'dec2025_next_scheduled_close_beyond_release': True,
    }
    report = {
        'recorded_on': '2026-11-24',
        'milestone': 'M02',
        'primary_and_fallback_width': list(WIDTHS),
        'minimum_common_completed_months_after_warmup': MONTHS,
        'development': development,
        'reserved': reserve_result,
        'reserved_return_magnitudes_or_strategy_outcomes_read': False,
        'inputs': [file_info(path) for path in (
            monthly, conditional, next_close, marks, events, labels,
            quotes, quote_receipt, fundamentals, fundamental_receipt)],
        'code': file_info(Path(__file__)),
    }
    return report, counts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, counts = run()
    admission = OUT / 'm02_admission.json'
    monthly = OUT / 'm02_development_by_month.csv'
    csv = counts.to_csv(lineterminator='\n')
    if args.check:
        assert load_json(admission) == report
        assert monthly.read_text() == csv
    else:
        save_json(admission, report)
        monthly.write_text(csv)
    print(report['development']['decision'], report['reserved']['decision'])


if __name__ == '__main__':
    main()
