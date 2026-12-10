"""Exercise the three corporate actions with valuation and cash kept separate."""

import argparse
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from tools.s09.s04_economic_rights import ENGINE
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.json'
MARKS = HERE / 'ex_marks.json'
STARTING_CASH = Decimal(1000)
HOLDINGS = (1, 2, 7, 99, 100, 101)
HALF = Fraction(1, 2)
FUNDS = {'ITOT': 239724, 'IWB': 239707}


class RegisteredCovetrusLedger(ledger.Ledger):
    """Apply the issuer's nearest-whole rule to one registered holder."""

    def _spin_off(self, state, action):
        if (action.child_id != 'CUSIP.22304C100' or not isinstance(action.ratio, Fraction)
                or action.ratio != Fraction(2, 5) or action.delivered or action.legal_distribution_date > action.ex_date):
            raise ledger.ValidationError('Expected the registered CVET distribution')
        super()._spin_off(state, action)
        claim_id = action.fraction_claim_id or action.event_id + ':cash_in_lieu'
        claim = state.receivables.pop(claim_id, None)
        if claim is None:
            return
        state.used_claim_ids.remove(claim_id)
        if claim.underlying_quantity > HALF:
            child = action.child_id
            state.positions[child] = state.positions.get(child, Decimal(0)) + 1
            state.sellable.setdefault(child, Decimal(0))


def child_mark(term, snapshots, raw):
    child, stamp = term['child'], term['ex'].replace('-', '')
    pair = [row for row in snapshots if row['symbol'] == child and row['date'] == stamp]
    if {row['fund'] for row in pair} != {'ITOT', 'IWB'} or len(pair) != 2:
        raise ValueError(f'Отсутствует контроль двух фондов {child}')
    keys = term['child_isin'][2:-1]
    marks = []
    for item in pair:
        row, = item['rows']
        nominal = Decimal(row['unitPrice'])
        if (item['as_of'] != stamp or item['product'] != FUNDS[item['fund']] or item['cusip'] != keys
                or row['cusip'] != keys or row['ticker'] != child
                or row['isin'] != term['child_isin'] or row['currencyCode'] != 'USD' or row['assetClass'] != 'Equity'
                or Decimal(row['localFxRate']) != 1 or Decimal(row['unitsHeld']) <= 0 or nominal <= 0):
            raise ValueError(f'Некорректная позиция фонда {child}')
        if raw is not None:
            payload = (raw / item['file']).read_bytes()
            if (len(payload), sha256(payload).hexdigest()) != (item['size'], item['sha256']):
                raise ValueError(f'Изменился исходный ответ {item["file"]}')
            data = json.loads(payload, parse_float=Decimal)
            points = data['componentsByNameMap']['holdings']['containersByNameMap']['all']['dataPointsByNameMap']
            matches = [i for i, (ticker, cusip) in enumerate(zip(points['ticker']['value'],
                                                                points['cusip']['value'], strict=True))
                       if ticker == child or cusip == keys]
            if (len(matches) != 1 or str(points['asOfDate']['value']) != stamp
                    or data['productId'] != item['product'] or data['currencyCode'] != 'USD'):
                raise ValueError(f'Неоднозначная дата или выпуск в {item["file"]}')
            i, = matches
            if any(str(points[field]['value'][i]) != value for field, value in row.items()):
                raise ValueError(f'Выдержка и исходный ответ расходятся {item["file"]}')
        marks.append(nominal)
    if marks[0] != marks[1]:
        raise ValueError(f'Оценки фондов расходятся {child}')
    return marks[0]


def put_mark(book, instrument, price, day, sequence):
    when = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'published nominal close', when)
    value = ledger.Price(price, ledger.PriceBasis.NOMINAL, evidence, observed_at=when)
    book.apply(ledger.SetMark(event_id='mark-' + instrument, when=when, evidence=evidence,
                              instrument_id=instrument, price=value))


def market_only_fraction(fraction, price):
    with localcontext() as context:
        context.prec = 50
        return (Decimal(fraction.numerator) * price / Decimal(fraction.denominator)).quantize(Decimal('0.000001'))


