"""Audit canonical price support and a single split on the combined 2019 input tape."""

import argparse
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd

from research.mop_dynamic_policy.transfer_data_repairs_2019 import run as repairs
from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from research.mop_dynamic_policy.transfer_successor_2019 import run as successors
from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
CNC_DIR = readiness.ROUND6 / 'cnc_frt_terms'
PROTOCOL_SHA = '2f573c73aebf737f99f7c4dbdc1d53e65b68e7c4db9c2b340445ad994107f1f5'
RESIDUAL_SHA = '141e44b50bff3ebdcb399ac4c325f8b0c4982550b27fdf3503c8bdbb9b8c71ee'
SUCCESSOR_SHA = 'f78c7e52035f668562d5414e0d00fef6df23b94244d27c07b8fffc40009a4ab0'
SPLIT = CNC_DIR / 'split_terms.csv'
MARK = readiness.checks.MARK
D = Decimal


def normalized(value):
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def verify_dependencies(receipt):
    for row in receipt['inputs']:
        repairs.lock(repairs.ROOT / row['path'], row['sha256'])


def keys(rows):
    return {(str(row[0]), row[1]) for row in rows}


def check_cnc(marks, events, days, witness):
    with SPLIT.open(encoding='utf-8', newline='') as stream:
        term, = list(csv.DictReader(stream))
    day, record, distribution = (date.fromisoformat(term[field]) for field in ('date', 'record_date', 'distribution_date'))
    key, ratio = term['security_id'], D(term['ratio'])
    prior = days[days.index(day) - 1]
    old = events[day][key]
    if (ratio != 2 or not record < distribution < day or term['symbol'] != 'CNC'
            or not old.basis_failure or old.cash_failure or old.split_ratio != 1 or old.cash_usd != 0
            or old.source_symbol != term['symbol'] or old.event_type != 'splits'):
        raise ValueError('Событие CNC или условия сплита расходятся')
    prices = {date_: D(str(marks.at[(pd.Timestamp(date_), key), MARK])) for date_ in (prior, day)}
    if prices != {prior: D(witness['prior_close_per_share_usd']), day: D(witness['close_per_share_usd'])}:
        raise ValueError('Цены контрольного остатка CNC расходятся')
    new = old._replace(split_ratio=float(ratio), basis_failure=False, event_evidence=term['source_url'],
                       event_status='confirmed_cnc_two_for_one_split')
    amended = events | {day: events[day] | {key: new}}
    ledger = engine.ledger
    prior_mark = engine.quote(prices[prior], prior, ledger.Phase.CLOSE, 'conditional published close')
    setup = {'cash': 1000, 'positions': {key: 1}, 'marks': {key: prior_mark},
             'as_of': ledger.Moment(prior, ledger.Phase.CLOSE), 'data_mode': ledger.DataMode.SYNTHETIC}
    untreated = ledger.Ledger([ledger.Instrument(key, 'CNC')], **setup)
    treated = ledger.Ledger([ledger.Instrument(key, 'CNC')], **setup)
    before = treated.valuation().total
    blocked_audit = {key: D(1)}
    stops = engine.post_events(untreated, day, events[day], {}, blocked_audit, {})
    share_audit, payments, claims = {key: D(1)}, {}, {}
    passed = engine.post_events(treated, day, amended[day], payments, share_audit, claims)
    close = engine.quote(prices[day], day, ledger.Phase.CLOSE, 'conditional published close')
    treated.apply(ledger.SetMark(event_id='cnc-feb-07-close', when=close.observed_at,
                                 evidence=close.evidence, instrument_id=key, price=close))
    shares = treated.state.positions[key]
    after = treated.valuation().total
    history = [entry for entry in treated.journal if isinstance(entry.action, ledger.Split)]
    if (not stops or stops['reason'] != old.event_status or untreated.journal or blocked_audit != {key: D(1)}
            or passed is not None or shares != D(witness['shares_after']) or share_audit[key] != shares
            or len(history) != 1 or history[0].action.ratio != 2
            or treated.state.cash != 1000 or treated.state.receivables or payments or claims
            or before != 1000 + prices[prior] or after != 1000 + prices[day] * shares
            or after - 1000 != D(witness['position_close_usd'])):
        raise ValueError('Независимый контроль количества, цены или платежей CNC разошелся')
    return amended, {'date': day, 'security_id': key, 'source_url': term['source_url'],
                     'shares_before': 1, 'shares_after': shares, 'split_postings': len(history),
                     'price_before_usd': prices[prior], 'price_after_usd': prices[day],
                     'nav_before_usd': before, 'nav_after_usd': after, 'cash_usd': treated.state.cash,
                     'receivables': len(treated.state.receivables), 'source_control_stop': stops}


