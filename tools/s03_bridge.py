"""Join exact SEC annual CFO/Assets to the conditional dated S02 issuer bridge."""

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import EXACT, ROOT, file_info, latest_exact, load_json, save_json


OUT = ROOT / 'research/stages/s03/bridge'
S02 = ROOT / 'research/stage_close/s02'
S03 = ROOT / 'research/stage_close/s03'
FACTS = ROOT / 'data/long_history/fundamentals/companyfacts_cfo_versions.parquet'
CUTOFF = '2021-12-31'
KEYS = ['signal_date', 'security_id']
PRICE_FIELDS = ['momentum_21', 'momentum_63', 'momentum_126', 'momentum_252',
                'volatility_21_annualized', 'volatility_63_annualized', 'drawdown_252']
BRIDGE = S02 / 'local/conditional_v1_cik_bridge.parquet'
PRICES = S02 / 'local/price_features.parquet'


def check_frozen(path, expected):
    details = file_info(path)
    assert details['sha256'] == expected, details['path']
    return details


def choose_facts(rows, facts):
    by_cik = {key: tuple(group.itertuples(index=False)) for key, group in facts.groupby('cik')}
    result = []
    for row in rows.itertuples(index=False):
        if pd.isna(row.issuer_cik):
            status, selected = 'no_conditional_issuer_link', None
        else:
            assert row.issuer_link_valid_from <= row.signal_date < row.issuer_link_valid_to_exclusive
            valid_versions = [fact for fact in by_cik.get(row.issuer_cik, ())
                              if row.issuer_link_valid_from <= fact.available_date < row.issuer_link_valid_to_exclusive]
            status, selected = latest_exact(valid_versions, row.signal_date, date.fromisoformat(row.signal_date))
        chosen = (None,) * 6 if selected is None else (
            selected.accession, selected.period_end, selected.source_filed, selected.available_date,
            selected.cfo_to_assets, selected.source_sha256,
        )
        result.append((*chosen, status))
    return pd.DataFrame(result, columns=['accession', 'period_end', 'source_filed',
                                         'available_date', EXACT, 'source_sha256', 'fundamental_status'])


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    s02_manifest = load_json(S02 / 'build_manifest.json')
    s03_manifest = load_json(S03 / 'long_manifest.json')
    facts_refs = [entry for entry in s03_manifest['inputs'] if entry['path'] == FACTS.relative_to(ROOT).as_posix()]
    assert len(facts_refs) == 1
    paths = [check_frozen(path, s02_manifest['outputs'][path.relative_to(ROOT).as_posix()])
             for path in (BRIDGE, PRICES)]
    paths.append(check_frozen(FACTS, facts_refs[0]['sha256']))

    prices = pd.read_parquet(PRICES, filters=[('signal_date', '<=', pd.Timestamp(CUTOFF))])
    prices['signal_date'] = prices.signal_date.dt.strftime('%Y-%m-%d')
    bridge = pd.read_parquet(BRIDGE)
    time_fields = ['signal_date', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive']
    for field in time_fields:
        bridge[field] = pd.to_datetime(bridge[field]).dt.strftime('%Y-%m-%d')
    bridge = bridge.loc[bridge.signal_date.le(CUTOFF)]
    assert not prices.duplicated(KEYS).any() and not bridge.duplicated(KEYS).any()
    assert np.isfinite(prices[PRICE_FIELDS].to_numpy()).all() and prices.signal_date.max() <= CUTOFF
    assert bridge.issuer_cik.str.fullmatch(r'\d{10}').all()

    facts = pd.read_parquet(FACTS, filters=[('available_date', '<=', CUTOFF)]).rename(
        columns={'filed': 'source_filed', 'cfo_usd': 'numerator', 'assets_usd': 'denominator'})
    facts['version_id'] = facts.accession
    assert facts.available_date.max() <= CUTOFF
    joined = prices.merge(bridge, on=KEYS, how='left', validate='one_to_one')
    dated = choose_facts(joined, facts)
    observed = dated[EXACT].notna()
    assert observed.equals(dated.fundamental_status.eq('observed_asof_in_saved_snapshot'))
    assert dated.loc[observed, 'available_date'].le(joined.loc[observed, 'signal_date']).all()
    assert dated.loc[observed, 'available_date'].ge(joined.loc[observed, 'issuer_link_valid_from']).all()
    assert dated.loc[observed, 'source_filed'].lt(joined.loc[observed, 'signal_date']).all()
    assert dated.loc[observed, 'available_date'].eq(
        (pd.to_datetime(dated.loc[observed, 'source_filed']) + pd.Timedelta(days=1)).dt.strftime('%Y-%m-%d')).all()

    selected_inputs = joined.loc[observed, ['issuer_cik']].join(dated.loc[observed])
    formula_keys = ['issuer_cik', 'accession', 'period_end', 'source_filed', 'available_date', 'source_sha256']
    raw_values = facts.rename(columns={'cik': 'issuer_cik'})[formula_keys + ['numerator', 'denominator']]
    raw_values = raw_values.drop_duplicates()
    selected_inputs = selected_inputs.merge(raw_values, on=formula_keys, validate='many_to_one', how='left', indicator=True)
    assert selected_inputs._merge.eq('both').all()
    recalculated = np.array([float(Decimal(numerator) / Decimal(denominator))
                             for numerator, denominator in selected_inputs[['numerator', 'denominator']]
                             .itertuples(index=False, name=None)])
    np.testing.assert_array_equal(recalculated, selected_inputs[EXACT].to_numpy())

    prefix_dates = ['2010-12-31', '2014-06-30', '2017-12-29', '2020-03-31', CUTOFF]
    for signal in prefix_dates:
        keep = joined.signal_date.eq(signal)
        expected = dated.loc[keep].reset_index(drop=True)
        assert len(expected) > 0
        past = facts.loc[facts.available_date.le(signal)]
        later = facts.loc[facts.available_date.gt(signal)].assign(cfo_to_assets=-999.0, numerator='-999999')
        for visible in (past, pd.concat([past, later], ignore_index=True)):
            pd.testing.assert_frame_equal(expected, choose_facts(joined.loc[keep], visible))

    panel = pd.concat([joined, dated], axis=1)
    features = panel[KEYS + PRICE_FIELDS + [EXACT]]
    coverage = panel.assign(conditional_issuer=panel.issuer_cik.notna(), exact_cfo=observed).groupby('signal_date').agg(
        price_rows=('security_id', 'size'), conditional_links=('conditional_issuer', 'sum'), exact_cfo=('exact_cfo', 'sum'))
    assert len(panel) == len(prices) and int(coverage.conditional_links.sum()) <= len(bridge)
    features.to_parquet(OUT / 'features_development.parquet', index=False)
    panel.drop(columns=PRICE_FIELDS).to_parquet(OUT / 'provenance_development.parquet', index=False)
    coverage.to_csv(OUT / 'coverage_development.csv')
    metrics = {'status': 'passed_conditional_issuer_scope', 'cutoff': CUTOFF,
               'price_rows': len(panel), 'dates': len(coverage), 'linked_rows': int(panel.issuer_cik.notna().sum()),
               'exact_cfo_rows': int(observed.sum()), 'exact_cfo_securities': int(panel.loc[observed, 'security_id'].nunique()),
               'independent_ratio_checks': len(recalculated),
               'first_observed_date': dated.loc[observed, 'available_date'].min(),
               'first_observed_signal': panel.loc[observed, 'signal_date'].min(),
               'coverage_by_status': dict(Counter(dated.fundamental_status)), 'prefix_tests': prefix_dates,
               'inputs': paths, 'code': file_info(Path(__file__)),
               'outputs': [file_info(path) for path in sorted(OUT.glob('*')) if path.suffix in {'.csv', '.parquet'}],
               'targets_read': False, 'models_fitted': 0}
    save_json(OUT / 'verification.json', metrics)
    print({key: value for key, value in metrics.items() if key not in ('inputs', 'code', 'outputs')})


if __name__ == '__main__':
    main()
