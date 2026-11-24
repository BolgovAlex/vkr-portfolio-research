"""Apply stored dividend evidence to a wide S04 cash ledger."""

from argparse import ArgumentParser
from datetime import date
from pathlib import Path
import json

import pandas as pd

from tools.s09 import conditional_path_2020 as replay
from tools.s09 import pvh_date_sensitivity as pvh
from tools.stage_close.s03 import ROOT, file_info, load_json


PVH_EX_DATES = (pvh.RULE_DATE, pvh.VENDOR_DATE)
SOURCE_CODE = Path(pvh.__file__)
SOURCE_REPORT = pvh.OUT


def pvh_terms(ex_date, report):
    quarantine = pd.read_csv(pvh.QUARANTINE, dtype=str)
    row, = quarantine.loc[
        quarantine.provider_symbol.eq('PVH') & quarantine.ex_date.eq(str(pvh.VENDOR_DATE))
    ].to_dict('records')
    capture = pvh.VENDOR_CAPTURE.read_text(encoding='utf-8')
    reference = report['reference']
    assert all(token in capture for token in ('2020-03-19', '2020-03-31', '0.0375 USD'))
    assert row['reason'] == 'only_one_vendor_has_event'
    assert row['digrin_pay_dates'] == str(pvh.PAYABLE) == reference['payable']
    assert file_info(pvh.VENDOR_CAPTURE)['sha256'] == row['digrin_sha256']
    assert (reference['security_id'], reference['amount_usd'], reference['issuer_record_date']) == (
        pvh.PVH, 0.0375, '2020-03-04',
    )
    assert reference['issuer'] == pvh.ISSUER and reference['nyse_rule'] == pvh.NYSE
    basis = pvh.NYSE if ex_date == pvh.RULE_DATE else pvh.VENDOR_CAPTURE.relative_to(ROOT).as_posix()
    return {
        'ticker': 'PVH', 'security_id': pvh.PVH, 'archive_ex_date': str(pvh.VENDOR_DATE),
        'ex_date': str(ex_date), 'amount_usd': reference['amount_usd'], 'payable': str(pvh.PAYABLE),
        'record_date': reference['issuer_record_date'], 'issuer': pvh.ISSUER,
        'date_basis': basis, 'status': 'pvh_ex_date_sensitivity',
    }


def confirmed_terms(report, count):
    consensus = pd.read_csv(pvh.CONSENSUS, dtype=str)
    terms, paths = [], []
    for ticker, key, ex_date, payable, amount, record, issuer in pvh.OVERLAYS[:count]:
        raw = {'ticker': ticker, 'security_id': key, 'ex_date': str(ex_date), 'amount_usd': amount,
               'record_date': str(record), 'payable': str(payable), 'issuer': issuer}
        assert raw in report['overlays']
        row, = consensus.loc[
            consensus.provider_symbol.eq(ticker) & consensus.ex_date.eq(str(ex_date))
        ].to_dict('records')
        assert row['digrin_pay_dates'] == row['dividendhistory_pay_dates'] == str(payable)
        for provider in ('digrin', 'dividendhistory'):
            path = ROOT / row[f'{provider}_source_file']
            assert file_info(path)['sha256'] == row[f'{provider}_sha256']
            paths.append(path)
        terms.append({**raw, 'archive_ex_date': str(ex_date), 'status': f'{ticker.lower()}_confirmed_issuer_dividend'})
    return terms, paths


def apply(inputs, pvh_ex_date, *, include_may_fortive=False, through_september=False):
    """Return copied S04 inputs and receipts for one explicit PVH ex-date interpretation."""
    if pvh_ex_date not in PVH_EX_DATES:
        raise ValueError(f'PVH ex-date must be one of {PVH_EX_DATES}')
    marks, events, signals, clocks, releases, tape, halts, trade_keys, universe, files = inputs
    assert trade_keys is not None
    report = load_json(SOURCE_REPORT)
    count = len(pvh.OVERLAYS) if through_september else 3 if include_may_fortive else 2
    confirmed, witnesses = confirmed_terms(report, count)
    original_receipts = {row['path']: row for row in [*report['inputs'], *report['code']]}
    archive_paths = (SOURCE_CODE, pvh.QUARANTINE, pvh.VENDOR_CAPTURE, pvh.CONSENSUS, *witnesses)
    archive_receipts = [file_info(path) for path in dict.fromkeys(archive_paths)]
    assert all(original_receipts[row['path']] == row for row in archive_receipts)
    terms = [pvh_terms(pvh_ex_date, report), *confirmed]
    corrected = dict(events)
    for row in terms:
        old_day, ex_day, payable = (date.fromisoformat(row[field]) for field in ('archive_ex_date', 'ex_date', 'payable'))
        if old_day not in clocks or ex_day not in clocks:
            raise ValueError(f'S04 calendar does not include both dates for {row["ticker"]}')
        key = row['security_id']
        assert (old_day, key) not in trade_keys and (ex_day, key) not in trade_keys
        unresolved = corrected[old_day][key]
        assert unresolved.cash_failure and not unresolved.basis_failure and unresolved.split_ratio == 1
        assert not unresolved.cash_usd and pd.isna(unresolved.payable_on)
        assert old_day == ex_day or key not in corrected.get(ex_day, {})
        assert marks.at[(pd.Timestamp(ex_day), key), replay.joint.MARK] > 0
        known = unresolved._replace(
            date=pd.Timestamp(ex_day), cash_failure=False, cash_usd=row['amount_usd'],
            payable_on=pd.Timestamp(payable), event_evidence=row['issuer'], event_status=row['status'],
        )
        corrected[old_day] = {name: action for name, action in corrected[old_day].items() if name != key}
        corrected[ex_day] = {**corrected.get(ex_day, {}), key: known}
    result = (marks, corrected, signals, clocks, releases, tape, halts, trade_keys, universe, files)
    evidence = {
        'pvh_ex_date': str(pvh_ex_date), 'include_may_fortive': count >= 3, 'actions': terms,
        'cash_timing': 'The S04 engine posts on the payable session after orders. Spendable cash is available for the next session.',
        'inputs': [file_info(SOURCE_REPORT), *archive_receipts],
        'code': file_info(Path(__file__)),
    }
    return result, evidence


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--include-may-fortive', action='store_true')
    args = parser.parse_args()
    settings = load_json(replay.joint.PROTOCOL)
    inputs, _, _ = replay.joint.study_inputs(settings)
    branches = []
    for ex_date in PVH_EX_DATES:
        corrected, evidence = apply(inputs, ex_date, include_may_fortive=args.include_may_fortive)
        assert all(left is right for i, (left, right) in enumerate(zip(inputs, corrected, strict=True)) if i != 1)
        branches.append(evidence)
    print(json.dumps(branches, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
