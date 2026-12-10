"""Compose accepted 2019 nominal valuation and dividend overlays and replay the common books."""

import argparse
from csv import DictReader
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.annual_replay.run import trace_receipt
from research.mop_dynamic_policy.causal_prefix_suite.run import clip_inputs
from research.mop_dynamic_policy.transfer_annual_2019 import run as annual
from research.mop_dynamic_policy.transfer_locked_child_2019 import cash_completeness as parents
from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from research.mop_dynamic_policy.transfer_sep27_2019 import run as sep27
from research.mop_dynamic_policy.transfer_successor_2019 import run as successors
from research.mop_dynamic_policy.transfer_successor_cash_2019 import run as successor_cash
from research.mop_dynamic_policy.transfer_successor_exact_2019 import run as exact
from research.mop_dynamic_policy.transfer_wide_admission_2019 import run as wide
from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
ROOT = wide.repairs.ROOT
MANIFEST_SHA = '3e89b42cfae766ef6e125e1be919e8902ea6fb550c9994aa6f5435dfe1ff7a7d'


def verify_items(items):
    for row in items:
        if file_info(ROOT / row['path']) != row:
            raise ValueError(f'Изменился замороженный вход {row["path"]}')


def valued_tape(tape, baseline):
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    priced, direct = residual.add_prices(marks, trading, baseline, load_json(residual.PRICE_EVIDENCE))
    amended, pvh = residual.add_cash(events, days, baseline, load_json(residual.CASH_EVIDENCE))
    previous = load_json(residual.HERE / 'result.json')
    if direct != previous['valuation_only_prices'] or annual.normalize(pvh) != previous['conditional_cash_events']:
        raise ValueError('Поправки после выделений или начисления PVH разошлись с принятыми')
    cnc = load_json(wide.CNC_DIR / 'result.json')['cnc_witness']
    amended, split = wide.check_cnc(priced, amended, days, cnc)

    accepted, missing, _ = exact.verify_quotes(
        load_json(exact.RECONCILIATION), load_json(successors.HERE / 'result.json')['conditional_provenance_fallback'])
    found, _ = sep27.final_quotes(load_json(sep27.SNAPSHOT), missing, load_json(sep27.REJECTED))
    priced, added = wide.apply_conditional(priced, trading, {'qualified': accepted + found})
    additions = {(day, key): D(value) for day, key, value, _ in direct}
    successor_values = {(row['date'], row['canonical_id']): D(row['conditional_valuation_close_usd'])
                        for row in accepted + found}
    if additions.keys() & successor_values.keys():
        raise ValueError('Источники оценок пересекаются')
    additions.update(successor_values)
    for (day, key), expected in additions.items():
        observed = D(str(priced.at[(pd.Timestamp(day), key), wide.repairs.MARK]))
        if observed != expected or (date.fromisoformat(day), key) in trading:
            raise ValueError(f'{day}/{key}: цена или торговый статус поменялись после объединения')
    if (len(direct), len(pvh), len(added), len(additions)) != (57, 4, 294, 351):
        raise ValueError('Не совпали размеры принятых поправок')
    return priced, amended, {'post_distribution_marks': len(direct), 'successor_marks': len(added),
                            'PVH_cash_updates': len(pvh), 'CNC_split': split}


