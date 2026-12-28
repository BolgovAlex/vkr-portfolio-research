"""Release dated saved-snapshot analytical proxies and reconcile S02 coverage."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.s02_outcomes import build as history

OUT = ROOT / 'research/stages/s02/final'
LOCAL = OUT / 'local'
RECENT = ROOT / 'research/stage_close/s02_recent'
OBSERVED = 'observed_saved_snapshot_proxy'
KEY = history.KEY


class DatedIdentity(history.Evidence):
    def __init__(self, proxies):
        self.by_cusip = history.index_records(proxies, 'cusip')
        self.by_ticker = history.index_records(proxies, 'ticker')


def quote_problem(row, archive, left, right, col, terminal_keys):
    if (row.signal_date, row.security_id) in terminal_keys:
        return 'primary_terminal_rights_unvalued'
    ending = archive.endings.get(row.provider_ticker)
    if ending is not None and ending < archive.dates.index[right]:
        return 'archive_series_end_unvalued'
    span = slice(left, right + 1)
    if archive.flagged[span, col].any():
        return 'flagged_nontrade'
    if not archive.present[span, col].all():
        return 'missing_endpoint_quote' if not archive.present[right, col] else 'missing_interior_quote'
    if not archive.valid[span, col].all():
        return 'invalid_quote_or_source'
    sources = archive.source_code[span, col]
    if (sources != sources[0]).any():
        return 'source_changes_in_path'
    return None


def labels(signals, dates, monthly, archive, evidence, terminal_keys):
    next_month = dict(zip(monthly[:-1], monthly[1:]))
    records = []
    for row in signals.itertuples(index=False):
        end = next_month.get(row.signal_date, pd.NaT)
        result = dict(signal_date=row.signal_date, security_id=row.security_id, label_end_date=end,
                      snapshot_status='right_censored_development_boundary', assumed_available_at_utc=pd.NaT,
                      provider_adjusted_return_proxy=np.nan, price_source_code=None)
        records.append(result)
        if pd.isna(end):
            continue
        assumed_at = dates.at[end, 'daily_bar_available_at_utc']
        if evidence.conflicts(row, end, assumed_at):
            result['snapshot_status'] = 'dated_conflict_public_by_assumed_cutoff'
            continue
        col = archive.ticker_idx[row.provider_ticker]
        left, right = archive.day_idx[row.signal_date], archive.day_idx[end]
        problem = quote_problem(row, archive, left, right, col, terminal_keys)
        if problem:
            result['snapshot_status'] = problem
            continue
        result.update(snapshot_status=OBSERVED, assumed_available_at_utc=assumed_at,
                      provider_adjusted_return_proxy=archive.adjusted[right, col] / archive.adjusted[left, col] - 1,
                      price_source_code=int(archive.source_code[left, col]))
    return pd.DataFrame(records)


def published_audit(result, comparison, signals, evidence, public_limit):
    reference = comparison[[*KEY, 'label_end_date', 'outcome_status', 'proof_kind',
                            'label_available_at_utc', 'proof_delay_days', 'provider_adjusted_return_proxy']].rename(
        columns={'provider_adjusted_return_proxy': 'reference_proxy', 'outcome_status': 'prior_evidence_status',
                 'label_available_at_utc': 'prior_corroboration_utc'})
    audit = result.merge(reference, on=[*KEY, 'label_end_date'], validate='one_to_one')
    assert len(audit) == len(result)
    observed = audit.snapshot_status.eq(OBSERVED)
    paired = observed & audit.reference_proxy.notna()
    np.testing.assert_array_equal(audit.loc[paired, 'provider_adjusted_return_proxy'], audit.loc[paired, 'reference_proxy'])
    records = audit[[*KEY, 'label_end_date', 'assumed_available_at_utc']].merge(
        signals[[*KEY, 'ticker', 'provider_ticker', 'ticker_meeting_date', 'signal_release']], on=KEY,
        validate='one_to_one')
    later_conflict = []
    for row in records.itertuples(index=False):
        later_conflict.append(pd.notna(row.assumed_available_at_utc) and
                              evidence.conflicts(row, row.label_end_date, public_limit))
    audit['later_disclosed_conflict_effective_within_path'] = later_conflict
    audit['positive_late_corroboration'] = paired
    audit['price_scale_disputed_by_later_check'] = observed & audit.prior_evidence_status.eq(
        'spy_valuation_scale_not_corroborated')
    audit['prior_check_later_identity_conflict'] = observed & audit.prior_evidence_status.eq(
        'conflicting_dated_cusip_or_ticker')
    audit['retro_audit_disputed'] = audit[[
        'later_disclosed_conflict_effective_within_path', 'price_scale_disputed_by_later_check',
        'prior_check_later_identity_conflict']].any(axis=1)
    return audit.merge(records[[*KEY, 'ticker', 'provider_ticker', 'signal_release']], on=KEY, validate='one_to_one')


def read_calendar():
    dates = pd.read_csv(history.CALENDAR, usecols=['date', 'is_month_end', 'daily_bar_available_at_utc',
                                                   'signal_at_utc'], parse_dates=['date']).set_index('date')
    for field in ('daily_bar_available_at_utc', 'signal_at_utc'):
        dates[field] = pd.to_datetime(dates[field], utc=True, format='mixed')
    return dates


def read_prior_inputs(config):
    prior_config = history.read_json(history.OUT / 'protocol.json')
    (_, signals, _, _, _, proxies, prices, nontrade, endings, sources, hashes) = history.read_inputs(prior_config)
    comparison_path = history.LOCAL / 'comparison.parquet'
    run_path = history.OUT / 'run.json'
    terminal_path = history.OUT / 'terminal_cases.csv'
    terminal_additions = OUT / 'terminal_evidence_additions.csv'
    recent_path = RECENT / 'coverage_by_signal.csv'
    recent_eligibility_path = RECENT / 'local/eligibility.parquet'
    recent_manifest = RECENT / 'build_manifest.json'
    frozen_panel = history.FROZEN / 'local/eligibility.parquet'
    date_fields = ['signal_date', 'label_end_date', 'effective_date']
    terminal = pd.concat((pd.read_csv(path, parse_dates=date_fields) for path in (terminal_path, terminal_additions)),
                         ignore_index=True)
    assert not terminal.duplicated(KEY).any()
    prior_outputs = {**history.read_json(run_path)['outputs'], **history.read_json(recent_manifest)['outputs']}
    for path in (comparison_path, run_path, terminal_path, terminal_additions, recent_path, recent_eligibility_path,
                 recent_manifest, ROOT / 'research/contracts/experiment_template.json', OUT / 'protocol.json',
                 ROOT / 'tools/s02_outcomes/build.py'):
        key = path.relative_to(ROOT).as_posix()
        actual = history.digest(path)
        if key in prior_outputs and actual != prior_outputs[key]:
            raise ValueError(f'Prior input differs from its recorded SHA-256: {key}')
        hashes[key] = actual
    assert config['development_end'] == prior_config['last_development_session']
    assert config['development_publication_limit_utc'] == prior_config['last_development_publication_utc']
    assert config['candidate_price_sources'] == sources
    cutoff = pd.Timestamp(config['development_end'])
    dates = read_calendar()
    development_dates = dates.loc[config['target_start']:cutoff]
    assert prices.date.le(cutoff).all()

    panel_fields = ['signal_date', 'signal_at_utc', 'holding_key', 'security_id', 'issuer_name', 'issue_title',
                    'currency', 'share_category', 'lei', 'isin', 'has_signal_quote', 'ticker', 'provider_ticker',
                    'membership_accession', 'membership_report_date', 'membership_available_at_utc',
                    'ticker_evidence_accession', 'ticker_meeting_date', 'ticker_known_at_utc', 'ticker_expiry_utc',
                    'warmup_sessions', 'anchor_count', 'oldest_anchor']
    base = pd.read_parquet(frozen_panel, columns=panel_fields, filters=[('analytical_eligible', '==', True)])
    early = pd.read_parquet(history.EARLY / 'local/gap_eligibility.parquet', columns=panel_fields,
                            filters=[('analytical_eligible', '==', True)])
    recent_fields = set(panel_fields) - {'security_id', 'issuer_name', 'issue_title', 'currency', 'share_category',
                                        'lei', 'ticker_meeting_date', 'ticker_known_at_utc', 'ticker_expiry_utc'}
    recent = pd.read_parquet(recent_eligibility_path, columns=[*sorted(recent_fields), 'cusip',
                                                             'ticker_report_date', 'ticker_available_at_utc'],
                             filters=[('analytical_eligible', '==', True)])
    holdings_fields = ['accession', 'holding_key', 'issuer_name', 'issue_title', 'currency', 'lei']
    holdings = pd.read_parquet(history.FROZEN / 'local/primary_schedule_holdings.parquet', columns=holdings_fields)
    recent = recent.merge(holdings.rename(columns={'accession': 'membership_accession'}),
                          on=['membership_accession', 'holding_key'], validate='many_to_one')
    assert len(recent) == pd.read_csv(recent_path).admitted.sum()
    recent_config = history.read_json(RECENT / 'protocol.json')
    recent = recent.assign(security_id='CUSIP.' + recent.pop('cusip'), share_category='common_equity',
                           ticker_known_at_utc=recent.pop('ticker_available_at_utc'))
    assert (recent.signal_date - recent.ticker_report_date).dt.days.le(recent_config['report_age_cap_days']).all()
    admissions = pd.concat([base.assign(release='frozen_s02'), early.assign(release='early_supplement'),
                            recent.assign(release='recent_supplement')],
                           ignore_index=True)
    assert not admissions.duplicated(KEY).any()
    assert not admissions.duplicated(['signal_date', 'holding_key']).any()
    assert admissions.has_signal_quote.all()
    assert admissions.currency.eq('USD').all() and admissions.share_category.eq('common_equity').all()
    assert admissions.membership_available_at_utc.le(admissions.signal_at_utc).all()
    assert admissions.ticker_known_at_utc.le(admissions.signal_at_utc).all()
    assert admissions.ticker_expiry_utc.fillna(admissions.signal_at_utc).ge(admissions.signal_at_utc).all()
    assert len(admissions[admissions.signal_date.le(cutoff)]) == len(signals)

    grid = dates.loc[config['target_start']:config['target_end']].query('is_month_end').index
    base_counts = pd.read_csv(history.FROZEN / 'coverage_by_signal.csv', parse_dates=['signal_date']).set_index('signal_date')
    grid_counts = base_counts[['expected_disclosed_positions']].copy()
    early_counts = pd.read_csv(history.EARLY / 'early_disclosed_coverage.csv', parse_dates=['signal_date']).set_index('signal_date')
    recent_counts = pd.read_csv(recent_path, parse_dates=['signal_date']).set_index('signal_date')
    assert list(grid) == list(grid_counts.index)
    grid_counts.loc[early_counts.index, 'expected_disclosed_positions'] = early_counts.restored_disclosed
    grid_counts.loc[recent_counts.index, 'expected_disclosed_positions'] = recent_counts.spy_positions
    grid_counts['admitted'] = admissions.groupby('signal_date').size().reindex(grid, fill_value=0)
    grid_counts['unadmitted_disclosed_positions'] = grid_counts.expected_disclosed_positions - grid_counts.admitted

    all_statuses = ['signal_date', 'status', 'has_signal_quote', 'analytical_eligible', 'ticker', 'provider_ticker']
    base_disposition = pd.read_parquet(frozen_panel, columns=all_statuses)
    early_disposition = pd.read_parquet(history.EARLY / 'local/gap_eligibility.parquet', columns=all_statuses)
    recent_disposition = pd.read_parquet(recent_eligibility_path, columns=all_statuses)
    dispositions = pd.concat([base_disposition.loc[~base_disposition.signal_date.isin(
        pd.concat([early_disposition, recent_disposition]).signal_date)], early_disposition, recent_disposition],
        ignore_index=True)
    assert dispositions.groupby('signal_date').analytical_eligible.sum().reindex(grid, fill_value=0).equals(
        grid_counts.admitted.rename('analytical_eligible'))
    grid_counts['mapped_primary_ticker'] = dispositions.groupby('signal_date').ticker.count().reindex(grid, fill_value=0)
    grid_counts['matched_price_history'] = dispositions.groupby('signal_date').provider_ticker.count().reindex(
        grid, fill_value=0)
    paths = (prices, nontrade, endings, sources)
    return development_dates, signals, proxies, paths, terminal, admissions, grid_counts, dispositions, hashes


def full_grid(outcomes, grid, config):
    observed = outcomes.snapshot_status.eq(OBSERVED)
    completed = outcomes.label_end_date.notna()
    grouped = outcomes.assign(mature=completed, proxy_observed=observed, proxy_unknown=completed & ~observed,
                              right_censored=~completed).groupby('signal_date')
    fields = ['mature', 'proxy_observed', 'proxy_unknown', 'right_censored', 'positive_late_corroboration',
              'retro_audit_disputed', 'later_disclosed_conflict_effective_within_path']
    grid = grid.join(grouped[fields].sum().reindex(grid.index[grid.index <= config['development_end']], fill_value=0))
    grid[fields] = grid[fields].astype('Int64')
    grid['development_proxy_coverage'] = grid.proxy_observed.div(grid.mature.where(grid.mature.gt(0)))
    grid['passes_admission_floor'] = grid.admitted.ge(config['minimum_admitted_issues_per_month'])
    grid['passes_combined_diagnostic_floor'] = grid.passes_admission_floor & grid.development_proxy_coverage.ge(
        config['diagnostic_maturity_coverage_floor'])
    grid['outcome_scope'] = np.where(grid.index <= config['development_end'], 'development', 'not_computed')
    return grid


def continuous_blocks(flag, values):
    groups = flag.ne(flag.shift(fill_value=False)).cumsum()
    return [dict(first=str(group.index[0].date()), last=str(group.index[-1].date()), months=len(group),
                 minimum=int(group.min()), maximum=int(group.max()), rows=int(group.sum()))
            for _, group in values[flag].groupby(groups[flag])]


def save(config, start, audited, grid, admissions, dispositions, terminal, hashes):
    observed = audited.snapshot_status.eq(OBSERVED)
    summary = audited.groupby(['snapshot_status', 'prior_evidence_status'], dropna=False).size().rename('rows')
    terminal_rows = audited.loc[audited.snapshot_status.isin(['primary_terminal_rights_unvalued',
                                                             'archive_series_end_unvalued', 'missing_endpoint_quote'])]
    terminal_rows = terminal_rows[[*KEY, 'provider_ticker', 'label_end_date', 'snapshot_status',
                                   'prior_evidence_status']].merge(terminal, on=[*KEY, 'provider_ticker', 'label_end_date'],
                                                                  how='left', validate='one_to_one')
    disposition_summary = dispositions.groupby(['signal_date', 'status'], dropna=False).agg(
        rows=('status', 'size'), signal_quote=('has_signal_quote', 'sum'), admitted=('analytical_eligible', 'sum'))
    status_rows = dispositions.groupby('signal_date').has_signal_quote.agg(['size', 'sum'])
    grid['screened_disclosed_rows'] = status_rows['size'].reindex(grid.index, fill_value=0)
    grid['screened_without_confirmed_signal_quote'] = (status_rows['size'] - status_rows['sum']).reindex(
        grid.index, fill_value=0)
    grid['disclosed_outside_row_screen'] = grid.expected_disclosed_positions - grid.screened_disclosed_rows
    assert grid.disclosed_outside_row_screen.ge(0).all()
    grid['passes_combined_diagnostic_floor'] = grid.passes_combined_diagnostic_floor.astype('boolean')
    outputs = {key: OUT / name for key, name in {
        'coverage': 'coverage_2000_2025.csv', 'status': 'development_dispositions.csv',
        'terminal': 'terminal_screen.csv', 'admission_reasons': 'admission_dispositions_2000_2025.csv',
        'labels': 'local/development_proxies.parquet', 'release_keys': 'local/admission_keys.parquet'}.items()}
    LOCAL.mkdir(parents=True, exist_ok=True)
    grid.to_csv(outputs['coverage'])
    summary.to_csv(outputs['status'])
    terminal_rows.to_csv(outputs['terminal'], index=False)
    disposition_summary.to_csv(outputs['admission_reasons'])
    audited.to_parquet(outputs['labels'], index=False)
    admissions.to_parquet(outputs['release_keys'], index=False)
    metrics = dict(
        target_month_ends=len(grid), target_admitted=len(admissions), distinct_issues=int(admissions.security_id.nunique()),
        dates_with_no_disclosed_schedule=int(grid.expected_disclosed_positions.eq(0).sum()),
        dates_with_zero_analytical_admission=int(grid.admitted.eq(0).sum()),
        dates_with_at_least_200_admissions=int(grid.passes_admission_floor.sum()),
        analytical_coverage_blocks=continuous_blocks(grid.passes_admission_floor, grid.admitted),
        development_mature=int(audited.label_end_date.notna().sum()), development_proxies=int(observed.sum()),
        development_unknown=int((audited.label_end_date.notna() & ~observed).sum()),
        development_censored=int(audited.label_end_date.isna().sum()),
        exact_prior_corrob_parity=int(audited.positive_late_corroboration.sum()),
        development_additional_assumption_dependent=int((observed & ~audited.positive_late_corroboration).sum()),
        prior_corrob_excluded=int((~observed & audited.reference_proxy.notna()).sum()),
        later_disclosed_endpoint_identity_conflicts=int(audited.later_disclosed_conflict_effective_within_path.sum()),
        later_dated_broader_identity_conflicts=int(audited.prior_check_later_identity_conflict.sum()),
        later_price_scale_conflicts=int(audited.price_scale_disputed_by_later_check.sum()),
        distinct_retrospectively_disputed_proxies=int(audited.retro_audit_disputed.sum()),
        development_combined_floor_months=int(grid.passes_combined_diagnostic_floor.sum()),
        development_proxy_blocks=continuous_blocks(grid.passes_combined_diagnostic_floor.fillna(False), grid.proxy_observed),
        prior_corroborated_available_by_endpoint_signal=int((audited.prior_corroboration_utc <=
                                                              audited.assumed_available_at_utc).sum()),
        terminal_cases_separately_evidenced=int(terminal_rows.document_accession.notna().sum()),
        models_fit=0, final_period_outcomes_computed=0)
    manifest = history.read_json(ROOT / 'research/contracts/experiment_template.json')
    manifest.update(run_id=config['id'], status='executed', question_id='S02.1-S02.3', stage='development',
                    protocol_id=config['id'], code_version_or_hash=history.digest(Path(__file__)), configuration=config,
                    reason_for_run='Reconcile the full admission grid and quantify analytical label availability under an explicit archive-snapshot assumption',
                    data_period=[config['target_start'], config['development_end']], input_hashes=hashes, metrics=metrics,
                    started_at=start, ended_at=datetime.now(timezone.utc).isoformat(),
                    outputs={path.relative_to(ROOT).as_posix(): history.digest(path) for path in outputs.values()})
    history.write_json(OUT / 'run.json', manifest)
    print(json.dumps(metrics, indent=2))


def main():
    start = datetime.now(timezone.utc).isoformat()
    config = history.read_json(OUT / 'protocol.json')
    dates, signals, proxies, paths, terminal, admissions, grid, dispositions, hashes = read_prior_inputs(config)
    prices, nontrade, endings, sources = paths
    archive = history.Archive(dates, signals.provider_ticker.unique(), prices, nontrade, endings, sources)
    evidence = DatedIdentity(proxies)
    monthly = dates.index[dates.is_month_end]
    terminal_keys = set(terminal[KEY].itertuples(index=False, name=None))
    result = labels(signals, dates, monthly, archive, evidence, terminal_keys)
    audited = published_audit(result, pd.read_parquet(history.LOCAL / 'comparison.parquet'), signals, evidence,
                              pd.Timestamp(config['development_publication_limit_utc']))
    save(config, start, audited, full_grid(audited, grid, config), admissions, dispositions, terminal, hashes)


if __name__ == '__main__':
    main()
