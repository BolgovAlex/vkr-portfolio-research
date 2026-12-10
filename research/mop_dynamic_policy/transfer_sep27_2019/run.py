"""Repeat the dated ITOT confirmation of the last two successor valuations."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from research.mop_dynamic_policy.transfer_successor_2019 import run as successor
from research.mop_dynamic_policy.transfer_successor_exact_2019 import run as previous
from research.mop_dynamic_policy.transfer_wide_admission_2019 import run as wide
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASE = previous.HERE / 'result.json'
BASE_SHA = '44e667ee7d277e83d97890c3ba00fab8a770e05e6da7cde5b78104f7f1918885'
REJECTED = previous.HERE / 'reject_details.json'
REJECTED_SHA = '3878dfd5156f2ea578e613cf39b724052e8ad6553ce5a2dbe51683f1f4dde05b'
SNAPSHOT = HERE / 'itot.json'
TARGET = '2019-09-27'
ITOT_ID = 239724
ITOT = ('https://www.ishares.com/varnish-api/blk-one01-product-data/product-data/api/v2/get-product-data'
        '?appSubType=ISHARES&appType=PRODUCT_PAGE&component=holdings.all&locale=en_US&portfolioId=239724'
        '&targetSite=us-ishares&userType=individual&excludeContent=true&asOfDate=20190927')
FIELDS = ('cusip', 'isin', 'ticker', 'currencyCode', 'assetClass', 'localFxRate', 'unitsHeld', 'unitPrice')
ISINS = {'AVGO': 'US11135F1012', 'TPR': 'US8760301072'}


def extract_itot(body):
    payload = json.loads(body, parse_float=Decimal)
    data = payload['componentsByNameMap']['holdings']['containersByNameMap']['all']['dataPointsByNameMap']
    stamp = str(data['asOfDate']['value'])
    if payload['productId'] != ITOT_ID or payload['currencyCode'] != 'USD' or stamp != TARGET.replace('-', ''):
        raise ValueError('Ответ должен относиться к ITOT в USD и к нужной дате')
    rows = {}
    for ticker, (cusip, _, _) in previous.UNITS.items():
        matches = [i for i, pair in enumerate(zip(data['ticker']['value'], data['cusip']['value'], strict=True))
                   if ticker == pair[0] or cusip == pair[1]]
        if len(matches) != 1:
            raise ValueError(f'Неоднозначная строка {ticker}')
        index, = matches
        rows[ticker] = {'index_zero_based': index, **{k: str(data[k]['value'][index]) for k in FIELDS}}
    return {'url': ITOT, 'sha256': sha256(body).hexdigest(), 'bytes': len(body), 'product_id': ITOT_ID,
            'date': TARGET, 'holdings': rows}


def final_quotes(snapshot, declined, rejected):
    old_keys = {(day, key) for day, key, _, _ in declined}
    if snapshot['url'] != ITOT or snapshot['date'] != TARGET or snapshot['product_id'] != ITOT_ID:
        raise ValueError('Расходятся источник, фонд или дата')
    selected, evidence = [], []
    for info in rejected:
        ticker = info['ticker']
        cusip, factor, _ = previous.UNITS[ticker]
        key = 'CUSIP.' + cusip
        row = snapshot['holdings'][ticker]
        price = Decimal(info['nasdaq_close']) * factor
        if ((TARGET, key) not in old_keys or info['date'] != TARGET or info['canonical_cusip'] != cusip
                or row['cusip'] != cusip or row['ticker'] != ticker or row['isin'] != ISINS[ticker]
                or row['currencyCode'] != 'USD' or row['assetClass'] != 'Equity' or Decimal(row['localFxRate']) != 1
                or Decimal(row['unitsHeld']) <= 0 or Decimal(row['unitPrice']) != price or price <= 0
                or price != Decimal(info['old_conditional_close_usd'])):
            raise ValueError(f'Не прошли дата, реквизиты или цена {ticker}')
        selected.append({'date': TARGET, 'canonical_id': key, 'conditional_valuation_close_usd': str(price)})
        evidence.append({'date': TARGET, 'security_id': key, 'ticker': ticker,
                         'close_usd': str(price), 'itot_equals_nasdaq_equals_old': True})
    if {(row['date'], row['canonical_id']) for row in selected} != old_keys or len(selected) != 2:
        raise ValueError('Набор двух открытых ключей изменился')
    return selected, evidence


def calculate(raw=None):
    repairs = wide.repairs
    pinned = [repairs.lock(BASE, BASE_SHA), repairs.lock(REJECTED, REJECTED_SHA),
              repairs.lock(previous.RECONCILIATION, previous.QUOTES_SHA), file_info(SNAPSHOT),
              file_info(HERE / 'PROTOCOL.md'), file_info(Path(__file__))]
    report = load_json(BASE)
    snapshot = load_json(SNAPSHOT)
    if raw is not None and extract_itot(raw.read_bytes()) != snapshot:
        raise ValueError('Выдержка ITOT разошлась с полным ответом')
    approved = load_json(successor.HERE / 'result.json')['conditional_provenance_fallback']
    exact, residual_keys, _ = previous.verify_quotes(load_json(previous.RECONCILIATION), approved)
    if report['refused'] != residual_keys:
        raise ValueError('Множество открытых ключей расходится с принятой стадией')
    found, evidence = final_quotes(snapshot, residual_keys, load_json(REJECTED))
    tape, windows, rule, old = residual.input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    features, holder = wide.readiness.checks.read_datapoints()
    before_entries, schedule = wide.readiness.schedule_report(tape, windows, rule, features, holder)
    prices, _ = residual.add_prices(marks, trading, old, load_json(residual.PRICE_EVIDENCE))
    strict, _ = wide.apply_conditional(prices, trading, {'qualified': exact})
    filled, _ = wide.apply_conditional(strict, trading, {'qualified': found})
    adjusted = (filled, *tape[1:])
    next_entries, next_schedule = wide.readiness.schedule_report(adjusted, windows, rule, features, holder)
    wide.compare_entry(before_entries, next_entries, schedule, next_schedule, load_json(repairs.BASELINE))
    bridge = successor.IdentityBridge.read(successor.identity_receipt.MOVES)
    accepted = {(row['date'], row['canonical_id']) for row in found}
    counts = {}
    for horizon, groups in successor.held_sets(days, schedule).items():
        counts[horizon] = group_result = {}
        for group, native in groups.items():
            active = bridge.day_sets({day: native.get(day, set()) for day in days})
            start = wide.readiness.checks.mark_checks(strict, events, days, active)
            end = wide.readiness.checks.mark_checks(filled, events, days, active)
            original = wide.keys(start['gaps'].get('nominal_close', ()))
            remaining = wide.keys(end['gaps'].get('nominal_close', ()))
            if (remaining or original - accepted or (group == 'wide' and original != accepted)
                    or start['gaps'].get('corporate_terms') != end['gaps'].get('corporate_terms')
                    or start['positions_possible'] != end['positions_possible']):
                raise ValueError(f'Расходится покрытие {horizon}/{group}')
            group_result[group] = {'marks_examined': end['positions_possible'],
                                   'missing_before_after': [len(original), len(remaining)]}
    return {'inputs': pinned, 'by_horizon': counts, 'verified_marks': evidence,
            'valuation_only': True, 'trade_keys_preserved': adjusted[7] is trading}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw', type=Path)
    args = parser.parse_args()
    content = json.dumps(calculate(args.raw), ensure_ascii=False, indent=2) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Сверка оценок 27.09.2019 разошлась\n')
    else:
        print('Обе оценки совпали, ценовые пропуски закрыты')


if __name__ == '__main__':
    main()
