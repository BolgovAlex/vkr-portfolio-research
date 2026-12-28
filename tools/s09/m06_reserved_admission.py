"""Re-audit 2022–2025 admission from dated coverage and execution-status metadata."""

from argparse import ArgumentParser
from pathlib import Path

import pandas as pd

from tools.data_foundation import m02_admission as existing
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


BASE = ROOT / 'research/data_foundation'
COMPLETION = ROOT / 'research/completion'
OUT = COMPLETION / 'm06_admission'
FIRST, LAST = '2022-01', '2025-12'
ANCHOR_FIRST, ANCHOR_LAST = '2022-01', '2023-12'
QUOTES = COMPLETION / 'm02_reserved_quotes'
JOINT = COMPLETION / 'm02_reserved_joint_supplement'
FUNDAMENTAL = COMPLETION / 'm02_reserved_fundamental.csv'
MARKET = ROOT / 'data/long_history/market/sessions.csv'
CTA = ROOT / 'research/data_foundation/sources/cta_summary_all_coverage.csv'
CTA_INDEX = 'https://ftp.nyse.com/cts_summary_files/'
TAQ = 'https://www.nyse.com/data-products/catalog/daily-taq'
CTA_CATALOG = 'https://www.ctaplan.com/files'
CTA_SAMPLES = {
    '2022-02-01': 34970478, '2024-01-02': 35043243, '2025-12-01': 38226485, '2026-01-02': 39464843,
}
S04_LAYERS = (
    (BASE / 's04/scheduled_close_candidates.parquet', 'signal_date', 'date'),
    (BASE / 's04/development_daily_paths.parquet', 'signal_date', 'date'),
    (BASE / 's04/development_path_events.parquet', 'signal_date', 'date'),
    (BASE / 's04/development_holder_labels.parquet', 'signal_date', 'end'),
    (ROOT / 'data/release_v1/execution_bridge/eligible_monthly_keys.parquet',
     'signal_date', 'next_actual_execution_session'),
    (ROOT / 'research/stages/s04/close_acceptance/status/daily_volume_matches.csv.gz', 'signal_date', 'day'),
    (ROOT / 'research/stages/s04/close_acceptance/status/known_execution_halts.csv', 'date', 'date'),
    (ROOT / 'research/stage_close/s04_causal/nominal_signal_marks.parquet', 'signal_date', 'signal_date'),
)


def status_metadata(path, signal_field, session_field):
    columns = list(dict.fromkeys([signal_field, session_field]))
    load = pd.read_parquet if path.suffix == '.parquet' else lambda p, columns: pd.read_csv(p, usecols=columns)
    table = load(path, columns=columns)
    signal = pd.to_datetime(table[signal_field]).dropna()
    sessions = pd.to_datetime(table[session_field]).dropna()
    signal_reserved = signal.dt.to_period('M').between(pd.Period(FIRST), pd.Period(LAST))
    days_reserved = sessions.dt.to_period('M').between(pd.Period(FIRST), pd.Period(LAST))
    return {
        'file': path.relative_to(ROOT).as_posix(), 'rows': len(table), 'signal_field': signal_field,
        'session_field': session_field, 'first_reference_date': str(signal.min().date()) if len(signal) else None,
        'last_reference_date': str(signal.max().date()) if len(signal) else None,
        'last_observed_session_date': str(sessions.max().date()) if len(sessions) else None,
        'reserved_reference_rows': int(signal_reserved.sum()), 'reserved_session_rows': int(days_reserved.sum()),
    }