def remap_successors(events, dates, bridge):
    path = successor_cash.HERE / 'terms.csv'
    receipt = load_json(successor_cash.HERE / 'result.json')
    verify_items(receipt['inputs'])
    amended, witnesses, removed, added = events.copy(), [], set(), set()
    with path.open(encoding='utf-8', newline='') as source:
        for term in DictReader(source):
            ex, pay = (date.fromisoformat(term[field]) for field in ('ex_date', 'pay_date'))
            old, new, ticker = (term[field] for field in ('old_id', 'new_id', 'ticker'))
            rate = D(term['usd_per_share'])
            if not bridge.by_old[old].first_session < dates[0] or bridge.issue(ex, old) != new:
                raise ValueError(f'{ticker}: старый выпуск возможен внутри окна')
            action = events[ex][old]
            if action.basis_failure or action.cash_failure or D(str(action.cash_usd)) != rate or action.payable_on.date() != pay:
                raise ValueError(f'{ex}/{old}: нарушены принятые условия дивиденда')
            amended[ex] = successor_cash.remap_session(events[ex], old, new, term['source_url'])
            proof = successor_cash.payment_witness(
                ex, pay, dates[dates.index(ex) - 1], amended[ex], old, new, ticker, rate)
            witnesses.append(term | {'microledger': proof})
            removed.add((ex, old))
            added.add((ex, new))
    if annual.normalize(witnesses) != receipt['witnesses'] or len(removed) != 5 or len(added) != 5:
        raise ValueError('Денежные микропроверки изменились после объединения')
    return amended, removed, added, witnesses


def parent_witness(events, dates, term, ticker):
    L = engine.ledger
    key, ex, pay, rate = term.instrument, term.ex, term.pay, term.rate
    prior = dates[dates.index(ex) - 1]
    book = L.Ledger([L.Instrument(key, ticker)], cash=1000, positions={key: 100},
                    as_of=L.Moment(prior, L.Phase.CLOSE), data_mode=L.DataMode.SYNTHETIC)
    payments, claims, units = {}, {}, {key: D(100)}
    if engine.post_events(book, ex, events[ex], payments, units, claims):
        raise ValueError(f'{key}/{ex}: подтвержденный дивиденд остановил микросчет')
    claim, = payments
    amount = rate * 100
    if (payments != {claim: pay} or claims != {claim: amount} or book.state.cash != 1000
            or {name: row.amount for name, row in book.state.receivables.items()} != claims):
        raise ValueError(f'{key}/{ex}: право или касса разошлись')
    if pay <= dates[-1]:
        proof = book.journal[0].evidence
        book.apply(L.PayClaim(event_id=f'{claim}:pay', when=L.Moment(pay, L.Phase.PAYMENT), evidence=proof, claim_id=claim))
    pending = sum((value.amount for value in book.state.receivables.values()), D(0))
    expected_pending = amount if pay > dates[-1] else D(0)
    if (pending != expected_pending or len(book.state.receivables) != int(pay > dates[-1])
            or book.state.cash != 1000 + amount - expected_pending or book.state.positions != units):
        raise ValueError(f'{key}/{ex}: сумма двух частей требования расходится')
    return {'entitlement_usd': amount, 'terminal_cash_usd': book.state.cash,
            'terminal_pending_usd': pending, 'pay': pay}


def add_parent_dividends(events, dates, signals):
    base = load_json(parents.BASE_RESULT)
    accepted = load_json(parents.HERE / 'cash_result.json')
    additions, audited = parents.verify_dates(load_json(parents.SOURCES), dates, base)
    next_events, inserted, witnesses = events.copy(), set(), []
    for term, audit in zip(additions, audited, strict=True):
        key, ex = term.instrument, term.ex
        old_session = next_events.get(ex, {})
        if key in old_session:
            raise ValueError(f'{key}/{ex}: отказ от двойного денежного события')
        template = next(row[key] for row in events.values() if key in row and row[key].event_type == 'dividends')
        next_events[ex] = {**old_session, key: template._replace(
            signal_date=pd.Timestamp(max(day for day in signals if day < ex)), date=pd.Timestamp(ex),
            cash_usd=term.rate, payable_on=pd.Timestamp(term.pay), basis_failure=False, cash_failure=False,
            split_ratio=1, event_evidence=term.source, event_status='issuer_ordinary_dividend_2019',
            cash_source_grade='issuer_confirmed_amount_record_pay')}
        inserted.add((ex, key))
        witnesses.append(audit | {'microledger': parent_witness(next_events, dates, term, audit['symbol'])})
    by_parent = {}
    coverage = accepted['issuer_cash_event_coverage']
    for symbol, key in parents.PARENTS.items():
        rows = {(day, D(str(items[key].cash_usd))) for day, items in next_events.items()
                if key in items and items[key].event_type == 'dividends' and not items[key].cash_failure}
        criteria = coverage[symbol]
        annual_rate = sum(rate for _, rate in rows)
        if len(rows) != criteria['published_count'] or annual_rate != D(criteria['new_annual_rate_usd']):
            raise ValueError(f'{symbol}: годовая сумма или количество начислений разошлись')
        by_parent[symbol] = {'dates': sorted(str(day) for day, _ in rows), 'usd_per_share': annual_rate}
    return next_events, inserted, witnesses, by_parent