def book_case(term, quantity, prior, day, next_session, mark_before, mark_after, close_child, old):
    parent, child = 'CUSIP.' + term['parent_cusip'], 'CUSIP.' + term['child_isin'][2:-1]
    identities = [ledger.Instrument(parent, term['parent']), ledger.Instrument(child, term['child'])]
    mark = ENGINE.quote(mark_before, prior, ledger.Phase.CLOSE, 'conditional published close')
    setup = {'cash': STARTING_CASH, 'positions': {parent: quantity}, 'marks': {parent: mark},
             'as_of': ledger.Moment(prior, ledger.Phase.CLOSE), 'data_mode': ledger.DataMode.SYNTHETIC}
    uncorrected = ledger.Ledger(identities, **setup)
    stop = ENGINE.post_events(uncorrected, day, {parent: old}, {}, {parent: Decimal(quantity)}, {})
    if not stop or stop['reason'] != old.event_status or uncorrected.journal:
        raise ValueError(f'Исходный неизвестный выпуск не остановил проводки {parent}')

    registered = term['fraction_rule'] == 'nearest_whole_for_registered_holder'
    model = RegisteredCovetrusLedger if registered else ledger.Ledger
    book = model(identities, **setup)
    before = book.valuation().total
    moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, term['terms_url'], moment)
    ratio = Fraction(term['ratio'])
    claim_id = 'distribution:cash_in_lieu'
    book.apply(ledger.SpinOff(event_id='distribution', when=moment, evidence=evidence, parent_id=parent,
                             child_id=child, ratio=ratio, ex_date=day,
                             legal_distribution_date=date.fromisoformat(term['legal_distribution']),
                             eligible_nominal_qty=Decimal(quantity),
                             fraction_claim_id=None if registered else claim_id, delivered=False))
    put_mark(book, parent, mark_after, day, 0)
    put_mark(book, child, close_child, day, 1)
    entitlement = Fraction(quantity) * ratio
    whole = int(entitlement + HALF) if registered else int(entitlement)
    fraction = Fraction() if registered else entitlement - whole
    state = book.state
    value = book.valuation(allow_incomplete=True)
    subtotal = STARTING_CASH + quantity * mark_after + whole * close_child
    if (state.positions.get(child, Decimal(0)) != whole or state.sellable.get(child, Decimal(0)) != 0
            or state.cash != STARTING_CASH or state.positions[parent] != quantity
            or before != STARTING_CASH + quantity * mark_before or value.known_subtotal != subtotal
            or value.total != (None if fraction else subtotal) or set(state.receivables) != ({claim_id} if fraction else set())):
        raise ValueError(f'Расходится счет {parent}/{quantity}')
    if fraction:
        claim = state.receivables[claim_id]
        if claim.underlying_quantity != fraction or claim.amount is not None or claim.pay_date is not None:
            raise ValueError('Дробное требование не подтверждает сумму или денежную дату')

    trade_at = ledger.Moment(next_session, ledger.Phase.TRADE)
    trade_proof = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'diagnostic attempted sale', trade_at)
    sell = ledger.Trade(event_id='blocked-sale', when=trade_at, evidence=trade_proof, instrument_id=child,
                        quantity=Decimal(-1), price=ledger.Price(close_child, ledger.PriceBasis.NOMINAL,
                        trade_proof, observed_at=trade_at, executable=True))
    try:
        book.apply(sell)
    except (ledger.IncompleteValuation, ledger.UnavailableSale) as error:
        blocked = type(error).__name__
    else:
        raise ValueError('Недоставленная позиция была продана')
    if blocked != ('IncompleteValuation' if fraction else 'UnavailableSale') or book.state != state:
        raise ValueError('Попытка продажи изменила неисполняемый счет')
    mark_fraction = market_only_fraction(fraction, close_child)
    return book, {'parent_shares': quantity, 'exact_proportional_entitlement': str(entitlement),
                  'locked_child_shares': whole, 'unknown_cash_fraction': str(fraction),
                  'before_usd': before, 'strict_total_usd': value.total, 'known_subtotal_usd': subtotal,
                  'fraction_mark_proxy_usd': mark_fraction, 'total_with_fraction_mark_proxy_usd': subtotal + mark_fraction,
                  'cash_usd': state.cash, 'sale_control_date': next_session, 'sale_control': blocked}