def reserved_months():
    archived = existing.signal_table(QUOTES / 'by_month.csv', FIRST, LAST)
    cfo = existing.signal_table(FUNDAMENTAL, FIRST, LAST)
    fresh = existing.signal_table(JOINT / 'by_month.csv', ANCHOR_FIRST, ANCHOR_LAST)
    assert archived.s02_keys.eq(cfo.s02_pit_price_keys).all()
    assert archived.loc[fresh.index, 's02_keys'].eq(fresh.s02_keys).all()
    columns = [
        's02_keys', 'exact_positive_close_window', 'window_and_next_raw', 'next_valid_ohlcv',
        'window_and_signal_nominal_candidate', 'window_and_next_nominal_candidate',
        'candidate_path_without_flagged_events', 'strict_ledger_available', 'next_scheduled_session',
    ]
    monthly = archived[columns].rename(columns={
        'exact_positive_close_window': 'raw_253_closes',
        'window_and_next_raw': 'raw_253_closes_and_next_close',
        'window_and_signal_nominal_candidate': 'dec2021_scale_signal_nominal_253',
        'window_and_next_nominal_candidate': 'dec2021_scale_next_nominal_253',
        'candidate_path_without_flagged_events': 'dec2021_scale_unflagged_holder_path',
        'strict_ledger_available': 'strict_executable_cash_path',
    })
    signal_columns = ['signal_nominal_and_window', 'cfo_available_at_signal', 'cfo_and_signal_nominal_and_window']
    subsequent = [
        'potential_next_mark', 'conditional_path_without_flagged_events',
        'cfo_and_potential_next_mark', 'cfo_and_conditional_path_without_flagged_events',
    ]
    monthly = monthly.join(fresh[signal_columns + subsequent].add_prefix('refreshed_'))
    for field in signal_columns + subsequent:
        name = 'refreshed_' + field
        monthly[name] = monthly[name].astype('Int64')
    monthly['cfo_count_only_published_for_all_dates'] = cfo.published_cfo_rows
    monthly['refreshed_bundle_released'] = monthly.index.isin(fresh.index)
    monthly['strict_execution_admitted'] = monthly.strict_executable_cash_path.ge(existing.WIDTHS[-1])
    return monthly


def index_listings():
    return [
        {'session': day, 'listing_bytes': size, 'indexed_public_file':
         CTA_INDEX + f'CTA.Summary.EODSUM.{day.replace("-", "")}.csv'}
        for day, size in CTA_SAMPLES.items()
    ]


