"""Повтор арифметики дробных прав по первичным документам OCC и SEC."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
RIGHTS = HERE.parent / 'remaining_rights/remaining_rights.csv'
BASE = HERE.parent / 'hca_dividend_reconciliation/result.json'
OCC = 'https://infomemo.theocc.com/infomemos?number='
MEMOS = (
    ('PFE', '717081103', 'VTRS', '92556V106', '2020-11-17', '2020-12-01',
     47935, 12, '0.40788849', '15.86294', '6.47'),
    ('IP', '460146103', 'SLVM', '871332102', '2021-10-01', '2021-11-09',
     49561, 9, '0.09090909', '27.84314', '2.53'),
)
CVET = {'parent': 'HSIC', 'parent_cusip': '806407102', 'child': 'CVET', 'child_cusip': '22304C100',
        'ex_date': '2019-02-08', 'record_date': '2019-01-17', 'distribution_date': '2019-02-07',
        'source': 'https://www.sec.gov/Archives/edgar/data/1752836/000119312519030715/d690304d424b3.htm',
        'date_source': 'https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2019-7',
        'identity_source': 'https://www.miaxglobal.com/sites/default/files/alert-files/HSIC_Distribution_44532.pdf'}


def audit():
    with RIGHTS.open(newline='') as stream:
        open_rights = {(r['date'], r['security_id']): r for r in csv.DictReader(stream)
                       if r['possible_hold_unresolved_right'] == 'true'}
    cases = []
    for parent, issue, child, child_issue, ex, announced, memo, whole, fraction, rate, due in MEMOS:
        cash = (Decimal(fraction) * Decimal(rate)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if cash != Decimal(due):
            raise ValueError(f'Сумма не совпадает с мемо OCC {memo}')
        if parent == 'IP':
            terms_child_shares = Decimal(100) / 11
            if (terms_child_shares.quantize(Decimal('0.00000001')) != whole + Decimal(fraction)
                    or ((terms_child_shares - whole) * Decimal(rate)).quantize(
                        Decimal('0.01'), rounding=ROUND_HALF_UP) != cash):
                raise ValueError('Выплата OCC должна согласоваться с распределением IP 1:11')
        cases.append({'parent': parent, 'parent_cusip': issue, 'child': child, 'child_cusip': child_issue,
                      'ex_date': ex, 'occ_memo_date': announced, 'source': OCC + str(memo),
                      'calendar_days_from_ex_to_memo': (date.fromisoformat(announced) - date.fromisoformat(ex)).days,
                      'parent_shares_per_option_deliverable': 100,
                      'whole_child_shares': whole, 'child_fraction': fraction,
                      'usd_per_child_share': rate, 'occ_cash_per_contract_usd': str(cash)})

    keyset = [(row['ex_date'], 'CUSIP.' + row['parent_cusip']) for row in (*cases, CVET)]
    if any(open_rights[key]['native_event_status'] != 'unresolved_basis_distribution_or_multiple_actions'
           for key in keyset):
        raise ValueError('Исходный тип открытого права отличается')
    shares_per_parent = Fraction(2, 5)
    rounding = []
    for parent_shares in range(1, 6):
        child = parent_shares * shares_per_parent
        whole = round(child)
        rounding.append({'parent_shares': parent_shares, 'unrounded_child_shares': str(child),
                         'whole_child_shares_for_one_registered_holder': whole,
                         'difference_shares': str(whole - child)})
    if [r['whole_child_shares_for_one_registered_holder'] for r in rounding] != [0, 1, 1, 2, 2]:
        raise ValueError('Не совпало округление целых прав CVET')

    coverage = json.loads(BASE.read_text())['coverage']
    return {'occ_option_deliverables': cases,
            'cvet_registered_holder_distribution': {**CVET, 'child_shares_per_parent': str(shares_per_parent),
                                                     'rounding_for_first_five_lots': rounding},
            'account_postings_proven_by_this_audit': 0,
            'existing_coverage': {
                'sha256': sha256(BASE.read_bytes()).hexdigest(),
                'open_possible_hold_rights': coverage['unique_unresolved_rights']['possible_hold_unresolved_right']['after'],
                'open_unique_rights': coverage['unique_remaining_rights']['after'],
                'missing_exit_states': coverage['missing_exit_states'],
                'fully_admitted_windows': coverage['window_gates']['conservative_inventory_support_complete']['after'],
                'total_windows': coverage['windows'],
            }}


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    checked = audit()
    if args.check:
        if checked != json.loads(path.read_text()):
            raise SystemExit('Повтор условий дробных прав отличается')
    else:
        path.write_text(json.dumps(checked, indent=2) + '\n')
    print(json.dumps(checked['existing_coverage']))


if __name__ == '__main__':
    main()
