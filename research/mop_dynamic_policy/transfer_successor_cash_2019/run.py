"""Verify five dated cash entitlements in an explicit canonical event copy."""

import argparse
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.mop_dynamic_policy.transfer_data_repairs_2019 import run as repairs
from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from research.mop_dynamic_policy.transfer_successor_2019 import run as successors
from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA = '11be04f41bf7523c13053374ae65ec8bf15f330560315ed4fe4466f14d09d4f3'
TERMS_SHA = 'abb7e47838594d01acc0c040fe0b48f79edaeb863e162ceb489d25f1ae8b52e6'
D = Decimal


class ExistingSuccessorEvent(ValueError):
    pass


def remap_session(events, old_id, new_id, url):
    if new_id in events:
        raise ExistingSuccessorEvent(new_id)
    canonical = events.copy()
    original = canonical.pop(old_id)
    canonical[new_id] = original._replace(security_id=new_id, event_evidence=url,
                                         cash_source_grade='issuer_confirmed_amount_record_pay')
    return canonical


def payment_witness(ex, pay, prev, session, old_id, new_id, ticker, rate):
    ledger = engine.ledger
    setup = {'cash': 1000, 'as_of': ledger.Moment(prev, ledger.Phase.CLOSE),
             'data_mode': ledger.DataMode.SYNTHETIC}
    book = ledger.Ledger([ledger.Instrument(new_id, ticker)], positions={new_id: 100}, **setup)
    payments, shares, claims = {}, {new_id: D(100)}, {}
    stopped = engine.post_events(book, ex, session, payments, shares, claims)
    amount = rate * 100
    if (stopped or len(book.state.receivables) != 1 or {value.amount for value in book.state.receivables.values()}
            != {amount} or shares != {new_id: D(100)} or book.state.cash != 1000):
        raise ValueError(f'{ex}/{new_id}: неверное начисление')
    claim, = payments
    if payments[claim] != pay or claims != {claim: amount}:
        raise ValueError(f'{ex}/{new_id}: сумма или дата выплаты расходятся')
    proof = book.journal[0].evidence
    book.apply(ledger.PayClaim(event_id=f'{claim}:pay', when=ledger.Moment(pay, ledger.Phase.PAYMENT),
                              evidence=proof, claim_id=claim))
    actions = [entry.action for entry in book.journal]
    if (len(actions) != 2 or not isinstance(actions[0], ledger.DividendEntitlement)
            or not isinstance(actions[1], ledger.PayClaim) or book.state.receivables
            or book.state.cash != 1000 + amount or book.state.positions != {new_id: D(100)}):
        raise ValueError(f'{ex}/{new_id}: неверная выплата или двойное начисление')
    old_book = ledger.Ledger([ledger.Instrument(old_id, ticker)], positions={old_id: 100}, **setup)
    if engine.post_events(old_book, ex, session, {}, {old_id: D(100)}, {}) or old_book.journal:
        raise ValueError(f'{ex}/{old_id}: прежний ключ создает право в канонической копии')
    return {'shares': 100, 'claim_usd': amount, 'posted_entitlements': 1, 'posted_payments': 1,
            'cash_on_ex_usd': 1000, 'cash_after_pay_usd': book.state.cash,
            'old_key_claims': 0, 'outstanding_claims': len(book.state.receivables)}


