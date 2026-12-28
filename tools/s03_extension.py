"""Audit continuation from dated US equity CUSIP/LEI to SEC CFO/Assets coverage."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s03_bridge import BRIDGE, FACTS, S02, S03, check_frozen
from tools.stage_close.s03 import EXACT, ROOT, file_info, latest_exact, load_json, save_json


OUT = ROOT / 'research/stages/s03/extension'
RECENT = ROOT / 'research/stage_close/s02_recent'
HOLDINGS = S02 / 'local/primary_schedule_holdings.parquet'
ELIGIBILITY = S02 / 'local/eligibility.parquet'
LATE_ELIGIBILITY = RECENT / 'local/eligibility.parquet'
IDENTITY_ADJUDICATIONS = ROOT / 'research/stages/s02/final/identity_adjudications.csv'
DEVELOPMENT_PROVENANCE = ROOT / 'research/stages/s03/bridge/provenance_development.parquet'
ANCHOR_END = '2021-12-31'
END = '2025-12-31'


def valid_lei(value):
    if not isinstance(value, str) or len(value) != 20 or not value.isascii() or not value.isalnum():
        return False
    numeric = ''.join(character if character.isdigit() else str(ord(character) - 55) for character in value.upper())
    return int(numeric) % 97 == 1


def source_frames():
    original = load_json(S02 / 'build_manifest.json')['outputs']
    recent = load_json(RECENT / 'build_manifest.json')['outputs']
    annual = {item['path']: item['sha256'] for item in load_json(S03 / 'long_manifest.json')['inputs']}
    hashes = {**original, **recent, **annual}
    paths = (HOLDINGS, ELIGIBILITY, LATE_ELIGIBILITY, BRIDGE, FACTS)
    receipts = [check_frozen(path, hashes[path.relative_to(ROOT).as_posix()]) for path in paths]

    columns = ['signal_date', 'security_id', 'signal_at_utc', 'membership_accession', 'analytical_eligible']
    base = pd.read_parquet(ELIGIBILITY, columns=columns)
    base = base.loc[base.analytical_eligible, columns[:-1]]
    late = pd.read_parquet(LATE_ELIGIBILITY, columns=[*columns[2:], 'signal_date', 'cusip'])
    late['security_id'] = 'CUSIP.' + late.cusip
    late = late.loc[late.analytical_eligible, columns[:-1]]
    assert base.signal_date.max() < late.signal_date.min()
    roster = pd.concat([base, late], ignore_index=True)
    roster['signal_date'] = roster.signal_date.dt.strftime('%Y-%m-%d')
    assert not roster.duplicated(['signal_date', 'security_id']).any()

    holdings = pd.read_parquet(HOLDINGS, columns=['accession', 'cusip', 'lei', 'available_at_utc'])
    holdings = holdings.loc[holdings.cusip.notna()].copy()
    holdings['security_id'] = 'CUSIP.' + holdings.cusip
    valid = {value for value in holdings.lei.dropna().unique() if valid_lei(value)}
    holdings['lei'] = holdings.lei.where(holdings.lei.isin(valid))
    assert not holdings.duplicated(['accession', 'security_id']).any()
    holdings = holdings.rename(columns={'accession': 'membership_accession', 'available_at_utc': 'holding_available_at'})
    linked = roster.merge(holdings.drop(columns='cusip'), on=['membership_accession', 'security_id'],
                          how='left', validate='many_to_one')
    assert linked.loc[linked.holding_available_at.notna(), 'holding_available_at'].le(
        linked.loc[linked.holding_available_at.notna(), 'signal_at_utc']).all()

    bridge = pd.read_parquet(BRIDGE, columns=['signal_date', 'security_id', 'issuer_cik', 'issuer_link_valid_from'])
    for field in ['signal_date', 'issuer_link_valid_from']:
        bridge[field] = pd.to_datetime(bridge[field]).dt.strftime('%Y-%m-%d')
    seed = linked.loc[linked.signal_date.le(ANCHOR_END) & linked.lei.notna()].merge(
        bridge, on=['signal_date', 'security_id'], how='inner', validate='one_to_one')
    late_only = linked.loc[linked.signal_date.gt(ANCHOR_END) & linked.signal_date.le(END)].copy()
    assert not late_only.empty and late_only.signal_date.nunique() == 48

    annual = pd.read_parquet(FACTS, filters=[('available_date', '<=', END)]).rename(
        columns={'filed': 'source_filed', 'cfo_usd': 'numerator', 'assets_usd': 'denominator'})
    annual['version_id'] = annual.accession
    return seed, late_only, holdings, annual, receipts


def select_rows(seed, late, holdings, annual):
    by_issue = {key: tuple(group.itertuples(index=False))
                for key, group in seed.groupby('security_id')}
    ciks_by_lei = seed.groupby('lei').issuer_cik.agg(set).to_dict()
    history_by_issue = {key: tuple(group.sort_values('holding_available_at').itertuples(index=False))
                        for key, group in holdings.loc[holdings.lei.notna()].groupby('security_id')}
    facts_by_cik = {key: tuple(group.itertuples(index=False)) for key, group in annual.groupby('cik')}
    results = []
    for row in late.itertuples(index=False):
        result = {'signal_date': row.signal_date, 'security_id': row.security_id, 'membership_accession': row.membership_accession,
                  'lei': row.lei, 'issuer_cik': None, 'anchor_signal_date': None, 'anchor_accession': None,
                  'report_accession': None, 'period_end': None, 'available_date': None, EXACT: None}
        if pd.isna(row.lei):
            result['status'] = 'no_valid_published_lei_for_cusip'
        else:
            evidence = by_issue.get(row.security_id, ())
            compatible = [item for item in evidence if item.lei == row.lei]
            if not compatible:
                result['status'] = 'no_pre2022_cusip_lei_and_cik_anchor'
            elif len(ciks_by_lei[row.lei]) != 1 or len({item.issuer_cik for item in evidence}) != 1:
                result['status'] = 'conflicting_cik_evidence'
            else:
                anchor = min(compatible, key=lambda item: item.signal_date)
                changed = any(item.lei != row.lei for item in history_by_issue[row.security_id]
                              if anchor.holding_available_at <= item.holding_available_at <= row.signal_at_utc)
                if changed:
                    result['status'] = 'contradictory_later_published_lei'
                else:
                    assert anchor.signal_date <= ANCHOR_END < row.signal_date
                    pool = [item for item in facts_by_cik.get(anchor.issuer_cik, ())
                            if item.available_date >= anchor.issuer_link_valid_from]
                    status, fact = latest_exact(pool, row.signal_date, date.fromisoformat(row.signal_date))
                    result.update(issuer_cik=anchor.issuer_cik, anchor_signal_date=anchor.signal_date,
                                  anchor_accession=anchor.membership_accession, status=status)
                    if fact is not None:
                        assert fact.source_filed < row.signal_date and fact.available_date <= row.signal_date
                        result.update(report_accession=fact.accession, period_end=fact.period_end,
                                      available_date=fact.available_date, **{EXACT: fact.cfo_to_assets})
        results.append(result)
    return pd.DataFrame(results)


def main():
    seed, late, holdings, annual, receipts = source_frames()
    adjudications = pd.read_csv(IDENTITY_ADJUDICATIONS, dtype=str)
    development = pd.read_parquet(DEVELOPMENT_PROVENANCE, columns=['security_id', 'signal_date', 'issuer_cik', EXACT])
    development['signal_date'] = pd.to_datetime(development.signal_date).dt.strftime('%Y-%m-%d')
    invalid_development_links = 0
    for rule in adjudications.itertuples(index=False):
        stale = development.loc[development.security_id.eq(rule.security_id) &
                                development.issuer_cik.eq(rule.frozen_comparator_cik) &
                                development.signal_date.lt(rule.end_date_exclusive)]
        assert stale[EXACT].isna().all()
        invalid_development_links += len(stale)
        assert not (seed.security_id.eq(rule.security_id) & seed.issuer_cik.eq(rule.frozen_comparator_cik) &
                    seed.signal_date.lt(rule.end_date_exclusive)).any()
    receipts.extend([file_info(IDENTITY_ADJUDICATIONS), file_info(DEVELOPMENT_PROVENANCE)])
    result = select_rows(seed, late, holdings, annual)
    assert result[EXACT].notna().eq(result.status.eq('observed_asof_in_saved_snapshot')).all()
    observed = result.loc[result[EXACT].notna()]
    formula_keys = ['issuer_cik', 'report_accession', 'period_end', 'available_date']
    facts_for_checks = annual.rename(columns={'cik': 'issuer_cik', 'accession': 'report_accession'})
    formulas = facts_for_checks[formula_keys + ['numerator', 'denominator']].drop_duplicates()
    compared = observed.merge(formulas, on=formula_keys, validate='many_to_one', indicator=True)
    assert len(compared) == len(observed) and compared._merge.eq('both').all()
    recalculated = [float(Decimal(num) / Decimal(denom))
                    for num, denom in compared[['numerator', 'denominator']].itertuples(index=False, name=None)]
    np.testing.assert_array_equal(compared[EXACT], recalculated)
    checks = []
    for signal in ['2022-06-30', '2023-12-29', '2024-10-31', END]:
        keys = late.loc[late.signal_date.eq(signal)]
        assert len(keys) > 0
        before = holdings.loc[holdings.holding_available_at.le(keys.signal_at_utc.min())]
        facts = annual.loc[annual.available_date.le(signal)]
        future = annual.loc[annual.available_date.gt(signal)].assign(cfo_to_assets=-999.0)
        expected = result.loc[result.signal_date.eq(signal)].reset_index(drop=True)
        pd.testing.assert_frame_equal(expected, select_rows(seed, keys, before, facts))
        pd.testing.assert_frame_equal(expected, select_rows(seed, keys, before, pd.concat([facts, future])))
        checks.append(signal)
    coverage = result.assign(links=result.issuer_cik.notna(), cfo_rows=result[EXACT].notna()).groupby('signal_date').agg(
        price_rows=('security_id', 'size'), linked_rows=('links', 'sum'), cfo_rows=('cfo_rows', 'sum'))
    OUT.mkdir(parents=True, exist_ok=True)
    coverage.to_csv(OUT / 'coverage.csv')
    # The detailed identity and feature audit stays local with other reserved-period input data.
    result.to_parquet(OUT / 'reserved_provenance.parquet', index=False)
    summary = {'status': 'passed_conditional_cusip_lei_extension', 'months': len(coverage),
               'price_rows': int(coverage.price_rows.sum()), 'linked_rows': int(coverage.linked_rows.sum()),
               'observed_cfo_rows': int(coverage.cfo_rows.sum()), 'cfo_rows_min_max': [int(coverage.cfo_rows.min()), int(coverage.cfo_rows.max())],
               'independent_ratio_checks': len(recalculated),
               'historical_anchor_cusips': int(seed.security_id.nunique()),
               'rejected_historical_links_without_cfo_values': invalid_development_links,
               'status_counts': result.status.value_counts().to_dict(), 'prefix_checks': checks,
               'heldout_returns_read': False, 'models_fitted': 0, 'inputs': receipts, 'code': file_info(Path(__file__)),
               'outputs': [file_info(OUT / name) for name in ('coverage.csv', 'reserved_provenance.parquet')]}
    save_json(OUT / 'verification.json', summary)
    print({key: value for key, value in summary.items() if key not in {'inputs', 'outputs', 'code'}})


if __name__ == '__main__':
    main()
