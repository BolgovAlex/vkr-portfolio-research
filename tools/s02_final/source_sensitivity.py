"""Compare candidate labels with the separate v1 price snapshot on linked issues."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.s02_final import build
from tools.s02_outcomes import build as history


def main():
    bridge_path = history.FROZEN / 'local/conditional_v1_cik_bridge.parquet'
    other_path = ROOT / 'data/release_v1/prices/analytical_admitted_daily.parquet'
    other_manifest = ROOT / 'data/long_history/prices/quote_check_manifest.json'
    result_path = build.LOCAL / 'development_proxies.parquet'
    adjudications_path = build.OUT / 'identity_adjudications.csv'
    action_path = build.OUT / 'corporate_action_adjudications.csv'
    coverage_path = build.OUT / 'coverage_2000_2025.csv'
    input_sums = {p.relative_to(ROOT).as_posix(): history.digest(p)
                  for p in (bridge_path, other_path, other_manifest, result_path, adjudications_path, action_path,
                            coverage_path)}
    lineage = {**history.read_json(history.FROZEN / 'build_manifest.json')['outputs'],
               **{row['path']: row['sha256'] for row in history.read_json(other_manifest)['raw_inputs']},
               **history.read_json(build.OUT / 'run.json')['outputs']}
    for path in (bridge_path, other_path, result_path, coverage_path):
        key = path.relative_to(ROOT).as_posix()
        assert input_sums[key] == lineage[key], key
    cfg = history.read_json(build.OUT / 'protocol.json')
    bridge = pd.read_parquet(bridge_path)
    snapshot = pd.read_parquet(result_path)
    candidate = snapshot.loc[snapshot.snapshot_status.eq(build.OBSERVED)].merge(
        bridge, on=build.KEY, how='inner', validate='one_to_one')
    linked = candidate.loc[candidate.signal_date.ge(candidate.issuer_link_valid_from) &
                           candidate.label_end_date.lt(candidate.issuer_link_valid_to_exclusive)].copy()
    price = pd.read_parquet(other_path, columns=['date', 'security_id', 'adjusted_close', 'source_kind'],
                            filters=[('date', '<=', cfg['development_end']),
                                     ('security_id', 'in', linked.v1_security_id.unique().tolist())])
    price['date'] = pd.to_datetime(price.date)
    assert price.source_kind.eq('yahoo_1d').all()
    assert not price.duplicated(['date', 'security_id']).any()
    clean = price.loc[price.adjusted_close.gt(0) & np.isfinite(price.adjusted_close)]
    dates = build.read_calendar().loc[cfg['target_start']:cfg['development_end']].index
    values = clean.pivot(index='date', columns='security_id', values='adjusted_close').reindex(dates)
    start = dates.get_indexer(linked.signal_date)
    end = dates.get_indexer(linked.label_end_date)
    column = values.columns.get_indexer(linked.v1_security_id)
    assert (start >= 0).all() and (end >= 0).all()
    table = values.to_numpy()
    prefix = np.vstack([np.zeros((1, table.shape[1]), dtype=np.int32), np.cumsum(~np.isfinite(table), axis=0)])
    has_path = (column >= 0) & (prefix[end + 1, column] == prefix[start, column])
    linked = linked.loc[has_path].copy()
    linked['v1_ratio'] = table[end[has_path], column[has_path]] / table[start[has_path], column[has_path]] - 1
    linked['absolute_error'] = (linked.v1_ratio - linked.provider_adjusted_return_proxy).abs()
    linked['source_in_archive'] = linked.price_source_code.astype(int).map(dict(enumerate(cfg['candidate_price_sources'])))
    linked['era'] = pd.cut(linked.signal_date.dt.year, [2006, 2012, 2018, 2021],
                          labels=['2007-2012', '2013-2018', '2019-2021'])
    linked['gt_5_bp'] = linked.absolute_error.gt(0.0005)
    linked['gt_50_bp'] = linked.absolute_error.gt(0.005)
    adjudications = pd.read_csv(adjudications_path, dtype={'frozen_comparator_cik': str},
                                parse_dates=['end_date_exclusive'])
    linked['confirmed_comparator_identity_mismatch'] = False
    for item in adjudications.itertuples(index=False):
        matches = (linked.security_id.eq(item.security_id) & linked.provider_ticker.eq(item.provider_ticker) &
                   linked.issuer_cik.eq(item.frozen_comparator_cik) & linked.signal_date.lt(item.end_date_exclusive))
        linked.loc[matches, 'confirmed_comparator_identity_mismatch'] = True
    actions = pd.read_csv(action_path, parse_dates=['signal_date', 'label_end_date', 'effective_date'])
    assert actions.effective_date.gt(actions.signal_date).all() and actions.effective_date.le(actions.label_end_date).all()
    action_keys = [*build.KEY, 'label_end_date']
    linked = linked.merge(actions[action_keys].assign(confirmed_unreconciled_corporate_action=True),
                          on=action_keys, how='left', validate='one_to_one')
    linked['confirmed_unreconciled_corporate_action'] = linked.confirmed_unreconciled_corporate_action.eq(True)
    assert linked.label_end_date.le(pd.Timestamp(cfg['development_end'])).all()
    grouped = linked.groupby(['era', 'source_in_archive', 'positive_late_corroboration'], observed=True)
    diagnostics = grouped.agg(overlap=('security_id', 'size'), over_5_bp=('gt_5_bp', 'sum'),
                              over_50_bp=('gt_50_bp', 'sum'), maximum_error=('absolute_error', 'max'))
    output_file = build.OUT / 'source_sensitivity_by_group.csv'
    diagnostics.to_csv(output_file)
    examples_file = build.OUT / 'source_sensitivity_examples.csv'
    diagnostic_fields = [*build.KEY, 'ticker', 'provider_ticker', 'label_end_date', 'source_in_archive',
                         'source_symbol', 'v1_security_id', 'provider_adjusted_return_proxy', 'v1_ratio',
                         'absolute_error', 'positive_late_corroboration', 'confirmed_comparator_identity_mismatch',
                         'confirmed_unreconciled_corporate_action']
    linked.loc[linked.gt_50_bp, diagnostic_fields].sort_values('absolute_error', ascending=False).to_csv(
        examples_file, index=False)
    uncertainty = ((linked.gt_50_bp & ~linked.confirmed_comparator_identity_mismatch) |
                   linked.confirmed_unreconciled_corporate_action)
    quality_flags = linked.loc[uncertainty, build.KEY].assign(later_source_discrepancy=True)
    sensitivity = snapshot.merge(quality_flags, on=build.KEY, how='left', validate='one_to_one')
    observed = sensitivity.snapshot_status.eq(build.OBSERVED)
    flagged = sensitivity.retro_audit_disputed | sensitivity.later_source_discrepancy.eq(True)
    counts = sensitivity.assign(mature=sensitivity.label_end_date.notna(), retained=observed & ~flagged).groupby(
        'signal_date').agg(mature=('mature', 'sum'), retained=('retained', 'sum'))
    counts['passes_both_floors'] = (counts.mature.ge(cfg['minimum_admitted_issues_per_month']) &
                                   counts.retained.div(counts.mature).ge(cfg['diagnostic_maturity_coverage_floor']))
    coverage = pd.read_csv(coverage_path, parse_dates=['signal_date']).set_index('signal_date')
    counts = coverage.loc[coverage.outcome_scope.eq('development'), ['admitted']].join(counts)
    counts[['mature', 'retained']] = counts[['mature', 'retained']].fillna(0).astype(int)
    counts['passes_both_floors'] = counts.passes_both_floors.eq(True)
    sensitivity_file = build.OUT / 'ex_post_sensitivity_by_month.csv'
    counts.to_csv(sensitivity_file)
    numbers = dict(
        linked_signal_rows=len(candidate), matches_with_v1_identity_through_end=int(has_path.size),
        matches_with_complete_second_snapshot=len(linked), shared_yahoo_lineage=int(linked.source_in_archive.eq('yahoo').sum()),
        different_source_tag=int(linked.source_in_archive.ne('yahoo').sum()),
        discrepancies_gt_5_bp=int(linked.gt_5_bp.sum()), discrepancies_gt_50_bp=int(linked.gt_50_bp.sum()),
        gt_50_bp_and_also_later_corroborated=int((linked.gt_50_bp & linked.positive_late_corroboration).sum()),
        gt_50_bp_among_new_assumption_dependent=int((linked.gt_50_bp & ~linked.positive_late_corroboration).sum()),
        proved_comparator_identity_mismatch=int(linked.confirmed_comparator_identity_mismatch.sum()),
        gt_50_bp_after_removing_proved_comparator_mismatch=int((linked.gt_50_bp &
                                                               ~linked.confirmed_comparator_identity_mismatch).sum()),
        flagged_corporate_action_rows=int(linked.confirmed_unreconciled_corporate_action.sum()),
        gt_50_bp_without_proved_mismatches_and_unreconciled_action=int((linked.gt_50_bp &
            ~linked.confirmed_comparator_identity_mismatch & ~linked.confirmed_unreconciled_corporate_action).sum()),
        observed_snapshot_rows_flagged_across_audits=int((observed & flagged).sum()),
        diagnostic_proxies_without_late_flags=int(counts.retained.sum()),
        diagnostic_months_passing_floors_without_late_flags=int(counts.passes_both_floors.sum()),
        diagnostic_blocks_after_late_flags=build.continuous_blocks(counts.passes_both_floors, counts.retained),
        maximum_absolute_error=float(linked.absolute_error.max()), code_sha256=history.digest(Path(__file__)),
        input_sha256=input_sums, report_sha256=history.digest(output_file),
        examples_sha256=history.digest(examples_file), sensitivity_sha256=history.digest(sensitivity_file),
        final_period_outcomes_computed=0,
        caveat='The issuer bridge is conditional, shared Yahoo or upstream lineage is possible, and neither snapshot proves first vintage.')
    history.write_json(build.OUT / 'source_sensitivity.json', numbers)
    print(f"Compared {len(linked)} overlapping paths, absolute difference > 50 bp on {int(linked.gt_50_bp.sum())}.")


if __name__ == '__main__':
    main()
