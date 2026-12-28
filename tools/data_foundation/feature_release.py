"""Join verified development features and retain labels in a separate table."""

from argparse import ArgumentParser
from pathlib import Path
import json

import numpy as np
import pandas as pd

from tools.data_foundation.s02_aon_overlay import apply_row_overlay
from tools.stage_close.s03 import ROOT, file_info, save_json


RESEARCH = ROOT / 'research'
BASE = RESEARCH / 'data_foundation'
OUT = RESEARCH / 'stages/s03/feature_release'
KEY = ['signal_date', 'security_id']
END = pd.Timestamp('2021-12-31')
MARKET = RESEARCH / 'stages/s03/market_features' / 'development_features.parquet'
FUNDAMENTAL = RESEARCH / 'stages/s03/fundamental_expansion_early' / 'features_development.parquet'
BASE_MARKET = BASE / 's02/price_features.parquet'
BASE_FUNDAMENTAL = BASE / 's03/features_development.parquet'
BASE_LABELS = BASE / 's02/development_outcomes.parquet'
HOLDER = BASE / 's04/development_holder_labels.parquet'
FEATURE_OVERLAY = RESEARCH / 'stages/s02/aon_overlay/price_features_overlay.parquet'
LABEL_OVERLAY = RESEARCH / 'stages/s02/aon_overlay/development_outcomes_overlay.parquet'
CFO = 'reported_operating_cashflow_total_to_assets_end'
MARKET_FIELDS = [
    'sma_gap_20', 'sma_gap_50', 'sma_gap_200', 'rsi_14', 'macd_12_26_pct',
    'macd_12_26_9_hist_pct', 'bollinger_z_20', 'volatility_252_annualized',
    'intraday_range_21_mean', 'parkinson_21_annualized', 'atr_14_pct', 'relative_volume_20', 'log_volume_z_20',
]
FUND_FIELDS = [
    'net_income_parent_to_assets', 'cash_to_assets', 'liabilities_to_assets', 'equity_parent_to_assets',
    'revenue_contracts_ex_tax_to_assets', 'sales_revenue_net_to_assets', 'capex_to_assets',
    'free_cash_flow_to_assets', 'asset_growth_same_filing',
]
ADMISSION_QUARANTINES = (
    RESEARCH / 'stages/s02/mdt_identity/quarantine_keys.csv',
    RESEARCH / 'stages/s02/identity_round2/admission_quarantine_keys.csv',
    RESEARCH / 'stages/s02/identity_round3/admission_quarantine_keys.csv',
)
OUTCOME_QUARANTINES = tuple(
    RESEARCH / f's02_identity_round{round_}/label_quarantine_keys.csv' for round_ in (2, 3))


def keyed(frame):
    frame = frame.copy()
    frame['signal_date'] = pd.to_datetime(frame.signal_date)
    assert frame[KEY].notna().all().all()
    out = frame.set_index(KEY, verify_integrity=True).sort_index()
    assert out.index.get_level_values('signal_date').max() <= END
    return out


def quarantine(paths):
    keys = pd.concat([pd.read_csv(path, usecols=KEY) for path in paths], ignore_index=True).drop_duplicates()
    return keyed(keys).index


def feature_coverage_by_year(table, name, counts):
    years = table.index.get_level_values('signal_date').year
    return (counts.groupby(years).agg(['sum', 'size']).rename(columns={'sum': 'observed', 'size': 'rows'})
            .assign(feature=name).rename_axis('year').reset_index())


