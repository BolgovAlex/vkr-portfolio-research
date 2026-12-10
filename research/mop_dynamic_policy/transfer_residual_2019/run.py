"""Check dated post-distribution marks and ordinary PVH cash on the 2019 tape."""

import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from integration import corporate_events_i1 as ledger
from research.mop_dynamic_policy.transfer_data_repairs_2019 import run as previous
from research.mop_dynamic_policy.transfer_inputs_2019 import run as readiness
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASE = previous.HERE / 'result.json'
PRICE_EVIDENCE = HERE / 'post_ex_prices.json'
CASH_EVIDENCE = HERE / 'pvh_sources.json'
PVH = 'CUSIP.693656100'
FIRST_EX = {
    'CUSIP.806407102': ('HSIC', '2019-02-08'),
    'CUSIP.302491303': ('FMC', '2019-03-04'),
}


def input_tape():
    previous.lock(previous.BASELINE, previous.BASELINE_SHA)
    baseline = load_json(previous.BASELINE)
    rule = load_json(readiness.checks.RULE)
    tape, windows = readiness.source_tape(readiness.FIRST, readiness.LAST, rule)
    evidence = baseline['retention_to_year_end']['wide']['matching_evidence']
    sources, _ = previous.source_rows(evidence, {row['path']: row['sha256']
                                                  for row in baseline['readiness_reference_files']})
    marks, events, _, _, _, _, _, trading, _, _ = tape
    prices, applied, rejected = previous.apply_marks(marks, trading, evidence['valuation_matches'], sources)
    amended, cash, _, _ = previous.apply_cash(events, evidence['corporate_gaps'], sources)
    accepted = load_json(BASE)
    if (applied != accepted['valuation_only_marks'] or rejected != accepted['unapplied_valuation_candidates']
            or json.loads(json.dumps(cash, default=str)) != accepted['supplemental_cash_events']):
        raise ValueError('Исходное дополнение не совпало с принятой лентой')
    return (prices, amended, *tape[2:]), windows, rule, accepted


def check_raw(directory, evidence):
    sources = {}
    for key, entry in evidence['sources'].items():
        body = (directory / entry['file']).read_bytes()
        if (len(body), sha256(body).hexdigest()) != (entry['bytes'], entry['sha256']):
            raise ValueError(f'Хеш исходного ответа {key} изменился')
        sources[key] = json.loads(body, parse_float=Decimal)
    for row in evidence['selected'] + evidence['before_ex_scale_diagnostics']:
        ticker, day, cusip = row['ticker'], row['date'], row['security_id'].removeprefix('CUSIP.')
        quote = sources[row['nasdaq_source']]['data']
        table = quote['tradesTable']
        requested = datetime.fromisoformat(day).strftime('%m/%d/%Y')
        if (quote['symbol'] != ticker or table['headers']['close'] != 'Close/Last'
                or [item for item in table['rows'] if item['date'] == requested] != [row['nasdaq_row']]):
            raise ValueError(f'Строка Nasdaq {ticker}/{day} разошлась')
        fund = sources[row['ivv_source']]
        data = fund['componentsByNameMap']['holdings']['containersByNameMap']['all']['dataPointsByNameMap']
        picks = [idx for idx, (key, symbol) in enumerate(zip(data['cusip']['value'], data['ticker']['value'], strict=True))
                 if key == cusip or symbol == ticker]
        if (len(picks) != 1 or fund['productId'] != 239726 or fund['currencyCode'] != 'USD'
                or str(data['asOfDate']['value']) != day.replace('-', '') or data['unitPrice']['label'] != 'Price'):
            raise ValueError(f'Неверная дата или состав IVV {day}')
        i, = picks
        holding = {field: data[field]['value'][i] for field in
                   ('cusip', 'ticker', 'currencyCode', 'assetClass', 'unitPrice', 'unitsHeld', 'localFxRate', 'isin')}
        if (holding['cusip'] != cusip or holding['ticker'] != ticker or holding['currencyCode'] != 'USD'
                or holding['assetClass'] != 'Equity' or holding['isin'][2:-1] != cusip
                or holding['unitPrice'] != Decimal(row['ivv_unit_price_usd'])
                or holding['unitsHeld'] <= 0 or holding['localFxRate'] != 1):
            raise ValueError(f'Строка IVV {ticker}/{day} разошлась')


