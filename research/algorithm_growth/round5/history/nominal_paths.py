"""Protect dated nominal replay against missing archive dividend rows."""

import numpy as np
import pandas as pd


KEY = ['signal_date', 'security_id', 'date']


def bridge_events(signals, groups, bars, original, release):
    """Use confirmed v1 cash terms where certified, quarantine unmatched market flags."""
    dividend_bars = bars.loc[bars.dividends.gt(0), ['date', 'source_symbol', 'dividends', 'stock_splits']]
    clocks = signals[['signal_date', 'security_id', 'v1_security_id', 'source_symbol', 'provider_to_nominal_scale']]
    intervals = clocks.merge(groups, on='signal_date', how='inner', validate='many_to_one')
    hits = intervals.merge(dividend_bars, on='source_symbol', how='inner', validate='many_to_many')
    hits = hits.loc[hits.date.between(hits.next_scheduled_session, hits.end)]
    missing = hits.merge(original[KEY], on=KEY, how='left', indicator=True, validate='one_to_one')
    missing = missing.loc[missing._merge.eq('left_only')].drop(columns='_merge')
    if missing.empty:
        return original, {'unindexed_dividend_confirmed': 0, 'unindexed_dividend_pending': 0}
    evidence = release.loc[release.event_type.eq('dividends')].rename(
        columns={'event_date': 'date', 'security_id': 'v1_security_id'})
    registry = ['date', 'source_symbol', 'v1_security_id']
    evidence = evidence.drop_duplicates(registry, keep=False)
    tests = missing.merge(evidence, on=registry, how='left', validate='many_to_one')
    dated = pd.to_datetime(tests.payment_date, errors='coerce')
    amount = tests.dividends * tests.provider_to_nominal_scale
    difference = (amount - tests.cash_amount_independent).abs()
    same_amount = difference <= np.maximum(.00051, tests.cash_amount_independent * .0005)
    ready = (tests.cash_match.eq(True) & dated.ge(tests.date) & tests.cash_source_sha256.notna()
             & tests.cash_source_tier.notna() & tests.cash_currency_independent.eq('USD') & same_amount
             & tests.stock_splits.eq(0))
    supplements = tests.assign(
        event_type='dividends',
        split_ratio=1.,
        cash_usd=tests.cash_amount_independent.where(ready, 0.),
        payable_on=dated.where(ready),
        basis_failure=False,
        cash_failure=~ready,
        event_status=np.where(ready, 'authenticated_v1_cash_event_outside_s04_path_register',
                              'unresolved_archive_cash_event_outside_s04_path_register'),
        event_evidence=tests.cash_primary_url.astype('string').fillna(tests.cash_source_file.astype('string'))
                       .where(ready, 'archive cash flag only'),
        cash_source_grade=tests.cash_source_tier.where(ready, ''),
    )
    columns = original.columns
    return pd.concat([original, supplements[columns]], ignore_index=True), {
        'unindexed_dividend_confirmed': int(ready.sum()),
        'unindexed_dividend_pending': int((~ready).sum()),
    }