def run():
    monthly = reserved_months()
    layers = [status_metadata(*spec) for spec in S04_LAYERS]
    assert monthly.strict_executable_cash_path.eq(0).all()
    assert all(row['reserved_reference_rows'] == 0 for row in layers)
    assert len(monthly) == 48 and monthly.refreshed_bundle_released.sum() == 24
    market_dates = pd.read_csv(MARKET, usecols=['date']).date
    assert pd.isna(monthly.next_scheduled_session.iloc[-1]) and market_dates.max() == '2025-12-31'

    segments = {}
    for label, part in [('2022–2023', monthly.loc[ANCHOR_FIRST:ANCHOR_LAST]), ('2024–2025', monthly.loc['2024-01':])]:
        segments[label] = {
            'sessions': len(part), 's02': existing.support(part.s02_keys),
            'raw_253_closes_and_next_close': existing.support(part.raw_253_closes_and_next_close),
            'released_refreshed_nominal_signals': int(part.refreshed_bundle_released.sum()),
            'strict_executable_cash_paths': int(part.strict_executable_cash_path.sum()),
        }
    fresh = monthly.loc[monthly.refreshed_bundle_released]
    bridge = pd.read_parquet(S04_LAYERS[4][0], columns=[
        'signal_date', 'next_actual_execution_session', 'next_session_within_quote_release',
    ])
    boundary = bridge.loc[pd.to_datetime(bridge.next_actual_execution_session).ge('2022-01-01')]
    assert pd.to_datetime(boundary.signal_date).eq('2021-12-31').all()
    assert pd.to_datetime(boundary.next_actual_execution_session).eq('2022-01-03').all()
    assert not boundary.next_session_within_quote_release.any()

    archive_receipt = load_json(COMPLETION / 'm02_admission.json')
    assert archive_receipt['reserved']['decision'] == 'not_admitted'
    cta = pd.read_csv(CTA, usecols=['next_scheduled_session'])
    assert pd.to_datetime(cta.next_scheduled_session).max() <= pd.Timestamp('2021-12-31')
    paths = (
        COMPLETION / 'm02_admission.json', QUOTES / 'by_month.csv', QUOTES / 'verification.json',
        JOINT / 'by_month.csv', JOINT / 'summary.json', FUNDAMENTAL, MARKET, CTA, *[spec[0] for spec in S04_LAYERS],
    )
    report = {
        'decision': 'no_go_final_common_cash_comparison',
        'scope': 'Frozen 2022–2025 retrospective admission check, evidence and dated coverage metadata only.',
        'prior_m02_decision': archive_receipt['reserved']['decision'],
        'signal_dates': len(monthly),
        'minimum_width': list(existing.WIDTHS),
        'required_common_completed_months': existing.MONTHS,
        'observed_released_strict_cash_months': int(monthly.strict_execution_admitted.sum()),
        'complete_common_cash_months_registered': 0,
        'segments': segments,
        'whole_period': {key: existing.support(monthly[key]) for key in (
            's02_keys', 'raw_253_closes', 'raw_253_closes_and_next_close', 'strict_executable_cash_path',
        )},
        'refreshed_only_2022_2023': {key: existing.support(fresh[key]) for key in (
            'refreshed_signal_nominal_and_window', 'refreshed_cfo_and_signal_nominal_and_window',
            'refreshed_potential_next_mark', 'refreshed_cfo_and_potential_next_mark',
            'refreshed_conditional_path_without_flagged_events',
            'refreshed_cfo_and_conditional_path_without_flagged_events',
        )},
        'last_signal': {'date': str(monthly.index[-1].date()), 'next_session_within_released_calendar': None,
                        'public_cta_boundary_sample': '2026-01-02', 'inside_2022_2025': False},
        'released_s04_metadata': layers,
        'v1_execution_bridge_boundary': {
            'dated_signal': '2021-12-31', 'calendar_next_session': '2022-01-03',
            'rows_naming_calendar_next_session': len(boundary),
            'rows_within_v1_quote_release': int(boundary.next_session_within_quote_release.sum()),
        },
        'wider_archive': {
            'cta_catalog': CTA_CATALOG, 'cta_index_sample_listings': index_listings(),
            'cta_local_selected_last_session': str(pd.to_datetime(cta.next_scheduled_session).max().date()),
            'cta_sample_contents_parsed_by_this_run': False,
            'cta_role': 'Independent venue/consolidated end-of-day quote comparisons for tapes A/B. Status and rights need additional evidence.',
            'daily_taq': TAQ,
            'daily_taq_role': 'Supplier offers CTA, UTP and trade/quote administrative history. No licensed reserved delivery used.',
            'potential_increment': 'Before any comparison, version 2024–2025 as-of issuer and CUSIP/nominal anchors, test source trade status and rights on a fixed sample and publish a full held-position accounting coverage release.',
        },
        'future_quote_or_holder_path_status_used_for_signal_admission': False,
        'reserved_return_magnitudes_or_strategy_outcomes_read': False,
        'policy_fits_selection_or_portfolio_replay_performed': False,
        'inputs': [file_info(path) for path in paths],
        'code': file_info(Path(__file__)),
    }
    return report, monthly.to_csv(lineterminator='\n')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report, monthly = run()
    result = OUT / 'decision.json'
    table = OUT / 'by_month.csv'
    if args.check:
        assert load_json(result) == report and table.read_text(encoding='utf-8') == monthly
        print('PASS: reserved admission remains no-go')
    else:
        OUT.mkdir(parents=True, exist_ok=True)
        save_json(result, report)
        table.write_text(monthly, encoding='utf-8')


if __name__ == '__main__':
    main()