def canonical_hash(items):
    hashed = json.dumps(items, ensure_ascii=False, separators=(',', ':'), default=str).encode()
    return sha256(hashed).hexdigest()


def valuation_hash(marks, active, dates):
    fields = [wide.repairs.MARK, 'quote_status']
    rows = []
    for day in dates:
        frame = marks.xs(pd.Timestamp(day), level='date').loc[sorted(active[day]), fields]
        rows.extend((day, key, D(str(price)), status) for key, price, status in frame.itertuples())
    return canonical_hash(rows)


def audit_coverage(tape, adjusted, windows, rule, dates, bridge):
    features, holder = wide.readiness.checks.read_datapoints()
    entries, original_scope = wide.readiness.schedule_report(tape, windows, rule, features, holder)
    observed, scope = wide.readiness.schedule_report(adjusted, windows, rule, features, holder)
    wide.compare_entry(entries, observed, original_scope, scope, load_json(wide.repairs.BASELINE))
    admitted = sum(row['basket']['all_conditions'] for row in observed.values())
    expected = load_json(wide.HERE / 'result.json')
    if admitted != 192:
        raise ValueError('Изменился допуск входов выбранных корзин')
    counts = {}
    for horizon, groups in successors.held_sets(dates, scope).items():
        counts[horizon] = {}
        for name, native in groups.items():
            active = bridge.day_sets({day: native.get(day, set()) for day in dates})
            report = wide.readiness.checks.mark_checks(*adjusted[:2], dates, active)
            gaps = report['gaps']
            if (gaps.get('nominal_close')
                    or annual.normalize(gaps.get('corporate_terms', []))
                    != expected['checks'][horizon][name]['unresolved_corporate_terms']):
                raise ValueError(f'{horizon}/{name}: новая ценовая или денежная неопределенность')
            counts[horizon][name] = report | {'valuations_sha256': valuation_hash(adjusted[0], active, dates)}
    return counts, admitted