def compare_entry(before, after, scope_before, scope_after, published):
    if scope_after != scope_before:
        raise ValueError('Изменились составы или календарь исполнения')
    for signal, original in before.items():
        current = after[signal]
        if current['basket']['ids'] != tuple(published['signals'][signal]['basket']['ids']):
            raise ValueError(f'{signal}: изменилась выбранная корзина')
        for label in readiness.SUPPORTS:
            old, new = original[label], current[label]
            if (old['keys'] != new['keys'] or old['all_conditions'] != new['all_conditions']
                    or old['potential_off_roster_sales']['all_conditions'] !=
                    new['potential_off_roster_sales']['all_conditions']):
                raise ValueError(f'{signal}/{label}: изменился модельный вход или выход')


def apply_conditional(prices, trading, fallback):
    candidates = []
    source, proof = 'accepted_successor_provenance_fallback', {}
    for row in fallback['qualified']:
        day, key, price = row['date'], row['canonical_id'], row['conditional_valuation_close_usd']
        ref = {'reference': source, 'valuation_close_usd': str(price)}
        proof[day, key] = {'scope': 'valuation_only', 'execution_allowed': 'false', 'nominal_close_usd': str(price)}
        candidates.append({'date': day, 'security_id': key, 'agreed_price': True, 'valuation_only_candidates': [ref]})
    amended, applied, rejected = repairs.apply_marks(prices, trading, candidates, {source: proof})
    if len(applied) != len(candidates) or rejected:
        raise ValueError('Не все условные оценки можно применить без пересечения с торговыми ключами')
    return amended, applied


