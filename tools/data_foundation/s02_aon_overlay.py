"""Release a sparse S02 analytical overlay for the canceled AON ex-date."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as parquet

from tools.data_foundation import s02_panel as base
from tools.stage_close.s03 import save_json


ROOT = base.ROOT
OUT = ROOT / 'research/stages/s02/aon_overlay'
DAILY = base.OUT.parent / 's02_daily'
TERMS = ROOT / 'research/stages/s04/evidence_r3/cash/aon_2018_dividend_correction.json'
DIAGNOSTIC = ROOT / 'research/stages/s04/evidence_r4/aon/analytical_check.json'
CALENDAR = ROOT / base.SESSION_FILE
ARCHIVE = ROOT / base.ARCHIVE
RETURN = 'provider_adjusted_return_proxy'
KEY = base.KEY


def read_inputs():
    parent = base.OUT / 'run.json'
    daily = DAILY / 'manifest.json'
    files = [parent, daily, TERMS, DIAGNOSTIC, CALENDAR, ARCHIVE, OUT / 'protocol.json',
             base.OUT / 'admissions.parquet', base.OUT / 'price_features.parquet',
             base.OUT / 'development_outcomes.parquet', base.OUT / 'coverage_by_month.csv',
             base.OUT / 'development_quote_receipts.parquet',
             DAILY / 'development_warmup_closes.parquet', DAILY / 'development_signal_windows.parquet']
    protocol, terms, evidence, base_manifest, daily_manifest = map(
        base.read_json, [OUT / 'protocol.json', TERMS, DIAGNOSTIC, parent, daily])
    inputs = {path.relative_to(ROOT).as_posix(): base.checksum(path) for path in files}
    for key, digest in (base_manifest['input_hashes'] | base_manifest['outputs']).items():
        if key in inputs:
            assert inputs[key] == digest, key
    for entry in [*daily_manifest['outputs'], *daily_manifest['inputs'], *evidence['inputs']]:
        assert inputs[entry['path']] == entry['sha256'], entry['path']
    assert protocol['parent_release'] == base_manifest['run_id']
    assert protocol['development_end'] == base_manifest['configuration']['development_end']
    assert protocol['warmup_sessions'] == base_manifest['configuration']['warmup_sessions'] == daily_manifest['window_sessions']
    assert protocol['security_id'] == terms['security_id'] == evidence['security_id']
    assert protocol['provider_ticker'] == terms['symbol'] == evidence['only_apply_to_exact_archive_alias']
    return protocol, terms, evidence, base_manifest, inputs


def check_factor(protocol, terms, evidence, calendar):
    canceled = pd.Timestamp(terms['superseded_archive_ex_date'])
    effective = pd.Timestamp(terms['effective_ex_date'])
    previous = calendar.index[calendar.index.get_loc(canceled) - 1]
    pre_effective = calendar.index[calendar.index.get_loc(effective) - 1]
    days = [previous, canceled, pre_effective, effective]
    bars = pd.read_parquet(ARCHIVE, columns=['date', 'close', 'adj_close', 'source', 'dividends', 'stock_splits'],
                           filters=[('ticker', '==', protocol['provider_ticker']), ('date', 'in', days)])
    bars = bars.set_index('date').loc[days]
    assert bars.index.is_unique and bars.source.eq(protocol['provider_source']).all()
    assert bars[['close', 'adj_close']].gt(0).all(axis=None) and bars.stock_splits.eq(0).all()
    amount = float(terms['cash_usd_per_share'])
    assert bars.dividends.to_list() == [0, amount, 0, amount]
    ratios = bars.adj_close / bars.close
    factor = ratios.loc[canceled] / ratios.loc[previous]
    valid_ratio = ratios.loc[effective] / ratios.loc[pre_effective]
    assert factor == evidence['before_ex_multiply_price_level_by']
    assert valid_ratio == evidence['confirmed_ex_date_ratio_preserved']
    assert evidence['canceled_ex_date'] == canceled.date().isoformat()
    published = pd.Timestamp(terms['correction_published_at_utc'])
    available = calendar.at[canceled, 'daily_bar_available_at_utc']
    assert published < calendar.at[canceled, 'close_at_utc'] < available < calendar.at[canceled, 'signal_at_utc']
    assert calendar.at[canceled, 'signal_at_utc'] == pd.Timestamp(terms['affected_monthly_signal_at_utc'])
    return {
        'security_id': protocol['security_id'],
        'provider_ticker': protocol['provider_ticker'],
        'provider_source': protocol['provider_source'],
        'previous_session': previous.date().isoformat(),
        'canceled_ex_date': canceled.date().isoformat(),
        'retained_ex_date': effective.date().isoformat(),
        'published_at_utc': published.isoformat(),
        'first_assumed_usable_at_utc': available.isoformat(),
        'multiply_earlier_levels_by': float(factor),
        'affected_one_day_return_before': float(bars.at[canceled, 'adj_close'] / bars.at[previous, 'adj_close'] - 1),
        'affected_one_day_return_after': float(bars.at[canceled, 'close'] / bars.at[previous, 'close'] - 1),
        'retained_august_factor': float(valid_ratio),
    }


def repair_relative_window(closes, rule, *, security_id, provider_ticker, provider_source, as_of_utc):
    """Rebase a relative-return window with both adjacent sessions and a valid cutoff."""
    prior = pd.Timestamp(rule['previous_session'])
    event = pd.Timestamp(rule['canceled_ex_date'])
    if (security_id != rule['security_id'] or provider_ticker != rule['provider_ticker']
            or provider_source != rule['provider_source'] or prior not in closes.index or event not in closes.index
            or pd.Timestamp(as_of_utc) < pd.Timestamp(rule['first_assumed_usable_at_utc'])):
        return closes
    return closes.where(closes.index >= event, closes * rule['multiply_earlier_levels_by'])


def apply_row_overlay(base_rows, overlay_rows):
    """Replace exact S02 rows while preserving the parent schema and order."""
    assert base_rows.columns.equals(overlay_rows.columns)
    base_indexed = base_rows.set_index(KEY, verify_integrity=True)
    replacement = overlay_rows.astype(base_rows.dtypes).set_index(KEY, verify_integrity=True)
    assert replacement.index.isin(base_indexed.index).all()
    base_indexed.loc[replacement.index, replacement.columns] = replacement
    return base_indexed.reset_index().reindex(columns=base_rows.columns)


def build_features(protocol, calendar, rule, admissions, daily, full_features):
    alias_filter = [('provider_ticker', '==', rule['provider_ticker'])]
    windows = pd.read_parquet(DAILY / 'development_signal_windows.parquet', filters=alias_filter)
    windows = windows.merge(admissions[KEY + ['oldest_anchor', 'signal_at_utc', 'provider_ticker']],
                            on=KEY + ['provider_ticker'], validate='one_to_one')
    assert len(windows) == len(admissions)
    canceled = pd.Timestamp(rule['canceled_ex_date'])
    crosses = windows.first_session.lt(canceled) & windows.signal_date.ge(canceled)
    targets = windows.loc[crosses].copy()
    expected_signals = calendar.loc[protocol['fixture_window_first_signal']:
                                    protocol['fixture_window_last_signal']].query('is_month_end').index
    assert len(targets) == protocol['fixture_window_count'] and targets.security_id.eq(rule['security_id']).all()
    assert targets.signal_date.to_list() == expected_signals.to_list()
    width = protocol['warmup_sessions']
    saved = full_features.merge(windows[KEY], on=KEY, validate='one_to_one')
    revised = []
    changed_fields = {field: 0 for field in base.FEATURES}
    maximum_effect = {field: 0.0 for field in base.FEATURES}
    tol = protocol['tolerance_absolute']
    ticker = rule['provider_ticker']
    for row_index, row in windows.iterrows():
        days = calendar.loc[row.first_session:row.signal_date].index
        closes = daily.loc[days, 'adjusted_close_archive']
        assert len(days) == width and closes.gt(0).all()
        assert daily.loc[days, 'assumed_available_at_utc'].le(row.signal_at_utc).all()
        assert daily.loc[days, 'source'].eq(rule['provider_source']).all()
        identity = dict(security_id=row.security_id, provider_ticker=ticker, provider_source=rule['provider_source'])
        after = repair_relative_window(closes, rule, as_of_utc=row.signal_at_utc, **identity)
        assert (after is not closes) == bool(crosses.loc[row_index])
        if not crosses.loc[row_index]:
            continue
        point = saved.loc[saved.signal_date.eq(row.signal_date) & saved.security_id.eq(row.security_id), base.FEATURES]
        prefix = calendar.loc[:row.signal_date]
        inputs = (windows.loc[[row_index]], prefix, daily.source.to_frame(ticker).reindex(prefix.index))
        old, _ = base.calculate_features(*inputs, closes.to_frame(ticker).reindex(prefix.index), width)
        new, _ = base.calculate_features(*inputs, after.to_frame(ticker).reindex(prefix.index), width)
        np.testing.assert_allclose(old[base.FEATURES].to_numpy(), point.to_numpy(), rtol=0, atol=tol)
        change = (new[base.FEATURES] - old[base.FEATURES]).iloc[0].abs()
        for field in base.FEATURES:
            changed_fields[field] += int(change[field] > tol)
            maximum_effect[field] = max(maximum_effect[field], float(change[field]))
            if change[field] <= tol:
                new[field] = point[field].iloc[0]
        # Test the information prefix and the issuer-key and source boundaries independently of row selection.
        too_early = pd.Timestamp(rule['first_assumed_usable_at_utc']) - pd.Timedelta(microseconds=1)
        assert repair_relative_window(closes, rule, as_of_utc=too_early, **identity) is closes
        assert repair_relative_window(closes, rule, as_of_utc=row.signal_at_utc,
                                      **(identity | {'security_id': 'CUSIP.037389103'})) is closes
        assert repair_relative_window(closes, rule, as_of_utc=row.signal_at_utc,
                                      **(identity | {'provider_source': 'other'})) is closes
        deltas = after.pct_change() - closes.pct_change()
        assert deltas.index[deltas.abs().gt(tol)].tolist() == [canceled]
        np.testing.assert_allclose(after.pct_change().loc[canceled], rule['affected_one_day_return_after'],
                                   rtol=0, atol=tol)
        revised.append(new)
    return pd.concat(revised, ignore_index=True), {
        'checked_alias_windows': len(windows),
        'unaffected_alias_windows': len(windows) - len(revised),
        'affected_signal_windows': len(revised),
        'affected_window_signals': targets.signal_date.dt.strftime('%Y-%m-%d').to_list(),
        'changed_values_by_field': changed_fields,
        'maximum_absolute_change_by_field': maximum_effect,
    }


def build_label(protocol, calendar, rule, daily, outcomes):
    canceled = pd.Timestamp(rule['canceled_ex_date'])
    matches_alias = outcomes.provider_ticker.eq(rule['provider_ticker']) & outcomes.security_id.eq(rule['security_id'])
    crosses = outcomes.signal_date.lt(canceled) & outcomes.label_end_date.ge(canceled)
    revised = outcomes.loc[crosses & matches_alias].copy()
    assert len(revised) == 1
    row = revised.iloc[0]
    assert [dt.date().isoformat() for dt in (row.signal_date, row.label_end_date)] == protocol['fixture_label']
    assert row.outcome_category == 'observed_archive_proxy'
    assert row.available_at_utc == calendar.at[row.label_end_date, 'daily_bar_available_at_utc']
    days = calendar.loc[row.signal_date:row.label_end_date].index
    closes = daily.loc[days, 'adjusted_close_archive']
    assert daily.loc[days, 'source'].eq(rule['provider_source']).all() and closes.gt(0).all()
    assert closes.iloc[-1] / closes.iloc[0] - 1 == row[RETURN]
    after = repair_relative_window(closes, rule, security_id=row.security_id, provider_ticker=row.provider_ticker,
                                   provider_source=rule['provider_source'], as_of_utc=row.available_at_utc)
    value = after.iloc[-1] / after.iloc[0] - 1
    revised[RETURN] = value
    return revised.reset_index(drop=True), {
        'signal_date': row.signal_date.date().isoformat(),
        'label_end_date': row.label_end_date.date().isoformat(),
        'unchanged_assumed_available_at_utc': row.available_at_utc.isoformat(),
        'return_before': float(row[RETURN]),
        'return_after': float(value),
    }


def audit_scope(admissions, outcomes, cutoff, manifest):
    coverage = pd.read_csv(base.OUT / 'coverage_by_month.csv', parse_dates=['signal_date']).set_index('signal_date')
    assert not admissions.duplicated(KEY).any()
    assert not admissions.duplicated(['signal_date', 'provider_ticker']).any()
    for field in ['membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc']:
        assert admissions[field].notna().all() and admissions[field].le(admissions.signal_at_utc).all()
    assert coverage.index.to_period('M').equals(pd.period_range('2000-01', '2025-12', freq='M'))
    pd.testing.assert_series_equal(coverage.admitted, admissions.groupby('signal_date').size(), check_names=False)
    assert coverage.admitted.gt(0).all()
    quotes = pd.read_parquet(base.OUT / 'development_quote_receipts.parquet',
                             columns=KEY + ['first_vintage_verified'])
    assert not quotes.first_vintage_verified.any()
    reserved = coverage.index > cutoff
    assert coverage.loc[reserved, ['observed_archive_proxy', 'unknown', 'right_censored',
                                   'next_session_quote_observed']].isna().all(axis=None)
    assert outcomes.signal_date.le(cutoff).all() and quotes.signal_date.le(cutoff).all()
    assert outcomes.label_end_date.dropna().le(cutoff).all()
    unknown = outcomes.outcome_category.eq('unknown')
    assert outcomes.loc[unknown, [RETURN, 'available_at_utc']].isna().all(axis=None)
    ranges = admissions.groupby(['provider_ticker', 'security_id']).signal_date.agg(['min', 'max']).reset_index()
    aliases = ranges.merge(ranges, on='provider_ticker', suffixes=('_a', '_b'))
    alias_pairs = aliases.loc[aliases.security_id_a.lt(aliases.security_id_b)]
    overlapping = alias_pairs.min_a.le(alias_pairs.max_b) & alias_pairs.min_b.le(alias_pairs.max_a)
    windows = pd.read_parquet(DAILY / 'development_signal_windows.parquet')
    histories = windows.groupby(['provider_ticker', 'security_id']).signal_date.agg(['min', 'max']).reset_index()
    histories = histories.sort_values(['provider_ticker', 'min'])
    previous = histories.groupby('provider_ticker')[['security_id', 'max']].shift()
    histories[['previous_issue', 'previous_last_signal']] = previous
    transitions = histories.loc[histories.previous_issue.notna()]
    transition_windows = windows.merge(transitions[['provider_ticker', 'security_id', 'previous_last_signal']],
                                       on=['provider_ticker', 'security_id'], validate='many_to_one')
    close_to_transition = transition_windows.loc[transition_windows.first_session.le(transition_windows.previous_last_signal)]
    return {
        'S02.1': {
            'dated_admission_rows': len(admissions),
            'distinct_issue_keys': int(admissions.security_id.nunique()),
            'archive_aliases_recorded_against_multiple_issue_keys': int(
                admissions.groupby('provider_ticker').security_id.nunique().gt(1).sum()),
            'same_date_alias_collisions': 0,
            'distinct_issue_pairs_for_reused_aliases': len(alias_pairs),
            'overlapping_observed_admission_ranges_for_reused_aliases': int(overlapping.sum()),
            'consecutive_issue_transitions_in_development_windows': len(transitions),
            'warmup_windows_reaching_previous_issue_last_admitted_signal': len(close_to_transition),
            'transitions_with_such_windows': int(close_to_transition[['provider_ticker', 'security_id']].drop_duplicates().shape[0]),
            'such_windows_by_alias': close_to_transition.provider_ticker.value_counts().sort_index().to_dict(),
            'issue_title_equal_to_issuer_name': int(admissions.issue_title.eq(admissions.issuer_name).sum()),
            'explicit_share_class_field': 'share_class' in admissions,
        },
        'S02.2': {
            'monthly_dates': len(coverage),
            'spy_dates': int(coverage.membership_cohort.eq('SPY').sum()),
            'alternate_cohort_dates': int(coverage.membership_cohort.ne('SPY').sum()),
            'dates_with_at_least_200_admitted_issues': int(coverage.admitted.ge(200).sum()),
            'minimum_early_admissions': int(coverage.loc['2000':'2002', 'admitted'].min()),
            'early_dates_with_at_least_200_admitted_issues': int(coverage.loc['2000':'2002', 'admitted'].ge(200).sum()),
            'development_outcomes': outcomes.outcome_category.value_counts().to_dict(),
            'unknown_outcomes_by_status': outcomes.loc[unknown, 'status'].value_counts().to_dict(),
            'reserved_admission_only_rows': int(admissions.signal_date.gt(cutoff).sum()),
        },
        'S02.3': {
            'first_historical_bar_versions_verified': int(quotes.first_vintage_verified.sum()),
            'development_quote_receipt_rows': len(quotes),
            'signal_policy': manifest['configuration']['outcome_policy'],
        },
    }


def run(check):
    protocol, terms, evidence, base_manifest, inputs = read_inputs()
    cutoff = pd.Timestamp(protocol['development_end'])
    calendar, _ = base.read_calendar(base.Inputs(), base_manifest['configuration'])
    calendar = calendar.loc[:cutoff]
    closes_at = pd.read_csv(CALENDAR, usecols=['date', 'close_at_utc'], parse_dates=['date']).set_index('date')
    calendar['close_at_utc'] = pd.to_datetime(closes_at.close_at_utc, utc=True, format='mixed')
    rule = check_factor(protocol, terms, evidence, calendar)
    admissions = pd.read_parquet(base.OUT / 'admissions.parquet')
    features = pd.read_parquet(base.OUT / 'price_features.parquet')
    outcomes = pd.read_parquet(base.OUT / 'development_outcomes.parquet')
    daily = pd.read_parquet(DAILY / 'development_warmup_closes.parquet',
                            filters=[('provider_ticker', '==', rule['provider_ticker'])])
    daily = daily.set_index('session_date').sort_index()
    assert daily.index.is_unique and daily.index.max() <= cutoff
    feature_rows, feature_check = build_features(protocol, calendar, rule,
                                                 admissions.loc[admissions.provider_ticker.eq(rule['provider_ticker'])
                                                                & admissions.signal_date.le(cutoff)], daily, features)
    label_rows, label_check = build_label(protocol, calendar, rule, daily, outcomes)
    assert features.signal_date.le(cutoff).all() and label_rows.label_end_date.le(cutoff).all()
    for original, patch in ((features, feature_rows), (outcomes, label_rows)):
        combined = apply_row_overlay(original, patch)
        pd.testing.assert_frame_equal(combined[KEY], original[KEY], check_exact=True)
        changed = pd.MultiIndex.from_frame(original[KEY]).isin(pd.MultiIndex.from_frame(patch[KEY]))
        pd.testing.assert_frame_equal(combined.loc[~changed], original.loc[~changed], check_exact=True)
        pd.testing.assert_frame_equal(combined.loc[changed].reset_index(drop=True), patch, check_exact=True)
    revised_labels = apply_row_overlay(outcomes, label_rows)
    pd.testing.assert_frame_equal(revised_labels.drop(columns=RETURN), outcomes.drop(columns=RETURN), check_exact=True)
    reports = {
        'id': protocol['id'],
        'parent_release': protocol['parent_release'],
        'stage': protocol['stage'],
        'development_end': protocol['development_end'],
        'seed': protocol['seed'],
        'daily_relative_adjustment': rule,
        'checks': {'features': feature_check, 'label': label_check,
                   'current_s02_scope': audit_scope(admissions, outcomes, cutoff, base_manifest)},
        'scope': {'admission_rows_replaced': 0, 'feature_rows_replaced': len(feature_rows),
                  'label_rows_replaced': len(label_rows), 'nominal_prices_or_cash_events_replaced': 0,
                  'feature_rows_with_unchanged_values': len(features) - len(feature_rows),
                  'label_rows_with_unchanged_values': len(outcomes) - len(label_rows)},
        'input_hashes': inputs,
        'code_version_or_hash': base.checksum(Path(__file__)),
        'outputs': {},
    }
    for name, frame in [('price_features', feature_rows), ('development_outcomes', label_rows)]:
        assert not frame.duplicated(KEY).any()
        path = OUT / f'{name}_overlay.parquet'
        if check:
            saved = pd.read_parquet(path).astype(frame.dtypes)
            pd.testing.assert_frame_equal(saved, frame, check_exact=True)
        else:
            frame.to_parquet(path, index=False)
        assert parquet.read_schema(base.OUT / f'{name}.parquet').equals(parquet.read_schema(path))
        reports['outputs'][path.relative_to(ROOT).as_posix()] = base.checksum(path)
    receipt = OUT / 'manifest.json'
    if check:
        assert base.read_json(receipt) == reports
    else:
        save_json(receipt, reports)
    print(f"{reports['id']}: {len(feature_rows)} feature windows, {len(label_rows)} label, checks passed")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify saved outputs without changing files.')
    run(parser.parse_args().check)