def replays(raw, adjusted, removed):
    plan = {**load_json(annual.LEDGER_RULE), 'first_session': str(annual.FIRST)}
    source, rule = annual.nominal.gate.through(raw, plan, annual.LAST)
    amended, ready = annual.nominal.gate.through(adjusted, plan, annual.LAST)
    short, clipped = clip_inputs(adjusted, plan, annual.PREFIX)
    common = annual.study()
    prefix = {day: common[day] for day in short[2]}
    base = load_json(annual.HERE / 'result.json')
    verify_items(base['inputs'])
    retired = {key for _, key in removed}
    if len(short[3]) != 23 or len(prefix) != 2 or set(common) != set(amended[2]):
        raise ValueError('Не совпал календарь общего опыта')
    result = {}
    with threadpool_limits(limits=1), annual.certified_retry() as numerical:
        for name, spec in annual.POLICIES.items():
            baseline, full, before = [annual.normalize(annual.try_one(name, spec, study, tape, settings))
                                      for study, tape, settings in (
                                          (common, source, rule), (common, amended, ready), (prefix, short, clipped))]
            if baseline != base['books'][name]:
                raise ValueError(f'{name}: контроль разошелся с принятой книгой')
            retired_orders = any(key in retired for _, _, orders in full['submitted'] for key, *_ in orders)
            retired_fills = any(row[1] in retired for row in full['fills'])
            if (full['status'] != 'complete' or len(full['daily']) != 253 or len(full['signals']) != 12
                    or D(full['accounting']['maximum_nav_error_usd']) != 0
                    or retired_orders or retired_fills or any(retired.intersection(row['positions']) for row in full['signals'].values())
                    or len(before['daily']) != 23 or before['status'] != 'complete'):
                raise ValueError(f'{name}: неполная книга или недействующий остаток')
            annual.nominal.verify_prefix(full, before)
            baseline_hash, full_hash, prefix_hash = map(trace_receipt, (baseline, full, before))
            result[name] = {'base_sha256': baseline_hash, 'after_sha256': full_hash, 'prefix_sha256': prefix_hash,
                            'summary': full['summary'],
                            'changed_trace_parts': [field for field, value in full_hash.items() if value != baseline_hash[field]]}
    return result, numerical


def calculate():
    info = wide.repairs.lock(HERE / 'inputs.json', MANIFEST_SHA)
    inputs = load_json(HERE / 'inputs.json')
    verify_items(inputs)
    for stage in (wide.repairs, residual, wide, exact, sep27, parents):
        path = stage.HERE / ('cash_result.json' if stage is parents else 'result.json')
        verify_items(load_json(path)['inputs'])
    raw, _ = annual.source_tape(annual.FIRST, annual.LAST, load_json(annual.RULE))
    tape, windows, rule, initial = residual.input_tape()
    dates = sorted(tape[3])
    price, events, overlays = valued_tape(tape, initial)
    bridge = successors.IdentityBridge.read(successors.identity_receipt.MOVES)
    successors.check_dated_bridge(bridge)
    remapped, removed, canonical, successor_proofs = remap_successors(events, dates, bridge)
    cash, inserted, parent_proofs, parent_coverage = add_parent_dividends(remapped, dates, tape[2])

    start = {(day, key): row for day, items in events.items() for key, row in items.items()}
    end = {(day, key): row for day, items in cash.items() for key, row in items.items()}
    if (canonical & inserted or start.keys() - end.keys() != removed
            or end.keys() - start.keys() != canonical | inserted
            or any(start[key] is not end[key] for key in start.keys() & end.keys())):
        raise ValueError('Изменены незатронутые права или состав прав')
    if tape[7] != raw[7] or len(dates) != 253:
        raise ValueError('Подменены исходные торговые ключи или календарь')
    adjusted = (price, cash, *tape[2:])
    coverage, admitted = audit_coverage(tape, adjusted, windows, rule, dates, bridge)
    controls, retries = replays(raw, adjusted, removed)
    return {'inputs': [info, *inputs, file_info(Path(__file__))], 'overlay_changes': overlays, 'sessions': len(dates),
            'trade_keys_unchanged': True, 'admitted_basket_pairs': admitted, 'coverage': coverage,
            'events_sha256': canonical_hash([(day, key, end[day, key]) for day, key in sorted(end)]),
            'successor_cash_witnesses': successor_proofs, 'parent_cash_witnesses': parent_proofs,
            'parent_cash_coverage': parent_coverage, 'portfolio_controls': controls, 'solver_retries': retries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--write', action='store_true')
    modes.add_argument('--check', action='store_true')
    flags = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n'
    result = HERE / 'result.json'
    if flags.write:
        result.write_text(payload, encoding='utf-8')
    elif result.read_text(encoding='utf-8') != payload:
        parser.exit(1, 'Общая лента 2019 разошлась с квитанцией\n')
    print('Совместная сверка оценок, дивидендов и контрольных книг 2019 завершена')


if __name__ == '__main__':
    main()
