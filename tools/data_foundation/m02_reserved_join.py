"""Compare exact dated coverage of the 24-month CFO and valuation supplements."""

from argparse import ArgumentParser
from io import StringIO
from pathlib import Path

import pandas as pd

from tools.data_foundation import m02_admission as admission
from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.stage_close.s03 import file_info, load_json, save_json


OUT = admission.OUT / 'm02_reserved_joint_supplement'
ANCHORS = admission.OUT / 'm02_reserved_anchor_supplement' / 'valuation_candidates.parquet'
KEY = ['signal_date', 'security_id']


def run():
    _, rows, cfo_summary = cfo.run(cfo.SOURCES)
    accounts = pd.read_csv(StringIO(rows), usecols=[*KEY, 'status'], dtype=str).set_index(KEY, verify_integrity=True)
    anchor_columns = ['signal_nominal_and_window', 'potential_next_mark', 'conditional_path_without_flagged_events']
    marks = pd.read_parquet(ANCHORS, columns=[*KEY, *anchor_columns]).set_index(KEY, verify_integrity=True)
    assert accounts.index.difference(marks.index).empty and marks.index.difference(accounts.index).empty
    assert accounts.status.eq('observed_asof_in_saved_snapshot').sum() == cfo_summary['observed_cfo_rows']
    assert marks[anchor_columns].notna().all().all()
    assert (marks.conditional_path_without_flagged_events <= marks.potential_next_mark).all()
    assert (marks.potential_next_mark <= marks.signal_nominal_and_window).all()
    joint = marks.join(accounts, validate='one_to_one')
    joint['cfo_available_at_signal'] = joint.status.eq('observed_asof_in_saved_snapshot')
    for field in anchor_columns:
        joint[f'cfo_and_{field}'] = joint.cfo_available_at_signal & joint[field]
    joint['s02_keys'] = True
    monthly = joint.drop(columns='status').groupby(level='signal_date').sum()
    assert pd.to_datetime(monthly.index).to_period('M').equals(pd.period_range('2022-01', '2023-12', freq='M'))
    report = {
        'scope': 'Exact CUSIP and signal-date intersection. Diagnostic of potential valuation and feature coverage.',
        'months': len(monthly),
        'support': {key: admission.support(monthly[key]) for key in monthly},
        'strict_ledger_created': False,
        'presubmission_uses_no_fields_after_signal': True,
        'final_comparison_admission': 'not_admitted',
        'inputs': [file_info(path) for path in (ANCHORS, cfo.SOURCES, cfo.OUT / 'summary.json',
                   Path(cfo.__file__), admission.OUT / 'm02_admission.json')],
        'code': file_info(Path(__file__)),
    }
    return monthly.to_csv(lineterminator='\n'), report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    counts, report = run()
    csv, receipt = OUT / 'by_month.csv', OUT / 'summary.json'
    if args.check:
        assert csv.read_text() == counts
        assert load_json(receipt) == report
    else:
        OUT.mkdir(parents=True, exist_ok=True)
        csv.write_text(counts)
        save_json(receipt, report)
    print(report['support']['cfo_and_signal_nominal_and_window'])


if __name__ == '__main__':
    main()