def calculate():
    protocol = repairs.lock(HERE / 'PROTOCOL.md', PROTOCOL_SHA)
    residual_file = residual.HERE / 'result.json'
    residual_info = repairs.lock(residual_file, RESIDUAL_SHA)
    successor_info = repairs.lock(successors.HERE / 'result.json', SUCCESSOR_SHA)
    residual_receipt = load_json(residual_file)
    successor_receipt = load_json(successors.HERE / 'result.json')
    verify_dependencies(residual_receipt)
    verify_dependencies(successor_receipt)
    split_receipt = load_json(CNC_DIR / 'result.json')
    split_info = repairs.lock(SPLIT, split_receipt['source_sha256'][SPLIT.relative_to(repairs.ROOT).as_posix()])
    tape, windows, rule, baseline = residual.input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    features, holder = readiness.checks.read_datapoints()
    entries, schedule = readiness.schedule_report(tape, windows, rule, features, holder)
    prices, direct_prices = residual.add_prices(marks, trading, baseline, load_json(residual.PRICE_EVIDENCE))
    cash, direct_cash = residual.add_cash(events, days, baseline, load_json(residual.CASH_EVIDENCE))
    if (direct_prices != residual_receipt['valuation_only_prices']
            or normalized(direct_cash) != residual_receipt['conditional_cash_events']):
        raise ValueError('Переиспользованные ценовые или денежные дополнения расходятся с квитанцией')
    with_split, cnc = check_cnc(prices, cash, days, split_receipt['cnc_witness'])
    adjusted = prices, with_split, *tape[2:]
    after_entries, after_schedule = readiness.schedule_report(adjusted, windows, rule, features, holder)
    compare_entry(entries, after_entries, schedule, after_schedule, load_json(repairs.BASELINE))
    if adjusted[7] is not trading or len(days) != 253 or len(entries) != 12:
        raise ValueError('Изменились торговые ключи или календарь')

    bridge = successors.IdentityBridge.read(successors.identity_receipt.MOVES)
    successors.check_dated_bridge(bridge)
    fallback = successor_receipt['conditional_provenance_fallback']
    conditional_prices, anchors = apply_conditional(prices, trading, fallback)
    input_price_sets = [keys(baseline['valuation_only_marks']), keys(direct_prices), keys(anchors)]
    if len(set.union(*input_price_sets)) != sum(map(len, input_price_sets)):
        raise ValueError('Ценовые дополнения пересекаются')
    cash_keys = {(str(row['date']), row['security_id']) for row in direct_cash}
    confirmed_keys = {(row['date'], row['security_id']) for row in baseline['supplemental_cash_events']}
    if len(cash_keys | confirmed_keys | {(str(cnc['date']), cnc['security_id'])}) != len(cash_keys) + len(confirmed_keys) + 1:
        raise ValueError('Дополнения событий пересекаются')

    reports = {}
    for horizon, supports in successors.held_sets(days, schedule).items():
        reports[horizon] = {}
        for label, native in supports.items():
            active = bridge.day_sets({day: native.get(day, set()) for day in days})
            strict = readiness.checks.mark_checks(prices, with_split, days, active)
            conditional = readiness.checks.mark_checks(conditional_prices, with_split, days, active)
            expected = {(row['date'], row['new_id']) for row in
                        successor_receipt['counts'][horizon][label]['newly_visible_successor_price_gaps']}
            if keys(strict['gaps'].get('nominal_close', ())) != expected or conditional['gaps'].get('nominal_close'):
                raise ValueError(f'{horizon}/{label}: несовпадение строгих или условных отметок')
            expected_events = strict['gaps'].get('corporate_terms', ())
            if conditional['gaps'].get('corporate_terms', ()) != expected_events or any(
                    key == cnc['security_id'] for _, key, *_ in expected_events):
                raise ValueError(f'{horizon}/{label}: ценовая оценка изменила права или не применен сплит')
            reports[horizon][label] = {'possible_positions': strict['positions_possible'],
                                       'strict_missing_price_count': len(expected),
                                       'conditional_missing_price_count': len(conditional['gaps'].get('nominal_close', ())),
                                       'strict_price_gaps': strict['gaps'].get('nominal_close', ()),
                                       'unresolved_corporate_terms': expected_events}
    return {
        'inputs': [protocol, residual_info, successor_info, split_info, file_info(CNC_DIR / 'result.json'),
                   file_info(Path(__file__))],
        'calendar_marks': len(days), 'signals': len(entries), 'basket_entry_keys': sum(
            row['basket']['all_conditions'] for row in after_entries.values()),
        'trade_keys_unchanged': True, 'valuation_price_layers_without_overlap': [len(s) for s in input_price_sets],
        'corporate_layers_without_overlap': [len(confirmed_keys), len(cash_keys), 1],
        'checks': reports, 'cnc_control': cnc,
        'legacy_events_not_transferred': successor_receipt['legacy_events_inventory_no_new_postings'],
        'wide_annual_cash_book_admission': 'pending_distribution_and_legacy_cash_continuity',
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    text = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if not check:
        print(text, end='')
    elif text != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Совместный аудит широкой поддержки 2019 разошелся с квитанцией\n')
    else:
        print('Совместный аудит широкой поддержки 2019 совпал')


if __name__ == '__main__':
    main()