def add_prices(marks, trading, baseline, evidence):
    expected = {(row['date'], row['security_id']) for row in baseline['residual_prices']
                if row['security_id'] in FIRST_EX and row['reason'] == 'unresolved_price_basis'}
    candidates, source_rows = [], {}
    for row in evidence['selected']:
        day, key = row['date'], row['security_id']
        ticker, ex = FIRST_EX[key]
        quote = row['nasdaq_row']
        cash_price = Decimal(quote['close'].removeprefix('$').replace(',', ''))
        if (ticker != row['ticker'] or day < ex or row['ivv_as_of_date'] != day
                or datetime.strptime(quote['date'], '%m/%d/%Y').date().isoformat() != day
                or cash_price <= 0 or int(quote['volume'].replace(',', '')) <= 0
                or cash_price != Decimal(row['nasdaq_close_usd'])
                or cash_price != Decimal(row['ivv_unit_price_usd'])
                or Decimal(row['nasdaq_minus_ivv_usd']) != 0):
            raise ValueError(f'Не прошла сверка цены {day}/{key}')
        nasdaq, ivv = (evidence['sources'][row[name]]['url'] for name in ('nasdaq_source', 'ivv_source'))
        refs = []
        for url in (nasdaq, ivv):
            refs.append({'reference': url, 'valuation_close_usd': str(cash_price)})
            source_rows.setdefault(url, {})[day, key] = {
                'scope': 'valuation_only', 'execution_allowed': 'false', 'nominal_close_usd': str(cash_price),
            }
        candidates.append({'date': day, 'security_id': key, 'agreed_price': True,
                           'valuation_only_candidates': refs})
    keys = {(row['date'], row['security_id']) for row in candidates}
    if len(candidates) != 57 or keys != expected:
        raise ValueError('Состав остаточных цен изменился')
    for row in evidence['before_ex_scale_diagnostics']:
        if (row['date'] >= FIRST_EX[row['security_id']][1]
                or Decimal(row['nasdaq_close_usd']) == Decimal(row['ivv_unit_price_usd'])):
            raise ValueError('Перестал выполняться контроль шкалы до выделения')
    amended, applied, rejected = previous.apply_marks(marks, trading, candidates, source_rows)
    if len(applied) != len(candidates) or rejected:
        raise ValueError('Принятая цена пропущена или затронула торговый ключ')
    return amended, applied


def payment_check(ex, pay, amount, evidence_url):
    instrument = ledger.Instrument(PVH, 'PVH')
    start = ledger.Moment(ex - timedelta(days=1), ledger.Phase.CLOSE)
    book = ledger.Ledger([instrument], cash=Decimal(1000), positions={PVH: Decimal(100)},
                         as_of=start, data_mode=ledger.DataMode.SYNTHETIC)
    when = ledger.Moment(ex, ledger.Phase.BEFORE_OPEN)
    proof = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, evidence_url, when)
    book.apply(ledger.DividendEntitlement(event_id='ex', when=when, evidence=proof,
                                         instrument_id=PVH, amount_per_nominal_share=amount,
                                         pay_date=pay, claim_id='cash', ex_date=ex))
    claim = book.state.receivables['cash'].amount
    before = book.state.cash
    if (claim, before) != (Decimal('3.75'), Decimal(1000)):
        raise ValueError('Дивиденд или начальный остаток признан неверно')
    moment = ledger.Moment(pay, ledger.Phase.PAYMENT)
    book.apply(ledger.PayClaim(event_id='payment', when=moment, evidence=proof, claim_id='cash'))
    if book.state.receivables or book.state.cash != before + claim or book.state.positions[PVH] != 100:
        raise ValueError('Выплата или сохранение количества не сошлись')
    return {'shares': 100, 'entitlement_usd': claim, 'cash_on_ex_usd': before, 'cash_after_payment_usd': book.state.cash}


def add_cash(events, days, baseline, evidence):
    tables = evidence['date_sources']
    left, right = (item['rows'] for item in tables.values())
    issuer = evidence['issuer_confirmation']
    negative = evidence['issuer_negative_control']
    if left != right or len(left) != 5:
        raise ValueError('Календари поставщиков не совпали')
    diagnostic = left[-1]
    if (diagnostic[0][:4] != '2020' or diagnostic[1] == negative['record_date']
            or diagnostic[2] != negative['pay_date'] or date.fromisoformat(diagnostic[1]).weekday() != 6):
        raise ValueError('Отрицательный контроль PVH 2020 изменился')
    expected = {(item[0], item[1]) for item in baseline['remaining_corporate_gaps'] if item[1] == PVH}
    rows = left[:-1]
    if len(rows) != issuer['payments_count'] or {(row[0], PVH) for row in rows} != expected:
        raise ValueError('Состав кандидатов PVH изменился')
    amendments, applied = events.copy(), []
    for ex_text, record_text, pay_text, cash in rows:
        ex, record, pay = map(date.fromisoformat, (ex_text, record_text, pay_text))
        amount = Decimal(cash)
        prior_session = days[days.index(record) - 1]
        current = events[ex][PVH]
        if (prior_session != ex or not record < pay or pay not in days or ex.year != issuer['fiscal_year']
                or amount != Decimal(issuer['cash_per_share']) or not current.cash_failure or current.basis_failure
                or current.source_symbol != 'PVH' or current.split_ratio != 1 or current.event_type != 'dividends'
                or current.cash_usd != 0 or not pd.isna(current.payable_on)):
            raise ValueError(f'PVH {ex} не прошла проверку исходного события, календаря или ставки')
        source = '; '.join(tables)
        amendments[ex] = {**events[ex], PVH: current._replace(
            cash_failure=False, cash_usd=float(amount), payable_on=pd.Timestamp(pay),
            event_status='development_cash_dates_from_public_calendars',
            cash_source_grade='public_calendars_issuer_amount_only', event_evidence=source,
        )}
        applied.append({'date': ex, 'security_id': PVH, 'record_date': record, 'pay_date': pay,
                        'usd_per_share': amount, 'book': payment_check(ex, pay, amount, source)})
    return amendments, applied


