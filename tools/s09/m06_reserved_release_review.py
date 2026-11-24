"""Consolidate 48 reserved-period evidence rows without reading strategy outcomes."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import io
from pathlib import Path

import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


COMPLETION = ROOT / 'research/completion'
OUT = COMPLETION / 'm06_reserved_release_review'
PRIOR = COMPLETION / 'm06_admission/by_month.csv'
EARLY = COMPLETION / 'm02_reserved_joint_supplement/by_month.csv'
LATE = COMPLETION / 'm02_reserved_late_supplement/by_month.csv'
CALENDAR = COMPLETION / 'm06_settlement_extension/scheduled_months.csv'
FREEZE = COMPLETION / 'm06_freeze/protocol.json'


def read(path):
    frame = pd.read_csv(path, dtype={'signal_date': str}).set_index('signal_date', verify_integrity=True)
    assert frame.index.is_monotonic_increasing
    return frame


def record_day(signal, raw, nominal, settlement, *, late):
    if late:
        width, cfo, next_width, strict = (
            nominal[key] for key in ('nominal_and_253_closes', 'joint_cfo_and_nominal_253',
                                     'joint_cfo_and_next_mark', 'strict_ledger_available')
        )
        candidate_next = nominal.next_mark_candidates
    else:
        width, cfo, next_width = (
            nominal[key] for key in ('signal_nominal_and_window', 'cfo_and_signal_nominal_and_window',
                                     'cfo_and_potential_next_mark')
        )
        candidate_next = nominal.potential_next_mark
        strict = raw.strict_executable_cash_path
    assert 0 <= next_width <= cfo <= width <= raw.s02_keys == nominal.s02_keys
    assert 0 <= next_width <= candidate_next <= width and strict == 0
    assert signal < settlement.trade_date <= settlement.candidate_settlement_date
    assert settlement.candidate_settlement_date < settlement.candidate_first_open_with_proceeds
    recorded = raw.next_scheduled_session
    if pd.notna(recorded):
        assert recorded == settlement.trade_date
    else:
        assert signal == '2025-12-31' and candidate_next == 0
    return {
        'signal_date': signal, 'dated_s02_issues': int(raw.s02_keys),
        'conditional_nominal_signal_and_253_closes': int(width), 'conditional_cfo_and_nominal_signal': int(cfo),
        'conditional_next_mark': int(candidate_next), 'conditional_cfo_and_next_mark': int(next_width),
        'scheduled_trade_date': settlement.trade_date, 'standard_lag': int(settlement.standard_lag),
        'settlement_date': settlement.candidate_settlement_date,
        'first_open_with_sale_proceeds': settlement.candidate_first_open_with_proceeds,
        'strict_execution_cash_paths': int(strict),
    }


def run():
    prior, early, late, calendar = map(read, (PRIOR, EARLY, LATE, CALENDAR))
    assert list(prior.index) == [*early.index, *late.index] == list(calendar.index)
    assert len(early) == len(late) == 24 and len(calendar) == 48
    rows = [record_day(day, row, (early if day in early.index else late).loc[day], calendar.loc[day],
                       late=day in late.index)
            for day, row in prior.iterrows()]
    field_names = list(rows[0])
    buffer = io.StringIO(newline='')
    writer = csv.DictWriter(buffer, fieldnames=field_names, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    payload = buffer.getvalue().encode()

    def coverage(first, final):
        subset = rows[first:final]
        count_fields = field_names[1:6] + ['strict_execution_cash_paths']
        return {'signals': len(subset), **{
            column: sum(row[column] for row in subset) for column in count_fields},
            'signal_nominal_width_range': [
                min(row['conditional_nominal_signal_and_253_closes'] for row in subset),
                max(row['conditional_nominal_signal_and_253_closes'] for row in subset),
            ]}

    reserved = load_json(FREEZE)['reserved']
    assert reserved['admission'] is False and reserved['hypothesis_status'] == 'not_evaluated'
    return {
        'scope': 'Dated source, value, accounting calendar and execution-admission metadata.',
        'portfolio_or_forecast_outcomes_read': False, 'signals': len(rows),
        'coverage': {'2022–2023': coverage(0, 24), '2024–2025': coverage(24, 48), 'all': coverage(0, 48)},
        'late_calendar_boundary': rows[-1], 'strict_months_admitted': 0,
        'frozen_minimum_common_completed_months': reserved['minimum_common_completed_months'],
        'status': 'not_admitted', 'main_hypothesis': 'not_evaluated',
        'remaining_evidence': ['independent executable regular close and trading status',
                               'continuous supported held marks and rights across the shared window',
                               'verified cash and stock corporate action handling'],
        'by_month_sha256': sha256(payload).hexdigest(),
        'inputs': list(map(file_info, (PRIOR, EARLY, LATE, CALENDAR, FREEZE))),
        'code': file_info(Path(__file__)),
    }, payload


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, csv_bytes = run()
    verification, rows = OUT / 'verification.json', OUT / 'by_month.csv'
    if args.check:
        assert load_json(verification) == result
        assert rows.read_bytes() == csv_bytes
    else:
        save_json(verification, result)
        rows.write_bytes(csv_bytes)
    print(result['status'], result['strict_months_admitted'], result['signals'])


if __name__ == '__main__':
    main()
