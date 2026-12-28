"""Check whether the S02 quarantine changes the S04 3bp control paths."""

from datetime import date
from pathlib import Path
import csv

import pandas as pd

from tools.data_foundation import s04_long_3bp as base
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = base.OUT
QUARANTINES = (
    ROOT / 'research/stages/s02/mdt_identity/quarantine_keys.csv',
    ROOT / 'research/stages/s02/identity_round2/admission_quarantine_keys.csv',
    ROOT / 'research/stages/s02/identity_round3/admission_quarantine_keys.csv',
)


def main():
    plan = load_json(base.by_start.PROTOCOL)
    frozen = OUT / 'result.json'
    reported = load_json(frozen)
    inputs = base.prior.load_r4_inputs()
    entries = pd.concat(pd.read_csv(path, usecols=['signal_date', 'security_id']) for path in QUARANTINES)
    invalid = entries.groupby('signal_date').security_id.apply(set).to_dict()
    edited = {}
    target_edits = []
    for day, original in inputs[2].items():
        banned = invalid.get(str(day), set())
        current = original.loc[~original.security_id.isin(banned)] if banned else original
        edited[day] = current
        if len(original) != len(current):
            for policy, count in plan['controls'].items():
                sort = ['volatility_63_annualized', 'security_id'] if policy.endswith('low_volatility') else ['security_id']
                before = set(original.sort_values(sort).head(count).security_id)
                after = set(current.sort_values(sort).head(count).security_id)
                if before != after:
                    target_edits.append({'date': str(day), 'policy': policy, 'removed': sorted(before - after),
                                         'replacements': sorted(after - before)})
    # Approval to trade and daily quote quality remain the pinned S04 grounds.
    evidence = load_json(base.prior.exit_check.OUT)['sale_references']
    assert base.prior.exit_check.verified_exits(inputs, plan) == evidence
    references = {(date.fromisoformat(row['date']), base.prior.aph.SECURITY): row for row in evidence}
    for path, count in [(base.terms.early.TERMS, 5), (base.terms.TERMS, 9),
                        (base.terms.ALTRIA, 1), (base.terms.AGILENT, 1)]:
        assert base.terms.r3.apply_cash(inputs[1], path) == {'added': count}
    blocked = base.prior.with_liquidations(inputs[:2] + (edited,) + inputs[3:], references)
    affected = [row for row in reported['runs'] if any(
        edit['policy'] == row['policy'] and row['start'] <= edit['date'] <= row['last_completed_session']
        for edit in target_edits)]
    assert [(row['start'], row['policy']) for row in affected] == [('2015-12-31', 'equal_weight_20_low_volatility')]
    row, = affected
    current, _, fills, daily, sales = base.run(plan, blocked, references, row['start'], row['policy'],
                                               row['cost_bps'], plan['last_session'])
    assert all(key != 'CUSIP.585055106' for _, key, *_ in fills)
    solo, pair = (base.summary(daily, end) for end in
                  (daily[-1][0], min(daily[-1][0], date.fromisoformat(row['common_end']))))
    trace = OUT / 'identity_corrected_daily.csv'
    with trace.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['date', 'nav_usd', 'positions', 'pending_claims'])
        writer.writerows(daily)
    result = {'status': 'replayed_affected_case', 'target_edits': target_edits,
              'after_2016_12_30_target_edits': sum(edit['date'] >= '2016-12-30' for edit in target_edits),
              'baseline_case': row, 'corrected_case': {**current, 'solo': solo, 'paired': pair, 'aph_sales': sales},
              'inputs': [file_info(path) for path in (*QUARANTINES, frozen)], 'trace': file_info(trace),
              'code': [file_info(Path(__file__)), file_info(Path(base.__file__))], 'reserved_outcomes_read': False}
    save_json(OUT / 'identity_check.json', result)
    print(current['last_completed_session'], current['daily_marks'], current['unknown'])


if __name__ == '__main__':
    main()
