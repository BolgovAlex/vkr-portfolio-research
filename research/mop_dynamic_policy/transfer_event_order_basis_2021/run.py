"""Check order price basis and dated claims on the two 2021 separation sessions."""

import argparse
import csv
from datetime import date, datetime, time, timezone
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from hashlib import file_digest
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from integration import corporate_events_i1 as ledger
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
MARKET = HERE.parent / 'transfer_event_market_2021/result.json'
RECEIPT = HERE / 'prior_cta.json'
SETTINGS = ROOT / 'research/stages/s04/joint_2020_r5/protocol.json'
CENTS = D('0.01')
CHILD_CTA = {
    'DTE': ROOT / 'research/algorithm_growth/round6/dte_continuity/cta_extract.json',
    'IP': ROOT / 'research/algorithm_growth/round6/ip_o_distributions/cta_extract.json',
}


def quote(line):
    category, trans_time, _, symbol, instrument, market, _, close, *rest = next(csv.reader([line]))
    if category not in ('ParticipantEODSummary', 'ConsolidatedEODSummary') or market != 'NYSE' or instrument != 'Equity':
        raise ValueError(f'Ожидалась строка сводки по акции NYSE: {symbol}')
    value = D(close).quantize(CENTS)
    if value <= 0:
        raise ValueError(f'Неположительная цена: {symbol}')
    return symbol, value, time.fromisoformat(trans_time.removeprefix('_')), int(rest[3])


def verify_raw(directory, excerpts):
    for prior, report in excerpts.items():
        raw = directory / f"CTA.Summary.EODSUM.{prior.replace('-', '')}.csv"
        with raw.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != report['sha256']:
                raise ValueError(f'Расхождение исходной сводки {raw.name}')
        expected = {row['number']: row['raw'] for row in report['lines'].values()}
        with raw.open(encoding='ascii', newline='') as stream:
            lines = dict((number, line.rstrip('\r\n')) for number, line in enumerate(stream, 1)
                         if number in expected)
        if lines != expected:
            raise ValueError(f'Выдержки не совпадают с исходной сводкой {raw.name}')
        if prior == '2021-09-30':
            with raw.open(encoding='ascii', newline='') as stream:
                for row in csv.reader(stream):
                    if len(row) > 3 and row[0].endswith('EODSummary'):
                        ticker = ''.join(letter for letter in row[3].casefold() if letter.isalnum())
                        if ticker in ('ipw', 'ipwi', 'ipwd', 'ipwdw'):
                            raise ValueError('В сводке найден ожидавшийся отсутствующим IP when-issued')


