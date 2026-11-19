"""Check the release using an event ledger separate from the label builder."""

from decimal import Decimal
from math import isclose

import pandas as pd

from tools.data_foundation.s04_close_paths import KEY, OUT, mark_paths, planned_paths, sources
from tools.stage_close.s03 import file_info, save_json


def verify_prefix():
    signals, bars, events, calendar, special, identity, terms, cutoff = sources()
    audited = {}
    clocks = tuple(pd.to_datetime(['2011-02-28', '2014-03-31', '2020-05-29', '2021-04-30']))
    for signal in clocks:
        plan = planned_paths(signals.loc[signals.signal_date.eq(signal)], calendar)
        last_observation = plan.entry.iloc[0] + pd.Timedelta(days=5)
        expected = mark_paths(plan, bars, events, calendar, special, identity, terms, cutoff)
        actual = mark_paths(plan, bars.loc[bars.date.le(last_observation)],
                            events.loc[events.date.le(last_observation)], calendar,
                            special, identity, terms.loc[terms.date.le(last_observation)], cutoff)
        fields = [*KEY, 'date', 'nominal_close_candidate_usd', 'event_status',
                  'quote_status', 'cash_usd', 'payable_on', 'share_factor_from_anchor']
        pd.testing.assert_frame_equal(expected.loc[expected.date.le(last_observation), fields],
                                      actual.loc[actual.date.le(last_observation), fields])
        audited[str(signal.date())] = {'signals': len(plan),
                                      'daily_rows_reproduced': int(actual.date.le(last_observation).sum())}
    return audited


def main():
    path_file = OUT / 'development_daily_paths.parquet'
    events_file = OUT / 'development_path_events.parquet'
    labels_file = OUT / 'development_holder_labels.parquet'
    candidate_file = OUT / 'scheduled_close_candidates.parquet'
    rows = pd.read_parquet(path_file).set_index([*KEY, 'date']).sort_index()
    events = pd.read_parquet(events_file)
    labels = pd.read_parquet(labels_file)
    candidates = pd.read_parquet(candidate_file)
    assert rows.index.is_unique and not labels.duplicated(KEY).any()
    assert rows.index.get_level_values('date').max() == pd.Timestamp('2021-12-31')
    assert labels.loc[labels.end.isna(), 'gross_holder_return_before_costs'].isna().all()
    first_marks = candidates.merge(labels, on=KEY, validate='one_to_one')
    assert first_marks.date.eq(first_marks.entry).all()
    pd.testing.assert_series_equal(first_marks.nominal_close_candidate_usd, first_marks.entry_close_usd,
                                   check_names=False)
    valued = rows.loc[rows.nominal_close_candidate_usd.notna()]
    overlap = valued.groupby(['security_id', 'date']).nominal_close_candidate_usd.agg(['min', 'max', 'size'])
    overlap = overlap.loc[overlap['size'].gt(1)].copy()
    overlap['max_difference_usd'] = (overlap['max'] - overlap['min']).round(2)
    conflicts = overlap.loc[overlap.max_difference_usd.gt(.01)]
    conflicts_file = OUT / 'overlapping_paths_price_conflicts.csv'
    conflicts.to_csv(conflicts_file)
    event_map = {key: tuple(group.sort_values('date').itertuples(index=False))
                 for key, group in events.groupby(KEY)}
    complete = labels.loc[labels.gross_holder_return_before_costs.notna()]
    reconstructed = {'total': 0, 'cash_cases': 0, 'splits_during_holding': 0, 'entry_cash_excluded': 0,
                     'receivables_at_exit': 0, 'largest_error': 0.0}
    for label in complete.itertuples(index=False):
        key = (label.signal_date, label.security_id)
        entry = rows.at[(*key, label.entry), 'nominal_close_candidate_usd']
        exit_mark = rows.at[(*key, label.end), 'nominal_close_candidate_usd']
        units = Decimal(1)
        cash = Decimal(0)
        receivables = Decimal(0)
        for event in event_map.get(key, ()):
            if event.date == label.entry:
                reconstructed['entry_cash_excluded'] += int(event.cash_usd > 0)
                continue
            assert label.entry < event.date <= label.end
            assert not event.basis_failure and not event.cash_failure
            ratio = Decimal(str(event.split_ratio))
            units *= ratio
            reconstructed['splits_during_holding'] += int(ratio != 1)
            amount = units * Decimal(str(event.cash_usd))
            if amount and event.payable_on > label.end:
                receivables += amount
            else:
                cash += amount
        value = (Decimal(str(exit_mark)) * units + cash + receivables) / Decimal(str(entry)) - 1
        error = abs(float(value) - label.gross_holder_return_before_costs)
        assert isclose(float(value), label.gross_holder_return_before_costs, abs_tol=1e-12, rel_tol=1e-12)
        reconstructed['total'] += 1
        reconstructed['cash_cases'] += int(cash + receivables > 0)
        reconstructed['receivables_at_exit'] += int(receivables > 0)
        reconstructed['largest_error'] = max(reconstructed['largest_error'], error)
    assert all(reconstructed[name] > 0 for name in (
        'cash_cases', 'splits_during_holding', 'entry_cash_excluded', 'receivables_at_exit'))
    result = {'decimal_replay': reconstructed, 'prefix_checks': verify_prefix(),
              'independently_anchored_path_overlap': {
                  'same_security_and_session': len(overlap),
                  'differences_above_one_cent': len(conflicts),
                  'largest_difference_usd': float(overlap.max_difference_usd.max()),
                  'conflicts': file_info(conflicts_file)},
              'inputs': [file_info(path) for path in (path_file, events_file, labels_file, candidate_file)],
              'code': file_info(OUT.parents[2] / 'tools/data_foundation/s04_verify_close_paths.py')}
    save_json(OUT / 'crosscheck.json', result)
    print({key: value for key, value in result.items() if key not in ('inputs', 'code')})


if __name__ == '__main__':
    main()