def ktb_cash_case(book, terms, days, child):
    count = book.state.positions[child]
    receipts = []
    for i, data in enumerate(terms):
        ex, record, pay = map(date.fromisoformat, (data['ex'], data['record'], data['pay']))
        if days[days.index(record) - 1] != ex or pay not in days or ex >= pay:
            raise ValueError('Не совпадает торговый календарь дивиденда KTB')
        amount = Decimal(data['usd'])
        if amount != Decimal('0.56'):
            raise ValueError('Изменилась объявленная ставка KTB')
        at = ledger.Moment(ex, ledger.Phase.BEFORE_OPEN)
        evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, data['url'], at)
        claim = f'ktb-dividend-{i}'
        cash_before = book.state.cash
        book.apply(ledger.DividendEntitlement(event_id=claim, when=at, evidence=evidence,
                   instrument_id=child, amount_per_nominal_share=amount, pay_date=pay, claim_id=claim,
                   eligible_nominal_qty=count, ex_date=ex))
        ex_cash = book.state.cash
        ex_state = book.state
        if ex_state.receivables[claim].amount != count * amount:
            raise ValueError('Начисление KTB расходится с числом целых акций')
        early = ledger.Moment(ex, ledger.Phase.PAYMENT)
        try:
            book.apply(ledger.PayClaim(event_id='early-' + claim, when=early, evidence=evidence, claim_id=claim))
        except ledger.PaymentNotDue:
            if book.state != ex_state:
                raise ValueError('Ранняя выплата изменила состояние')
        else:
            raise ValueError('Проведена выплата до объявленной даты')
        payment = ledger.Moment(pay, ledger.Phase.PAYMENT)
        book.apply(ledger.PayClaim(event_id='pay-' + claim, when=payment, evidence=evidence, claim_id=claim))
        if ex_cash != cash_before or book.state.cash != cash_before + count * amount or claim in book.state.receivables:
            raise ValueError('Не совпали начисление и условная выплата KTB')
        receipts.append({'ex': ex, 'pay': pay, 'whole_shares': count, 'cash_before_pay_usd': ex_cash,
                         'cash_after_pay_usd': book.state.cash, 'cash_change_usd': count * amount,
                         'early_payment_refused': True})
    return receipts


def calculate(raw=None):
    terms = load_json(TERMS)
    snapshots = load_json(MARKS)
    tape, _, _, baseline = residual.input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    accepted, _ = residual.add_prices(marks, trading, baseline, load_json(residual.PRICE_EVIDENCE))
    result = {}
    for term in terms['events']:
        parent = 'CUSIP.' + term['parent_cusip']
        day = date.fromisoformat(term['ex'])
        index = days.index(day)
        prior, next_session = days[index - 1], days[index + 1]
        if not date.fromisoformat(term['record']) < date.fromisoformat(term['legal_distribution']) < day:
            raise ValueError(f'Расходится порядок дат распределения {parent}')
        old = events[day][parent]
        if not old.basis_failure or old.event_type != 'splits' or old.source_symbol != term['parent']:
            raise ValueError(f'Изменилась исходная запись {parent}')
        p0 = Decimal(str(accepted.at[(pd.Timestamp(prior), parent), residual.previous.MARK]))
        p1 = Decimal(str(accepted.at[(pd.Timestamp(day), parent), residual.previous.MARK]))
        px = child_mark(term, snapshots, raw)
        cases, dividend_witness = [], []
        for q in HOLDINGS:
            book, row = book_case(term, q, prior, day, next_session, p0, p1, px, old)
            cases.append(row)
            if q == 100 and term['child'] == 'KTB':
                dividend_witness = ktb_cash_case(book, terms['ktb_cash'], days, 'CUSIP.50050N103')
        result[term['parent']] = {'prior_day': prior, 'event_day': day, 'parent_prior_usd': p0, 'parent_ex_usd': p1,
                                  'child_ex_usd': px, 'cases': cases, 'child_cash_witness': dividend_witness}
    return {'inputs': [file_info(path) for path in (TERMS, MARKS, HERE / 'PROTOCOL.md', Path(__file__),
                                                   residual.HERE / 'result.json')],
            'events': result, 'scope': 'fixed_eligible_holding_no_assumed_broker_delivery'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.raw_dir), ensure_ascii=False, indent=2, default=str) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Контрольные книги выделений разошлись\n')
    else:
        print('18 контрольных книг и выплаты KTB совпали')


if __name__ == '__main__':
    main()