def settlement_case(*, day, prior, evidence, parent, child, ratio, regular, child_mark,
                    reference, band, fee, opening, order, settlement):
    initial = D(10000)
    book = ledger.Ledger([ledger.Instrument(parent, parent), ledger.Instrument(child, child)],
                         cash=initial, positions={parent: opening} if opening else {},
                         as_of=ledger.Moment(prior, ledger.Phase.CLOSE),
                         data_mode=ledger.DataMode.SYNTHETIC)
    moment = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
    record = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, evidence, moment)
    book.apply(ledger.SpinOff(event_id='distribution', when=moment, evidence=record, parent_id=parent,
                             child_id=child, ratio=ratio, ex_date=day, legal_distribution_date=day,
                             delivered=False, eligible_nominal_qty=D(opening)))
    before = book.state
    claim_positions = Fraction(opening) * ratio
    whole, remainder = int(claim_positions), claim_positions - int(claim_positions)
    if before.positions.get(child, D(0)) != whole or before.sellable.get(child, D(0)) != 0:
        raise ValueError('Неверное начальное право или доступный лот')
    limit = (reference * (1 + band if order > 0 else 1 - band)).quantize(
        CENTS, rounding=ROUND_FLOOR if order > 0 else ROUND_CEILING)
    for sequence, (issue, value) in enumerate(((parent, regular), (child, child_mark))):
        # As in S04, MARK is the pre-trade valuation slot at the execution close.
        moment = ledger.Moment(day, ledger.Phase.MARK, sequence)
        ticket = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'confirmed close for valuation', moment)
        price = ledger.Price(value, ledger.PriceBasis.NOMINAL, ticket, observed_at=moment)
        book.apply(ledger.SetMark(event_id=f'mark:{issue}', when=moment, evidence=ticket, instrument_id=issue, price=price))
    within_limit = regular <= limit if order > 0 else regular >= limit
    filled, blocked, fee_paid = 0, None, D(0)
    if within_limit:
        moment = ledger.Moment(day, ledger.Phase.TRADE)
        record = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'conditional regular-way close', moment)
        price = ledger.Price(regular, ledger.PriceBasis.NOMINAL, record, executable=True, observed_at=moment)
        expected_fee = D(abs(order)) * regular * fee
        try:
            book.apply(ledger.Trade(event_id='conditional_trade', when=moment, evidence=record,
                                    instrument_id=parent, quantity=D(order), price=price, fee=expected_fee))
        except ledger.IncompleteValuation:
            if not remainder:
                raise
            blocked = 'unvalued_fractional_claim'
        else:
            if remainder:
                raise ValueError('Выполнена заявка с неоцененным правом')
            filled, fee_paid = order, expected_fee
    next_receipt = -filled * regular - fee_paid if filled < 0 else D(0)
    state = book.state
    valuation = book.valuation(allow_incomplete=True)
    fractions = list(state.receivables.values())
    expected_cash = initial - filled * regular - fee_paid - next_receipt
    if (state.positions.get(parent, D(0)) != opening + filled
            or state.positions.get(child, D(0)) != whole or state.sellable.get(child, D(0)) != 0
            or state.cash - next_receipt != expected_cash
            or valuation.known_subtotal != expected_cash + next_receipt + (opening + filled) * regular + whole * child_mark):
        raise ValueError('Денежный результат или количество не сошлись')
    if (len(fractions) != bool(remainder)
            or (fractions and (fractions[0].underlying_quantity != remainder or fractions[0].amount is not None))
            or (valuation.total is None) != bool(remainder)):
        raise ValueError('Дробное право должно сохранять неизвестную сумму отдельно')
    return {
        'prior_parent_units_with_right': opening, 'sent_quantity': order, 'price_limit_usd': limit,
        'within_price_limit': within_limit, 'accounting_blocker': blocked,
        'filled_quantity': filled, 'after_trade_parent_units': state.positions.get(parent, D(0)),
        'locked_whole_child_units': whole, 'sellable_child_units': 0, 'fractional_child_right': str(remainder),
        'fractional_cash_usd': None if remainder else 'not_applicable',
        'cash_available_usd': expected_cash, 'unsettled_sale_usd': next_receipt,
        'modeled_sale_settlement': settlement if filled < 0 else None,
        'known_subtotal_usd': valuation.known_subtotal, 'nav_complete_usd': valuation.total,
    }


