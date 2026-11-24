"""Replay both M03 dates after the issuer-confirmed Rollins cash dividend."""

from argparse import ArgumentParser
from datetime import date
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import fortive_vontier_replay as issuer
from tools.s09 import m03_wide_development as development
from tools.s09 import pvh_date_sensitivity as sources
from tools.stage_close.s03 import ROOT, file_info, load_json


EX = date(2020, 11, 9)
PAY = date(2020, 12, 10)
ARCHIVE = development.OUT / 'result.json.gz'
OUT = development.OUT / 'rollins.json.gz'


def overlay(apply):
    def corrected(*args, **kwargs):
        tape, evidence = apply(*args, **kwargs)
        key = issuer.ROL
        marks, events, signals, clocks, releases, tape_quotes, halts, trades, universe, files = tape
        quarantine = pd.read_csv(sources.QUARANTINE, dtype=str)
        row, = quarantine.loc[quarantine.provider_symbol.eq('ROL') & quarantine.ex_date.eq(str(EX))].itertuples()
        assert row.reason == 'duplicate_ex_date_requires_manual_resolution'
        assert row.digrin_pay_dates == row.dividendhistory_pay_dates == str(PAY)
        witnesses = [file_info(ROOT / row.digrin_source_file), file_info(ROOT / row.dividendhistory_source_file)]
        assert [receipt['sha256'] for receipt in witnesses] == [row.digrin_sha256, row.dividendhistory_sha256]
        published = load_json(issuer.RESULT)
        assert issuer.ROL_NOTICE in published['supplemental_events']['confirmed_cash_sources']
        assert (EX, key) not in trades
        assert marks.at[(pd.Timestamp(EX), key), development.gate.replay.joint.MARK] > 0
        old = events[EX][key]
        assert old.cash_failure and not old.basis_failure and old.split_ratio == 1
        assert not old.cash_usd and pd.isna(old.payable_on)
        cash = old._replace(cash_failure=False, cash_usd=.21, payable_on=pd.Timestamp(PAY),
                            event_status='rol_confirmed_regular_and_special_cash',
                            event_evidence=issuer.ROL_NOTICE)
        new_events = {**events, EX: {**events[EX], key: cash}}
        evidence = {**evidence, 'rollins_november': {
            'key': key, 'ex_date': str(EX), 'record_date': '2020-11-10', 'payable': str(PAY),
            'regular_usd_per_pre_split_share': '0.08', 'special_usd_per_pre_split_share': '0.13',
            'cash_usd_per_pre_split_share': '0.21', 'issuer': issuer.ROL_NOTICE,
            'inputs': [file_info(issuer.RESULT), file_info(sources.QUARANTINE), *witnesses],
        }}
        return (marks, new_events, signals, clocks, releases, tape_quotes, halts, trades, universe, files), evidence
    return corrected


def check_prefix(prior, result):
    cutoff = str(EX)
    for label, old in prior['pvh_cases'].items():
        new = result['pvh_cases'][label]
        assert new['common_marks'] >= old['common_marks']
        for method, before in old['methods'].items():
            after = new['methods'][method]
            for field in ('orders_common', 'fills_common', 'daily_common'):
                field_date = (lambda row: row['date']) if field == 'daily_common' else (lambda row: row[0])
                assert [row for row in before[field] if field_date(row) < cutoff] == [
                    row for row in after[field] if field_date(row) < cutoff]
    return True


def run():
    prior = json.loads(gzip.decompress(ARCHIVE.read_bytes()))
    with patch.object(development.actions, 'apply', overlay(development.actions.apply)):
        result = development.run()
    # JSON round trip aligns prior tuples, arrays and serialized numeric records.
    result = json.loads(json.dumps(result, allow_nan=False))
    result['rollins_prefix_unchanged'] = check_prefix(prior, result)
    result['rollins_trial_inputs'] = [file_info(ARCHIVE), file_info(Path(__file__))]
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(run(), indent=2, allow_nan=False, ensure_ascii=False) + '\n'
    if args.check:
        assert gzip.decompress(OUT.read_bytes()) == result.encode()
    else:
        OUT.write_bytes(gzip.compress(result.encode(), mtime=0))


if __name__ == '__main__':
    main()
