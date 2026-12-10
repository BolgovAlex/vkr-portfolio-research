"""Reproduce three annual corporate-action hold books on the accepted 2019 tape."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.mop_dynamic_policy.transfer_child_marks_2019 import run as child_marks
from research.mop_dynamic_policy.transfer_event_book_2019 import run as event_book
from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
START, END = date(2018, 12, 31), date(2019, 12, 31)
CASH = Decimal(1000)
SHARES = Decimal(100)
CASH_IN_LIEU_ID = 'distribution:cash_in_lieu'
MARKS = child_marks.HERE / 'marks.csv'
EVENT_RESULT = event_book.HERE / 'result.json'
PINS = {
    MARKS: '1fbd9df2d407792a509fda71287f8e62c5f2ffc2113044073799284746e825f7',
    child_marks.HERE / 'result.json': '8a806274b6bd5be5ccd49b7cd7d74449588dcc3f9106cf02c235cbc675a6ebc2',
    event_book.TERMS: '556621bd009ee400d5d94782f5b4235186b9f449c2323b6b3018d2bb727462c9',
    EVENT_RESULT: '7ddbd07b6a87ded54ece8f92e4f09f74a41568d3394bf0ab30491109030df4d3',
    Path(event_book.__file__): '189be47886b0e6e5f2efd10a99b330718c5ad204c90d8a8dc1a5cf685c8187c2',
    residual.HERE / 'result.json': '141e44b50bff3ebdcb399ac4c325f8b0c4982550b27fdf3503c8bdbb9b8c71ee',
    residual.PRICE_EVIDENCE: 'd197e7a8be63b3f59e3380aff87369b985b5388f142620e4971b7b4c32ce77dc',
    residual.CASH_EVIDENCE: '634949bef8caa9baafa6005c50d63ef002ae2c626bfd6f9e737ad387b9f147f1',
    Path(residual.__file__): '8343b2602124b5de8097b3bf5424bf4a6cf4c2c0f04c81de2947d25d6686daea',
    ROOT / 'integration/corporate_events_i1.py': 'ae3a07f855b728e9434451fe9126d8b8d38ed4833cb440b0fe2a1c405259a62c',
}
DAILY_FIELDS = (
    'parent', 'child', 'date', 'parent_shares', 'parent_sellable', 'child_shares', 'child_sellable',
    'parent_mark_usd', 'child_mark_usd', 'child_price_source', 'cash_usd',
    'open_dividend_receivables_usd', 'paid_today_usd', 'unknown_cash_fraction',
    'known_subtotal_usd', 'strict_nav_usd', 'fraction_mark_proxy_usd', 'nav_with_fraction_mark_proxy_usd',
)


@dataclass(frozen=True)
class CashTerm:
    instrument: str
    ex: date
    pay: date
    rate: Decimal
    source: str

    @property
    def claim_id(self):
        return f'dividend:{self.instrument}:{self.ex}'


def price(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f'Ожидалась положительная конечная цена, получено {value}')
    return amount


def parent_mark_series(prices, parent, days):
    series = prices.xs(parent, level='security_id')[residual.previous.MARK]
    result = {}
    for day in days:
        try:
            result[day] = price(series.at[pd.Timestamp(day)])
        except (InvalidOperation, KeyError, ValueError) as error:
            raise ValueError(f'Нет принятой цены {parent} на {day}') from error
    return result


def child_valuation_rows():
    result = {}
    with MARKS.open() as stream:
        for row in csv.DictReader(stream):
            key = row['security_id'], date.fromisoformat(row['date'])
            if key in result or row['purpose'] != 'valuation_only' or row['execution_allowed'] != 'false':
                raise ValueError(f'Повтор или неверный допуск дочерней оценки {key}')
            result[key] = price(row['nominal_close_usd']), row['source']
    if len(result) != 591:
        raise ValueError('Ожидался принятый слой из 591 дочерней оценки')
    return result


def parent_cash_terms(parent, event_day, tape, days):
    cash = []
    for day, daily in sorted(tape.items()):
        row = daily.get(parent)
        if row is None:
            continue
        if day == event_day:
            if not row.basis_failure or row.event_type != 'splits':
                raise ValueError(f'Изменился исходный статус выделения {parent} {day}')
            continue
        if (row.event_type != 'dividends' or row.basis_failure or row.cash_failure
                or row.split_ratio != 1 or pd.isna(row.payable_on)):
            raise ValueError(f'Открытое условие денежного события {parent} {day}: {row.event_status}')
        pay = row.payable_on.date()
        if day >= pay or day not in days or pay not in days or not row.event_evidence:
            raise ValueError(f'Дата или источник дивиденда {parent} не прошли проверку')
        cash.append(CashTerm(parent, day, pay, price(row.cash_usd), row.event_evidence))
    if parent not in tape[event_day]:
        raise ValueError(f'Исходное событие {parent} отсутствует')
    return cash


def child_cash_terms(child, ktb, days):
    if child != 'CUSIP.50050N103':
        return []
    result = []
    for record in ktb:
        ex, registered, pay = map(date.fromisoformat, (record['ex'], record['record'], record['pay']))
        if days[days.index(registered) - 1] != ex or pay not in days or ex >= pay or record['usd'] != '0.56':
            raise ValueError('Календарь выплаты KTB разошелся')
        result.append(CashTerm(child, ex, pay, Decimal(record['usd']), record['url']))
    if len(result) != 2 or len({item.ex for item in result}) != 2:
        raise ValueError('Ожидались две даты начисления KTB')
    return result


def proof(when, source):
    return ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, source, when)


def marked_value(mark, when, evidence):
    return ledger.Price(mark, ledger.PriceBasis.NOMINAL, evidence, observed_at=when)


def set_mark(book, day, sequence, instrument, mark, source):
    when = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
    evidence = proof(when, source)
    book.apply(ledger.SetMark(event_id=f'mark:{instrument}:{day}', when=when, evidence=evidence,
                              instrument_id=instrument, price=marked_value(mark, when, evidence)))


def spin_off(book, term, when, parent, child):
    book.apply(ledger.SpinOff(
        event_id='distribution', when=when, evidence=proof(when, term['terms_url']), parent_id=parent,
        child_id=child, ratio=Fraction(term['ratio']), ex_date=when.day,
        legal_distribution_date=date.fromisoformat(term['legal_distribution']),
        eligible_nominal_qty=SHARES, delivered=False,
        fraction_claim_id=None if term['fraction_rule'] == 'nearest_whole_for_registered_holder' else CASH_IN_LIEU_ID,
    ))


def accrue(book, term, sequence):
    when = ledger.Moment(term.ex, ledger.Phase.BEFORE_OPEN, sequence)
    quantity = book.state.positions.get(term.instrument, Decimal(0))
    book.apply(ledger.DividendEntitlement(event_id=term.claim_id, when=when, evidence=proof(when, term.source),
                                         instrument_id=term.instrument, eligible_nominal_qty=quantity,
                                         amount_per_nominal_share=term.rate, ex_date=term.ex,
                                         pay_date=term.pay, claim_id=term.claim_id))


def pay(book, term, sequence):
    when = ledger.Moment(term.pay, ledger.Phase.PAYMENT, sequence)
    book.apply(ledger.PayClaim(event_id='pay:' + term.claim_id, when=when,
                                evidence=proof(when, term.source), claim_id=term.claim_id))


def ledger_row(book, parent, child, day, p0, p1, child_source, paid_today):
    state = book.state
    value = book.valuation(allow_incomplete=True)
    dividends = {key: (claim.amount, claim.pay_date) for key, claim in state.receivables.items()
                 if claim.kind == 'cash_dividend'}
    cash_right = state.receivables.get(CASH_IN_LIEU_ID)
    if set(state.receivables) != set(dividends) | ({CASH_IN_LIEU_ID} if cash_right is not None else set()):
        raise ValueError('Обнаружено неожиданное открытое требование')
    if cash_right is not None and (cash_right.kind != 'cash_in_lieu' or cash_right.amount is not None
                                    or cash_right.pay_date is not None or cash_right.underlying_id != child):
        raise ValueError('Неизвестная компенсация получила неподтвержденное условие')
    fraction = cash_right.underlying_quantity if cash_right else Fraction()
    proxy = event_book.market_only_fraction(fraction, p1) if fraction else Decimal(0)
    unknown = (f'claim:{CASH_IN_LIEU_ID}',) if cash_right else ()
    if value.unknown_components != unknown:
        raise ValueError(f'{parent} {day}: строгая стоимость имеет неожиданные пропуски {value.unknown_components}')
    row = dict(
        parent=parent, child=child, date=day.isoformat(),
        parent_shares=state.positions[parent], parent_sellable=state.sellable[parent],
        child_shares=state.positions.get(child, Decimal(0)), child_sellable=state.sellable.get(child, Decimal(0)),
        parent_mark_usd=p0, child_mark_usd=p1, child_price_source=child_source, cash_usd=state.cash,
        open_dividend_receivables_usd=sum((amount for amount, _ in dividends.values()), Decimal(0)),
        paid_today_usd=paid_today, unknown_cash_fraction=str(fraction),
        known_subtotal_usd=value.known_subtotal, strict_nav_usd=value.total, fraction_mark_proxy_usd=proxy,
        nav_with_fraction_mark_proxy_usd=value.known_subtotal + proxy,
    )
    return row, dividends


def independent_row(parent, child, day, ex, p0, p1, dividend_terms, full_shares, fraction):
    shares = {parent: SHARES, child: Decimal(full_shares if day >= ex else 0)}
    cash_amounts = [(item, shares[item.instrument] * item.rate) for item in dividend_terms]
    outstanding = {item.claim_id: (amount, item.pay) for item, amount in cash_amounts
                   if item.ex <= day < item.pay}
    paid = sum((amount for item, amount in cash_amounts if item.pay <= day), Decimal(0))
    paid_today = sum((amount for item, amount in cash_amounts if item.pay == day), Decimal(0))
    dividend_value = sum((amount for amount, _ in outstanding.values()), Decimal(0))
    cash = CASH + paid
    known = cash + shares[parent] * p0 + shares[child] * (p1 or Decimal(0)) + dividend_value
    cash_fraction = fraction if day >= ex else Fraction()
    scaled = cash_fraction * Fraction(p1 or 0) * 10**6
    proxy = Decimal(round(scaled)).scaleb(-6)
    expected = dict(
        parent_shares=shares[parent], parent_sellable=shares[parent],
        child_shares=shares[child], child_sellable=Decimal(0), cash_usd=cash,
        open_dividend_receivables_usd=dividend_value, paid_today_usd=paid_today,
        unknown_cash_fraction=str(cash_fraction), known_subtotal_usd=known,
        strict_nav_usd=None if cash_fraction else known, fraction_mark_proxy_usd=proxy,
        nav_with_fraction_mark_proxy_usd=known + proxy,
    )
    return expected, outstanding


def run_book(term, ktb, clocks, prices, events, child_quotes, witness, supplemental_cash=()):
    ex = date.fromisoformat(term['ex'])
    parent = 'CUSIP.' + term['parent_cusip']
    child = 'CUSIP.' + term['child_isin'][2:-1]
    days = sorted(clocks)
    parent_marks = parent_mark_series(prices, parent, days)
    if parent_marks[ex] != Decimal(witness['parent_ex_usd']):
        raise ValueError(f'Разошлась родительская экс-цена {parent}')
    post_event = {day: child_quotes[child, day] for day in days if day >= ex}
    if post_event[ex][0] != Decimal(witness['child_ex_usd']):
        raise ValueError(f'Разошлась дочерняя экс-цена {child}')
    if any(item.instrument != parent or item.ex not in days or item.ex >= item.pay
           or (item.pay <= END and item.pay not in days) for item in supplemental_cash):
        raise ValueError(f'Некорректное дополнение обычных дивидендов {parent}')
    cash_terms = [*parent_cash_terms(parent, ex, events, days), *child_cash_terms(child, ktb, days),
                  *supplemental_cash]
    accruals, payments = defaultdict(list), defaultdict(list)
    for item in sorted(cash_terms, key=lambda row: (row.ex, row.instrument)):
        if item.instrument == child and item.ex <= ex:
            raise ValueError('Дочернее начисление предшествует возникновению права')
        accruals[item.ex].append(item)
        payments[item.pay].append(item)
    if len({item.claim_id for item in cash_terms}) != len(cash_terms):
        raise ValueError('Повтор денежного требования')

    registered = term['fraction_rule'] == 'nearest_whole_for_registered_holder'
    if not registered and term['fraction_rule'] != 'cash_in_lieu_pending':
        raise ValueError('Неизвестное правило распределения')
    proportional = Fraction(SHARES) * Fraction(term['ratio'])
    full_shares = int(proportional + Fraction(1, 2)) if registered else int(proportional)
    fraction = Fraction() if registered else proportional - full_shares
    case, = (row for row in witness['cases'] if row['parent_shares'] == int(SHARES))
    if (full_shares, str(fraction)) != (case['locked_child_shares'], case['unknown_cash_fraction']):
        raise ValueError(f'Права разошлись с принятым контрольным счетом {parent}')

    model = event_book.RegisteredCovetrusLedger if registered else ledger.Ledger
    initial = ledger.Moment(START, ledger.Phase.CLOSE)
    initial_mark = marked_value(parent_marks[START], initial, proof(initial, 'accepted daily parent mark'))
    positions = [ledger.Instrument(parent, term['parent']), ledger.Instrument(child, term['child'])]
    book = model(positions, cash=CASH, positions={parent: SHARES}, marks={parent: initial_mark},
                 as_of=initial, data_mode=ledger.DataMode.SYNTHETIC)
    rows = []
    for day, p0 in parent_marks.items():
        p1, child_source = post_event.get(day, (None, ''))
        if day == ex:
            spin_off(book, term, ledger.Moment(day, ledger.Phase.BEFORE_OPEN), parent, child)
        for i, item in enumerate(accruals[day], 1):
            accrue(book, item, i)
        if day != START:
            set_mark(book, day, 0, parent, p0, 'accepted daily parent mark')
        if p1 is not None:
            set_mark(book, day, 1, child, p1, child_source)
        before = book.state.cash
        for i, item in enumerate(payments[day]):
            pay(book, item, i)
        actual, actual_claims = ledger_row(book, parent, child, day, p0, p1, child_source, book.state.cash - before)
        expected, expected_claims = independent_row(parent, child, day, ex, p0, p1, cash_terms, full_shares, fraction)
        mismatches = {key: (expected[key], actual[key]) for key in expected if expected[key] != actual[key]}
        if mismatches or actual_claims != expected_claims:
            raise ValueError(f'{parent} {day}: не прошел независимый пересчет {mismatches} {actual_claims}')
        rows.append(actual)

    journal_counts = defaultdict(int)
    for item in book.journal:
        journal_counts[type(item.action).__name__] += 1
    expected_actions = {'SpinOff': 1, 'SetMark': len(days) - 1 + len(post_event)}
    if cash_terms:
        expected_actions['DividendEntitlement'] = len(cash_terms)
        payment_count = sum(item.pay <= END for item in cash_terms)
        if payment_count:
            expected_actions['PayClaim'] = payment_count
    if journal_counts != expected_actions:
        raise ValueError(f'{parent}: неожиданный набор операций {dict(journal_counts)}')
    terminal = rows[-1]
    result = dict(
        dates=len(rows), independent_daily_matches=len(rows), distribution=ex.isoformat(),
        strict_complete=sum(row['strict_nav_usd'] is not None for row in rows),
        strict_incomplete_dates=[row['date'] for row in rows if row['strict_nav_usd'] is None],
        conditional_price_complete=sum(row['nav_with_fraction_mark_proxy_usd'] is not None for row in rows),
        parent_price_count=len(parent_marks), child_price_count=len(post_event), journal_actions=dict(journal_counts),
        cash_events=[{'security_id': item.instrument, 'ex': item.ex, 'pay': item.pay, 'rate_usd': item.rate,
                      'source': item.source,
                      'applied_shares': SHARES if item.instrument == parent else Decimal(full_shares),
                      'model_payment_usd': (
                          item.rate * (SHARES if item.instrument == parent else Decimal(full_shares))
                          if item.pay <= END else None)}
                     for item in sorted(cash_terms, key=lambda row: (row.ex, row.instrument))],
        initial=rows[0], terminal=terminal,
    )
    return result, rows


def calculate(supplemental_cash=()):
    inputs = [residual.previous.lock(path, fingerprint) for path, fingerprint in PINS.items()]
    tape, _, _, baseline = residual.input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    if len(days) != 253 or (days[0], days[-1]) != (START, END):
        raise ValueError('Изменился принятый календарь 2019')
    prices, _ = residual.add_prices(marks, trading, baseline, load_json(residual.PRICE_EVIDENCE))
    distribution_events, _ = residual.add_cash(events, days, baseline, load_json(residual.CASH_EVIDENCE))
    terms = load_json(event_book.TERMS)
    witness = load_json(EVENT_RESULT)['events']
    parents = {'CUSIP.' + term['parent_cusip'] for term in terms['events']}
    if any(item.instrument not in parents for item in supplemental_cash):
        raise ValueError('Дополнительный дивиденд относится к незарегистрированному родителю')
    child_quotes = child_valuation_rows()
    output, rows = {}, []
    for term in terms['events']:
        parent = term['parent']
        parent_cash = [item for item in supplemental_cash if item.instrument == 'CUSIP.' + term['parent_cusip']]
        case, daily = run_book(term, terms['ktb_cash'], clocks, prices, distribution_events,
                               child_quotes, witness[parent], parent_cash)
        output[parent] = case
        rows.extend(daily)
    if len(rows) != 3 * len(days):
        raise ValueError('Дневная сверка должна охватывать все три счета')
    return {
        'inputs': inputs + [file_info(HERE / 'PROTOCOL.md'), file_info(Path(__file__))],
        'scope': 'hold_books_with_admitted_parent_cash_terms_and_no_observed_broker_delivery',
        'period': {'start': START, 'end': END, 'sessions': len(days)},
        'daily_rows': len(rows), 'books': output,
    }, rows


def render_daily(rows, fields=DAILY_FIELDS):
    output = StringIO(newline='')
    csv_writer = csv.DictWriter(output, fieldnames=fields, lineterminator='\n')
    csv_writer.writeheader()
    csv_writer.writerows(rows)
    return output.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true', help='Regenerate the report and daily values')
    args = parser.parse_args()
    report, rows = calculate()
    report_body = json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n'
    for file, body in ((HERE / 'result.json', report_body), (HERE / 'daily.csv', render_daily(rows))):
        if args.write:
            file.write_text(body, encoding='utf-8')
        elif file.read_text(encoding='utf-8') != body:
            parser.exit(1, f'Разошлись результаты {file.name}\n')
    print(f'Совпали {report["daily_rows"]} дневных строк трех книг')


if __name__ == '__main__':
    main()