def calculate(excerpts):
    planned = load_json(SETTINGS)
    band, rate = D(planned['limit_band']), D(planned['commission_bps_per_side']) / 10000
    result = {}
    for day_text, items in load_json(MARKET)['rows'].items():
        (parent, row), = items.items()
        day = date.fromisoformat(day_text)
        prior = date.fromisoformat(row['prior_signal']['date'])
        issue = row['ticker']
        terms = row['distribution']
        child_symbol = terms['child_ticker']
        child_key = terms['child_security_id']
        ratio = Fraction(**terms['child_shares_per_parent'])
        source = excerpts[str(prior)]
        signal_time = datetime.fromisoformat(row['prior_signal']['available_at_utc'])
        parsed = {}
        for key, item in source['lines'].items():
            symbol, value, exchange_time, volume = quote(item['raw'])
            stamp = datetime.combine(prior, exchange_time, tzinfo=ZoneInfo('America/New_York')).astimezone(timezone.utc)
            mapped = {'cum': issue, 'ex': issue + 'w', 'child': child_symbol + 'w'}
            if stamp >= signal_time or symbol != mapped[key] or volume <= 0:
                raise ValueError(f'Некорректный ключ или время наблюдения {day} {symbol}')
            parsed[key] = {'symbol': symbol, 'close_usd': value, 'message_utc': stamp.isoformat(),
                           'nyse_daily_volume_shares': volume}
        cum = parsed['cum']['close_usd']
        if cum != D(row['prior_signal']['close_usd']):
            raise ValueError(f'Разные цены родителя с правом: {day} {issue}')
        child_rows = load_json(CHILD_CTA[issue])[day_text.replace('-', '')]['rows']
        child_mark, = [quote(item['raw'])[1] for item in child_rows
                       if item['raw'].startswith('ConsolidatedEODSummary') and item['raw'].split(',')[3] == child_symbol]
        child_wi = parsed['child']['close_usd']
        proxy = (cum - child_wi * ratio.numerator / ratio.denominator).quantize(CENTS)
        reference = parsed['ex']['close_usd'] if 'ex' in parsed else proxy
        regular = D(row['market']['regular_way_close_usd'])
        base = dict(day=day, prior=prior, evidence=source['terms_url'], parent=parent, child=child_key,
                    ratio=ratio, regular=regular, child_mark=child_mark, band=band, fee=rate,
                    settlement=row['frozen_input_status']['model_settlement_date'])
        units = ratio.denominator
        cases = {}
        for label, start, order in (('sale_whole', units, -units),
                                     ('sale_with_fraction', units + 1, -(units + 1)),
                                     ('buy_after_distribution', 0, units)):
            cases[label] = {name: settlement_case(**base, reference=value, opening=start, order=order)
                            for name, value in (('prior_cum', cum), ('pre_signal_ex', reference))}
        later_close = (regular * D('1.2')).quantize(CENTS)
        altered = settlement_case(**(base | {'regular': later_close}), reference=reference, opening=0, order=units)
        control = cases['buy_after_distribution']['pre_signal_ex']
        if (control['price_limit_usd'] != altered['price_limit_usd'] or control['filled_quantity'] != units
                or altered['filled_quantity'] != 0 or altered['within_price_limit']):
            raise ValueError(f'Не сошлась проверка будущей цены {day} {issue}')
        result[issue] = {
            'execution_session': day, 'signal_utc': signal_time.isoformat(), 'previous_cta_messages': parsed,
            'direct_parent_ex_close_usd': parsed['ex']['close_usd'] if 'ex' in parsed else None,
            'derived_parent_ex_proxy_usd': proxy, 'basis_used_usd': reference,
            'basis_grade': 'observed_parent_when_issued' if 'ex' in parsed else 'derived_child_when_issued_proxy',
            'execution_close_in_model_usd': regular, 'cases': cases,
            'future_close_mutation': {'close_usd': later_close, 'same_limit_usd': altered['price_limit_usd'],
                                      'original_fills': units, 'altered_fills': altered['filled_quantity']},
        }
    return {'inputs': [file_info(path) for path in (MARKET, RECEIPT, SETTINGS, *CHILD_CTA.values(),
                                                   HERE / 'PROTOCOL.md', Path(__file__))],
            'full_historical_summary_publication_at_signal_confirmed': False,
            'market_trade_records_verified': False, 'case_count': 12, 'events': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cta-dir', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    sources = load_json(RECEIPT)
    if args.cta_dir:
        verify_raw(args.cta_dir, sources)
    content = json.dumps(calculate(sources), ensure_ascii=False, indent=2, default=str) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Сверка ценовой базы заявок разошлась с квитанцией\n')
    else:
        print('Ценовая база и отдельные права двух отделений совпали')


if __name__ == '__main__':
    main()