def assess_counts(before, after, price_rows, cash_rows):
    supported = {
        'nominal_close': {(row[0], row[1]) for row in price_rows},
        'corporate_terms': {(str(row['date']), row['security_id']) for row in cash_rows},
    }
    output = {}
    for horizon, groups in before.items():
        output[horizon] = {}
        for group, original in groups.items():
            updated = after[horizon][group]
            if original['positions_possible'] != updated['positions_possible']:
                raise ValueError('Изменились возможные позиции')
            counts = {}
            for name, candidates in supported.items():
                old = {(str(row[0]), row[1]) for row in original['gaps'].get(name, ())}
                new = {(str(row[0]), row[1]) for row in updated['gaps'].get(name, ())}
                if new != old - candidates or (group == 'basket' and old != new):
                    raise ValueError(f'Незаявленное изменение поддержки {horizon}/{group}/{name}')
                counts[name] = [len(old), len(new)]
            output[horizon][group] = counts
    return output


def calculate(raw_dir=None):
    locked = [
        previous.lock(BASE, '15ef145abe9af4a366b4cfbebcbcac5c8c299f8da52c7145ff682bdd6f14e750'),
        previous.lock(HERE / 'PROTOCOL.md', '486d9ee1a610e8d8fc4b24ad8a432231cbd70cb479f7c3c48045173441497d24'),
        previous.lock(PRICE_EVIDENCE, 'd197e7a8be63b3f59e3380aff87369b985b5388f142620e4971b7b4c32ce77dc'),
        previous.lock(CASH_EVIDENCE, '634949bef8caa9baafa6005c50d63ef002ae2c626bfd6f9e737ad387b9f147f1'),
    ]
    tape, windows, rule, baseline = input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    features, holder = readiness.checks.read_datapoints()
    days = sorted(clocks)
    before_schedule, schedule = readiness.schedule_report(tape, windows, rule, features, holder)
    before = readiness.potential_holds(tape, days, schedule, {}, {})
    price_evidence = load_json(PRICE_EVIDENCE)
    if raw_dir is not None:
        check_raw(raw_dir, price_evidence)
    prices, price_rows = add_prices(marks, trading, baseline, price_evidence)
    updated_events, cash_rows = add_cash(events, days, baseline, load_json(CASH_EVIDENCE))
    adjusted = (prices, updated_events, *tape[2:])
    after_schedule, after_sets = readiness.schedule_report(adjusted, windows, rule, features, holder)
    if schedule != after_sets:
        raise ValueError('Изменились составы')
    for signal, original in before_schedule.items():
        for group in readiness.SUPPORTS:
            one, two = original[group], after_schedule[signal][group]
            if (one['all_conditions'] != two['all_conditions']
                    or one['potential_off_roster_sales']['all_conditions'] != two['potential_off_roster_sales']['all_conditions']):
                raise ValueError(f'{signal}/{group}: изменился торговый допуск')
    after = readiness.potential_holds(adjusted, days, schedule, {}, {})
    return {
        'inputs': locked + [file_info(Path(__file__))],
        'counts': assess_counts(before, after, price_rows, cash_rows),
        'retention_wide_gaps': after['retention_to_year_end']['wide']['gaps'],
        'valuation_only_prices': price_rows,
        'conditional_cash_events': cash_rows,
        'previous_positive_marks_preserved': int(marks[previous.MARK].map(previous.positive).sum()),
        'calendar_baskets_and_trade_keys_unchanged': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.raw_dir), indent=2, ensure_ascii=False, default=str, allow_nan=False) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Остаточный слой 2019 разошелся с квитанцией\n')
    else:
        print('Остаточные цены и денежные события 2019 совпали')


if __name__ == '__main__':
    main()
