"""Исключить отмененную запись AON, сохранив действительное денежное право."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage.cash_effect import LAYER, RIGHTS, compare
from research.algorithm_growth.round6.hca_dividend_reconciliation.run import DocumentText, FLAGS as HCA_FLAGS
from research.algorithm_growth.round6.hsic_forward_split import run as hsic
from tools.data_foundation import s04_close_replay as native


HERE = Path(__file__).resolve().parent
ISSUE = 'CUSIP.G0408V102'
OLD, NEW = '2018-07-31', '2018-08-09'
PAY = '2018-08-15'
AMOUNT = Decimal('0.40')
FLAGS = HERE / 'rejected_cash_flags.csv'
REVISED = 'https://aon.mediaroom.com/2018-07-31-Aon-Revises-Quarterly-Dividend'
EVIDENCE = {
    'aon_initial.html': (
        'https://aon.mediaroom.com/2018-07-30-Aon-Declares-Quarterly-Dividend',
        ('$0.40 per share', 'payable August 15, 2018 to shareholders of record on August 1, 2018')),
    'aon_revises.html': (
        REVISED, ('$0.40 per share', 'record on August 10, 2018 , not shareholders of record on August 1, 2018',
                  'The dividend is payable August 15, 2018')),
    'aon_ir_history.html': (
        'https://ir.aon.com/dividends?o=0',
        ('FY2018 Declared Record Payable Amount Type 10/9/18 11/1/18 11/15/18 $0.40 Cash, quarterly '
         '7/31/18 8/10/18 8/15/18 $0.40 Cash, quarterly 4/13/18 5/1/18 5/15/18 $0.40 Cash, quarterly '
         '1/15/18 2/1/18 2/15/18 $0.36 Cash, quarterly',)),
}


def verify_sources(raw):
    receipts = json.loads((HERE / 'sources.json').read_bytes())
    if receipts.keys() != EVIDENCE.keys():
        raise ValueError('Нужны исходное объявление, исправление и поздняя история')
    for name, (url, snippets) in EVIDENCE.items():
        payload = (raw / name).read_bytes()
        if receipts[name] != {'url': url, 'bytes': len(payload), 'sha256': sha256(payload).hexdigest()}:
            raise ValueError(f'Изменился исходник {name}')
        document = DocumentText()
        document.feed(payload.decode('utf-8'))
        text = ' '.join(' '.join(document.chunks).split())
        if any(snippet not in text for snippet in snippets):
            raise ValueError(f'В источнике изменились условия {name}')


def verify_positive_event():
    _, actions, *_ = native.load_inputs(False)
    event = actions.get(date.fromisoformat(NEW), {}).get(ISSUE)
    if (event is None or event.source_symbol != 'AON' or event.event_type != 'dividends' or
            event.cash_failure or event.basis_failure or event.split_ratio != 1 or
            Decimal(str(event.cash_usd)) != AMOUNT or event.payable_on != pd.Timestamp(PAY)):
        raise ValueError('Требуется сохраненное положительное право AON на исправленной дате')


def coverage():
    with FLAGS.open(newline='') as stream:
        if list(csv.DictReader(stream)) != [{'date': OLD, 'security_id': ISSUE, 'symbol': 'AON', 'source_url': REVISED}]:
            raise ValueError('Разрешена одна исправленная запись AON')
    verify_positive_event()
    protocol, settings = hsic.coverage_inputs()
    settings['split_terms'] += (hsic.TERMS,)
    baseline = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings, rejected_cash_flags=(HCA_FLAGS,))
    corrected = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings, rejected_cash_flags=(HCA_FLAGS, FLAGS))
    result = compare(baseline, corrected, (FLAGS.relative_to(hsic.ROOT).as_posix(),), 0)
    before, after = (sample['all_gap_keys'][LAYER] for sample in (baseline, corrected))
    keys = ('new_roster_unresolved_daily_right', 'possible_hold_unresolved_right')
    rights_union = []
    for label, sample in (('before', before), ('after', after)):
        union = {tuple(key) for kind in (*RIGHTS, 'new_roster_unresolved_execution_right')
                 for key in sample.get(kind, [])}
        rights_union.append((label, len(union)))
    for kind in before.keys() | after.keys():
        old, new = (set(map(tuple, sample.get(kind, []))) for sample in (before, after))
        expected = {(OLD, ISSUE)} if kind in keys else set()
        if new - old or old - new != expected:
            raise ValueError(f'Неожиданное изменение покрытия {kind}')
    if baseline['missing_off_roster_trade_states'] != corrected['missing_off_roster_trade_states']:
        raise ValueError('Сверка дивидендов изменила торговые статусы')
    return {**result, 'removed_gap_dated_issue': [OLD, ISSUE], 'remaining_unique_rights': dict(rights_union),
            'missing_exit_trade_statuses': len(corrected['missing_off_roster_trade_states'])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    verify_sources(args.raw)
    output = {
        'security_id': ISSUE, 'source_flag': OLD, 'original_record_date': '2018-08-01',
        'corrected_record_date': '2018-08-10', 'retained_ex_date': NEW, 'retained_payment_date': PAY,
        'nominal_dividend_usd_per_share': str(AMOUNT), 'model_postings_added': 0, 'coverage': coverage(),
    }
    result = HERE / 'result.json'
    data = json.dumps(output, ensure_ascii=False, indent=2).encode() + b'\n'
    if args.check:
        if result.read_bytes() != data:
            raise ValueError('Изменился итог аудита')
    else:
        result.write_bytes(data)
    print(json.dumps({key: output['coverage'][key] for key in
                      ('remaining_unique_rights', 'window_gates', 'missing_exit_trade_statuses')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
