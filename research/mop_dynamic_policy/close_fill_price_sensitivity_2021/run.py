"""Price the first two frozen 2021 batches separately from portfolio marks."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_forecast_blend import run as blend
from tools.data_foundation import s04_close_replay as engine
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR = blend.previous
YEAR = PAIR.guard.year_2021
ANNUAL = PAIR.guard.annual
PINS = {
    HERE / 'PROTOCOL.md': '92833162e463d0c476f78bbfb8a7ad74a29f71cfb1e70f1de15161bbe05e3e84',
    blend.HERE / 'result.json': '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    Path(blend.__file__): 'b25776fa4b4f69f249b443e260340004a42042bbf78d5feb362171120b2bc7ef',
}
BPS = (0, 10, 25)
PRICE = 'nominal_close_candidate_usd'
L = engine.ledger


def execution_price(close, amount, bps):
    direction = 1 if amount > 0 else -1
    varied = close * (1 + D(bps * direction) / 10_000)
    mode = ROUND_CEILING if amount > 0 else ROUND_FLOOR
    return varied.quantize(D('0.01'), rounding=mode) if bps else close


def limit_allows(amount, quote, limit):
    return quote <= limit if amount > 0 else quote >= limit


def carry_claims(book, actions, signal):
    net = defaultdict(D)
    inherited = []
    events = sorted(actions.items())
    fills = iter(sorted(book['fills'], key=lambda row: row[0]))
    trade = next(fills, None)
    for day, rows in events:
        if day > signal:
            break
        while trade is not None and trade[0] < day:
            net[trade[1]] += trade[2]
            trade = next(fills, None)
        for key, event in rows.items():
            if not net[key]:
                continue
            if event.split_ratio != 1 or event.basis_failure or event.cash_failure:
                raise ValueError(f'{day}/{key}: требуется отдельная сверка предыдущих прав')
            if event.cash_usd and event.payable_on.date() > signal:
                inherited.append({'security_id': key, 'ex_date': day, 'pay_date': event.payable_on.date(),
                                  'held_on_ex': net[key], 'per_share': D(str(event.cash_usd)),
                                  'amount': net[key] * D(str(event.cash_usd)), 'source': event.event_evidence})
    return inherited


def ledger_run(signal, day, seed, claims, orders, before_marks, marks, tradable, fee, registry, bps):
    state = L.Ledger(registry, cash=seed['settled_cash_usd'], positions=seed['positions'],
                     data_mode=L.DataMode.SYNTHETIC)
    pending = {}
    for serial, row in enumerate(claims):
        key = row['security_id']
        if row['held_on_ex'] != seed['positions'].get(key) or row['ex_date'] > signal:
            raise ValueError('Ранее начисленное право несовместимо с зафиксированной позицией')
        when = L.Moment(row['ex_date'], L.Phase.BEFORE_OPEN, serial)
        evidence = L.Evidence(L.EvidenceStatus.SYNTHETIC, row['source'], when)
        claim = f'{key}:{row["ex_date"]}'
        state.apply(L.DividendEntitlement(event_id=f'opening:{claim}', when=when, evidence=evidence,
                                         instrument_id=key, claim_id=claim, ex_date=row['ex_date'],
                                         pay_date=row['pay_date'], amount_per_nominal_share=row['per_share']))
        pending[claim] = row, evidence
    for serial, key in enumerate(sorted(before_marks)):
        price = engine.quote(before_marks[key], signal, L.Phase.CLOSE, 'known signal close')
        state.apply(L.SetMark(event_id=f'signal:{key}', when=L.Moment(signal, L.Phase.CLOSE, serial),
                             evidence=price.evidence, instrument_id=key, price=price))
    if state.valuation().total != seed['nav_usd']:
        raise ValueError('Исходный NAV не совпал с ценами сигнала и открытыми правами')
    decisions, filled = [], []
    sales = D(0)
    for serial, (key, amount, limit) in enumerate(orders):
        market = marks[key]
        quote = execution_price(market, amount, bps)
        cost = abs(amount) * quote * fee
        if key not in tradable:
            status = 'trade_filter'
        elif not limit_allows(amount, quote, limit):
            status = 'outside_limit'
        elif amount > 0 and amount * quote + cost > state.state.cash - sales:
            status = 'insufficient_available_cash'
        else:
            status = 'filled'
            price = engine.quote(quote, day, L.Phase.TRADE, 'directional slippage scenario', fill=True)
            state.apply(L.Trade(event_id=f'fill:{serial}', when=L.Moment(day, L.Phase.TRADE, serial),
                                evidence=price.evidence, instrument_id=key, quantity=amount, price=price, fee=cost))
            if amount < 0:
                sales += -amount * quote - cost
            filled.append((day, key, amount, quote, cost))
        decisions.append({'security_id': key, 'quantity': amount, 'limit_usd': limit,
                          'nominal_close_usd': market, 'execution_quote_usd': quote, 'status': status})
    current = state.state
    held = {key: amount for key, amount in current.positions.items() if amount}
    for index, key in enumerate(sorted(held)):
        price = engine.quote(marks[key], day, L.Phase.CLOSE, 'nominal portfolio close')
        state.apply(L.SetMark(event_id=f'close:{key}', when=L.Moment(day, L.Phase.CLOSE, index),
                             evidence=price.evidence, instrument_id=key, price=price))
    paid = D(0)
    for index, (key, (row, evidence)) in enumerate(pending.items()):
        if row['pay_date'] <= day:
            state.apply(L.PayClaim(event_id=f'payment:{key}', when=L.Moment(day, L.Phase.PAYMENT, index),
                                  evidence=evidence, claim_id=key))
            paid += row['amount']
    return {'fills': filled, 'decisions': decisions, 'positions': held, 'pending_sales_usd': sales,
            'cash_available_before_dividend_usd': current.cash - sales, 'dividend_paid_after_trade_usd': paid,
            'cash_available_usd': state.state.cash - sales, 'nav_usd': state.valuation().total}


def reconcile(result, seed, claims, orders, marks, tradable, fee, bps, day):
    held = defaultdict(Fraction, {key: Fraction(qty) for key, qty in seed['positions'].items()})
    cash = Fraction(seed['settled_cash_usd'])
    pending = Fraction(0)
    count = Counter()
    for (key, shares, limit), observed in zip(orders, result['decisions'], strict=True):
        q = int(shares)
        direction = (q > 0) - (q < 0)
        close = Fraction(marks[key])
        raw_cents = close * (10_000 + direction * bps) / 100
        rounded_cents = direction * -(-direction * raw_cents.numerator // raw_cents.denominator)
        adjusted = Fraction(rounded_cents, 100) if bps else close
        premium = abs(q) * adjusted * Fraction(fee)
        if key not in tradable:
            outcome = 'trade_filter'
        elif direction * adjusted > direction * Fraction(limit):
            outcome = 'outside_limit'
        elif q > 0 and q * adjusted + premium > cash:
            outcome = 'insufficient_available_cash'
        else:
            outcome = 'filled'
            held[key] += q
            if q > 0:
                cash -= q * adjusted + premium
            else:
                pending += -q * adjusted - premium
        if observed['status'] != outcome or Fraction(observed['execution_quote_usd']) != adjusted:
            raise ValueError(f'{key}: расчет цены или результата исполнения расходится')
        count[outcome] += 1
    paid = sum(Fraction(row['amount']) for row in claims if row['pay_date'] <= day)
    total_claims = sum(Fraction(row['amount']) for row in claims)
    expected_nav = cash + pending + total_claims + sum(qty * Fraction(marks[key]) for key, qty in held.items())
    if (result['positions'] != {key: qty for key, qty in held.items() if qty}
            or Fraction(result['cash_available_before_dividend_usd']) != cash
            or Fraction(result['dividend_paid_after_trade_usd']) != paid
            or Fraction(result['cash_available_usd']) != cash + paid or Fraction(result['pending_sales_usd']) != pending
            or Fraction(result['nav_usd']) != expected_nav):
        raise ValueError('Денежный и позиционный счет не прошел независимую реконструкцию')
    return dict(count)


def case(book, tape, signal, orders, fee):
    frame = tape[2][signal]
    day = pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
    seed = book['signals'][str(signal)]
    needed = set(seed['positions']) | {key for key, _, _ in orders}
    if seed['unsettled_sales_usd'] or needed & tape[1].get(day, {}).keys():
        raise ValueError(f'{day}: неизвестный денежный переход или действие во время теста')
    claims = carry_claims(book, tape[1], signal)
    held_claims = sum((row['amount'] for row in claims), D(0))
    if held_claims != seed['dividend_receivables_usd']:
        raise ValueError(f'{day}: исходные требования не сверились')
    states = []
    for relevant in (signal, day):
        rows = tape[0].xs(pd.Timestamp(relevant), level='date')
        valued = {key: D(str(rows.at[key, PRICE])) for key in needed}
        if any(not price.is_finite() or price <= 0 for price in valued.values()):
            raise ValueError(f'{relevant}: есть отсутствующая цена закрытия')
        states.append(valued)
    before_marks, marks = states
    tradable = {key for key in needed if (day, key) in tape[7] and (day, key) not in tape[6]}
    outputs = {}
    baseline = next(row for row in book['daily'] if row['date'] == day)
    for bps in BPS:
        output = ledger_run(signal, day, seed, claims, orders, before_marks, marks, tradable, fee, tape[8], bps)
        counts = reconcile(output, seed, claims, orders, marks, tradable, fee, bps, day)
        nav = output['nav_usd']
        outputs[str(bps)] = output | {'nav_usd': nav, 'counts': counts,
                                      'delta_vs_ordinary_usd': nav - baseline['nav_usd'],
                                      'commissions_usd': sum(row[-1] for row in output['fills'])}
    control = outputs['0']
    prior_fills = [item for item in book['fills'] if item[0] == day]
    if (control['fills'] != prior_fills or control['delta_vs_ordinary_usd']
            or control['cash_available_usd'] != baseline['settled_cash_usd']
            or control['pending_sales_usd'] != baseline['unsettled_sales_usd']):
        raise ValueError(f'{day}: новый нулевой сценарий разошелся с исходной книгой')
    result = {'signal': signal, 'session': day, 'first_free_cash_day': tape[4][day], 'carried_claims': claims,
              'results': outputs}
    if any(qty < 0 for _, qty, _ in orders):
        buyer = next(key for key, qty, _ in orders if qty > 0)
        seller = next(key for key, qty, _ in orders if qty < 0)
        tight = tuple((key, qty, marks[key] if key in (buyer, seller) else limit) for key, qty, limit in orders)
        test = ledger_run(signal, day, seed, claims, tight, before_marks, marks, tradable, fee, tape[8], 25)
        reconcile(test, seed, claims, tight, marks, tradable, fee, 25, day)
        selected = [row for row in test['decisions'] if row['security_id'] in (buyer, seller)]
        if len(selected) != 2 or any(row['status'] != 'outside_limit' for row in selected):
            raise ValueError('Две заявки за лимитом должны остаться без исполнения')
        result['tight_limit_negative_control'] = selected
    return result


def calculate():
    records = [file_info(path) for path in PINS]
    for row, expected in zip(records, PINS.values(), strict=True):
        if row['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {row["path"]}')
    old = load_json(blend.HERE / 'result.json')
    baseline = load_json(blend.BASE)
    runtime = old['setup']['runtime']
    if runtime != {'python': python_version(), **{name: version(name) for name in runtime if name != 'python'}}:
        raise ValueError('Версии вычислительной среды разошлись')
    for row in old['inputs'] + baseline['inputs']:
        if file_info(ANNUAL.ROOT / row['path']) != row:
            raise ValueError(f'Изменился вход годовой книги {row["path"]}')
    prepared, _ = YEAR.source_tape(YEAR.FIRST, YEAR.LAST, load_json(YEAR.RULE))
    prepared, rights, _ = YEAR.source_rights(prepared)
    tape, _, _ = YEAR.restore(prepared, rights, end=YEAR.LAST)
    model, _ = blend.middle_study(YEAR.scenario_inputs(),
                                 load_json(YEAR.BASE_RANKS)['signals'] | load_json(YEAR.FULL_HISTORY)['signals'])
    with threadpool_limits(limits=1), patch.object(YEAR, 'scenario_inputs', return_value=model):
        receipt, book, _, _ = PAIR.replay_transfer(PAIR.guard.observed_book, baseline, blend.BLEND,
                                                    Fraction(1, 20), PAIR.guard.equal_step_limit())
    if ANNUAL.encoded(receipt) != ANNUAL.encoded(old['forecasts'][blend.BLEND]['calendar_2021']):
        raise ValueError('Изменилась принятая годовая книга')
    fee = D(load_json(YEAR.LEDGER_RULE)['commission_bps_per_side']) / 10_000
    cases = [case(book, tape, day, orders, fee) for day, _, orders in book['submitted'][:2]]
    if any(limit_allows(size, execution_price(D(100), size, 25), D(limit))
           for size, limit in ((1, '100.10'), (-1, '99.90'))):
        raise ValueError('Отрицательный контроль лимита продаж и покупок дал исполнение')
    return {'inputs': records + [file_info(Path(__file__))], 'dated_tape_inputs': [file_info(path) for path in tape[-1]], 'cases': cases,
            'annual_control_matches': True, 'buy_and_sell_limit_negative_controls_pass': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n'
    saved = HERE / 'result.json'
    if args.write:
        saved.write_text(payload, encoding='utf-8')
    elif saved.read_text(encoding='utf-8') != payload:
        parser.exit(1, 'Двусторонняя проверка цены разошлась с квитанцией\n')
    print('Совпали обе исходные сессии и три сценария цены исполнения')


if __name__ == '__main__':
    main()