def release():
    market_base = apply_row_overlay(pd.read_parquet(BASE_MARKET), pd.read_parquet(FEATURE_OVERLAY))
    features = keyed(market_base)
    denied = quarantine(ADMISSION_QUARANTINES)
    retained = features.index.difference(denied)
    features = features.loc[retained]
    eligible_cfo = keyed(pd.read_parquet(BASE_FUNDAMENTAL, columns=[*KEY, CFO])).reindex(retained)
    market = keyed(pd.read_parquet(MARKET))
    fund = keyed(pd.read_parquet(FUNDAMENTAL))
    for extra in (market, fund):
        assert extra.index.difference(keyed(market_base).index).empty

    features = features.join(eligible_cfo).join(market[MARKET_FIELDS]).join(fund[FUND_FIELDS])
    assert features.index.equals(retained)
    assert np.isfinite(features.to_numpy(dtype=float, na_value=np.nan)[features.notna().to_numpy()]).all()
    assert all('label' not in column and 'outcome' not in column for column in features.columns)

    # Estimate support from later outcomes only after the feature table is fixed.
    labels = keyed(apply_row_overlay(pd.read_parquet(BASE_LABELS), pd.read_parquet(LABEL_OVERLAY))).loc[retained]
    observed = (labels.outcome_category.eq('observed_archive_proxy')
                & labels.provider_adjusted_return_proxy.notna() & labels.available_at_utc.notna())
    columns = ['label_end_date', 'available_at_utc', 'provider_adjusted_return_proxy', 'status']
    labels = labels[columns].copy()
    suspect = labels.index.isin(quarantine(OUTCOME_QUARANTINES))
    labels.loc[suspect, 'status'] = 'quarantine_issue_boundary'
    labels.loc[~observed | suspect, 'provider_adjusted_return_proxy'] = np.nan
    observed = labels.provider_adjusted_return_proxy.notna()
    assert labels.loc[observed, 'label_end_date'].le(END).all()
    assert labels.loc[observed, 'available_at_utc'].ge(
        labels.loc[observed, 'label_end_date'].dt.tz_localize('UTC')).all()
    assert labels.loc[observed, 'available_at_utc'].le(END.tz_localize('UTC') + pd.Timedelta(hours=24)).all()
    holder = keyed(pd.read_parquet(HOLDER, columns=[*KEY, 'outcome_status'])).reindex(retained)
    holder_ok = holder.outcome_status.eq('complete_conditional_holder_path')

    has_market = features[MARKET_FIELDS].notna().any(axis=1)
    has_volume = features.relative_volume_20.notna()
    has_fund = features[FUND_FIELDS].notna().any(axis=1)
    rich_fund = features[FUND_FIELDS].notna().sum(axis=1).ge(3)
    full = has_market & rich_fund
    support = pd.DataFrame({
        'base_keys': 1, 'new_market': has_market, 'any_new_fundamental': has_fund,
        'relative_volume': has_volume, 'atr': features.atr_14_pct.notna(),
        'three_new_fundamentals': rich_fund, 'joint_new_market_and_three_fundamentals': full,
        'joint_with_archive_label': full & observed, 'joint_with_conditional_holder_path': full & holder_ok,
        'three_fundamentals_with_volume_and_label': rich_fund & has_volume & observed,
        'archive_labels': observed, 'conditional_holder_paths': holder_ok,
    }, index=retained)
    by_date = support.groupby(level='signal_date').sum()
    coverage = pd.concat([feature_coverage_by_year(features, name, features[name].notna())
                          for name in features.columns])
    denominators = {name: int(value) for name, value in support.sum().items()}
    result = {
        'period': [str(by_date.index.min().date()), str(by_date.index.max().date())],
        'signal_count': len(by_date), 'security_count': int(retained.get_level_values('security_id').nunique()),
        'excluded_identity_keys': len(market_base) - len(retained),
        'support_totals': denominators,
        'feature_columns': {'market': MARKET_FIELDS, 'fundamental': [CFO, *FUND_FIELDS]},
        'notes': 'Joint support counts are diagnostics. Features do not depend on future label availability.',
    }
    return features.reset_index(), labels.reset_index(), coverage, by_date, result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    features, labels, coverage, support, result = release()
    inputs = (BASE_MARKET, BASE_FUNDAMENTAL, BASE_LABELS, FEATURE_OVERLAY, LABEL_OVERLAY, MARKET, FUNDAMENTAL,
              HOLDER, *ADMISSION_QUARANTINES, *OUTCOME_QUARANTINES, Path(__file__))
    result['inputs'] = [file_info(path) for path in inputs]
    outputs = []
    for name, table in (('development_features.parquet', features), ('development_labels.parquet', labels),
                        ('feature_coverage_by_year.csv', coverage), ('joint_support_by_month.csv', support)):
        path = OUT / name
        include_index = name == 'joint_support_by_month.csv'
        if path.suffix == '.parquet':
            if args.check:
                pd.testing.assert_frame_equal(pd.read_parquet(path), table, check_exact=True)
            else:
                table.to_parquet(path, index=False)
        else:
            raw = table.to_csv(index=include_index, lineterminator='\n').encode()
            if args.check:
                assert path.read_bytes() == raw
            else:
                path.write_bytes(raw)
        outputs.append(file_info(path))
    result['outputs'] = outputs
    if args.check:
        assert json.loads((OUT / 'manifest.json').read_text(encoding='utf8')) == result
    else:
        save_json(OUT / 'manifest.json', result)
    print(json.dumps(result['support_totals']))


if __name__ == '__main__':
    main()