def calculate():
    protocol = repairs.lock(HERE / 'PROTOCOL.md', PROTOCOL_SHA)
    terms_input = repairs.lock(HERE / 'terms.csv', TERMS_SHA)
    audit = repairs.lock(successors.REPAIRED, successors.REPAIRED_SHA)
    successor_file = successors.HERE / 'result.json'
    successor_info = repairs.lock(successor_file, 'f78c7e52035f668562d5414e0d00fef6df23b94244d27c07b8fffc40009a4ab0')
    carried = load_json(successor_file)['legacy_events_inventory_no_new_postings']
    identity = load_json(successors.IDENTITY)
    moves_path = successors.identity_receipt.MOVES
    moves = repairs.lock(moves_path, identity['source_sha256'][moves_path.name])
    bridge = successors.IdentityBridge.read(moves_path)
    with (HERE / 'terms.csv').open(encoding='utf-8', newline='') as stream:
        terms = list(csv.DictReader(stream))
    raw, _ = readiness.source_tape(readiness.FIRST, readiness.LAST, load_json(readiness.checks.RULE))
    _, events, signals, clocks, _, _, _, _, instruments, _ = raw
    ids = {item.instrument_id for item in instruments}
    days = sorted(clocks)
    with engine.RELEASES.open(newline='', encoding='utf-8') as stream:
        calendar = {date.fromisoformat(row['trade_date']): row for row in csv.DictReader(stream)}
    amendment, witnesses = events.copy(), []
    old_keys, new_keys = set(), set()
    for term in terms:
        ex, record, pay = (date.fromisoformat(term[field]) for field in ('ex_date', 'record_date', 'pay_date'))
        old, new, ticker = (term[field] for field in ('old_id', 'new_id', 'ticker'))
        rate = D(term['usd_per_share'])
        prev = days[days.index(ex) - 1]
        action = events[ex][old]
        stored, = [row for row in carried if row['date'] == str(ex) and row['old_id'] == old]
        if (bridge.issue(ex, old) != new or ticker != bridge.by_old[old].ticker or new not in ids
                or not ex < record < pay or pay not in clocks or calendar[ex]['standard_lag'] != '2'
                or calendar[prev]['candidate_settlement_date'] != str(record)
                or date.fromisoformat(calendar[ex]['candidate_settlement_date']) <= record
                or action.security_id != old or action.source_symbol != ticker or action.event_type != 'dividends'
                or action.basis_failure or action.cash_failure or action.split_ratio != 1
                or D(str(action.cash_usd)) != rate or pd.Timestamp(action.payable_on).date() != pay
                or stored['new_id'] != new or D(str(stored['cash_usd'])) != rate or stored['payable_on'] != str(pay)
                or stored['corresponding_successor_event'] or not term['source_url'].startswith('https://')):
            raise ValueError(f'{ex}/{old}: первичная выплата, переход или календарь не совпали')
        amendment[ex] = remap_session(events[ex], old, new, term['source_url'])
        try:
            remap_session(events[ex] | {new: amendment[ex][new]}, old, new, term['source_url'])
        except ExistingSuccessorEvent:
            pass
        else:
            raise ValueError(f'{ex}/{new}: дубликат должен блокировать перенос')
        witnesses.append(term | {'microledger': payment_witness(ex, pay, prev, amendment[ex], old, new, ticker, rate)})
        old_keys.add((ex, old))
        new_keys.add((ex, new))
    before = {(day, key): event for day, rows in events.items() for key, event in rows.items()}
    after = {(day, key): event for day, rows in amendment.items() for key, event in rows.items()}
    if (len(old_keys) != 5 or len(new_keys) != 5 or len(carried) != 5 or before.keys() - after.keys() != old_keys
            or after.keys() - before.keys() != new_keys or len(days) != 253 or len(signals) != 12
            or any(after[key] is not before[key] for key in before.keys() & after.keys())):
        raise ValueError('Сменились стороны переноса или незатронутые корпоративные события')
    return {'inputs': [protocol, terms_input, audit, successor_info, moves, file_info(engine.RELEASES),
                       file_info(Path(__file__))], 'calendar_marks': len(days), 'signals': len(signals),
            'original_market_and_signal_tape_preserved': True, 'events_moved_in_explicit_copy': len(witnesses),
            'duplicate_successor_rejections_confirmed': len(witnesses), 'witnesses': witnesses}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Дивиденды преемников 2019 разошлись с квитанцией\n')
    else:
        print('Дивиденды преемников 2019 совпали')


if __name__ == '__main__':
    main()
