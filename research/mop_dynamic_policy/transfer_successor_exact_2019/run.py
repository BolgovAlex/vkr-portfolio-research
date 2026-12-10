"""Reconcile 2019 successor marks against dated holdings and archived closes."""

import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path

from research.mop_dynamic_policy.transfer_residual_2019 import run as residual
from research.mop_dynamic_policy.transfer_successor_2019 import run as successor
from research.mop_dynamic_policy.transfer_wide_admission_2019 import run as wide
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA = '70938fb123c6f103216b1e5c698b0f3641221d5fd54627148908ae86d041b13b'
RECONCILIATION = HERE / 'quotes.json'
QUOTES_SHA = 'e71e321bb4c484aa35bd618eddf08fcb7ae3983a3913fc255c5dc59e7fb5e486'
UNITS = {'AVGO': ('11135F101', Decimal(10), 'Y09827109'),
         'TPR': ('876030107', Decimal(1), '189754104')}
ACCEPTED = {'verified_matches_legacy', 'verified_differs_from_legacy'}


def verify_quotes(source, fallback):
    expected = {(row['date'], row['canonical_id']): row for row in fallback['qualified']}
    actual = {(row['date'], 'CUSIP.' + row['canonical_cusip'].removeprefix('CUSIP.')): row for row in source['rows']}
    if len(actual) != len(source['rows']) or set(actual) != set(expected) or len(expected) != 294:
        raise ValueError('Расходится полный набор целевых цен')
    accepted, refused, differences = [], [], []
    for (day, key), row in sorted(actual.items()):
        old = expected[day, key]
        ticker = row['ticker']
        cusip, multiplier, legacy_cusip = UNITS[ticker]
        if (key != 'CUSIP.' + cusip or row['legacy_cusip'].removeprefix('CUSIP.') != legacy_cusip
                or row['old_conditional_close_usd'] is None
                or Decimal(str(row['old_conditional_close_usd'])) != Decimal(old['conditional_valuation_close_usd'])):
            raise ValueError(f'Расходится ключ или прежняя оценка {day}/{ticker}')
        if row['status'] not in ACCEPTED:
            if row['status'] != 'wrong_ivv_date' or row['ivv_as_of'] == day.replace('-', ''):
                raise ValueError(f'Неверная классификация не принятого ключа {day}/{ticker}')
            refused.append([day, key, row['status'], row['ivv_as_of']])
            continue
        price = Decimal(str(row['nominal_close_usd']))
        ivv = Decimal(str(row['ivv_unitPrice']))
        tolerance_unit = Decimal('0.01')
        if (row['ivv_as_of'].replace('-', '') != day.replace('-', '') or row['nasdaq_session'] != day
                or row['ivv_cusip'] != cusip or row['ivv_ticker'] != ticker or row['ivv_currencyCode'] != 'USD'
                or row['ivv_isin'][2:-1] != cusip or row['ivv_assetClass'] != 'Equity'
                or Decimal(str(row['ivv_localFxRate'])) != 1 or Decimal(str(row['ivv_unitsHeld'])) <= 0
                or multiplier != Decimal(str(row['split_multiplier']))
                or price != Decimal(str(row['nasdaq_close'])) * multiplier or price <= 0
                or price.quantize(tolerance_unit) != ivv.quantize(tolerance_unit)):
            raise ValueError(f'Цена или идентификатор не прошли проверку {day}/{ticker}')
        for name in ('nasdaq_source', 'ivv_source'):
            info = source['sources'][row[name]]
            if not info['url'].startswith('https://') or len(info['sha256']) != 64 or info['size'] <= 0:
                raise ValueError(f'Неполная квитанция источника {day}/{ticker}')
        difference = price - Decimal(old['conditional_valuation_close_usd'])
        if (difference == 0) != (row['status'] == 'verified_matches_legacy'):
            raise ValueError(f'Неверная классификация ценового расхождения {day}/{ticker}')
        item = {'date': day, 'canonical_id': key, 'conditional_valuation_close_usd': str(price)}
        accepted.append(item)
        if difference:
            differences.append([day, key, str(difference)])
    return accepted, refused, differences


def calculate():
    protocol = wide.repairs.lock(HERE / 'PROTOCOL.md', PROTOCOL_SHA)
    successor_path = successor.HERE / 'result.json'
    previous = wide.repairs.lock(successor_path, wide.SUCCESSOR_SHA)
    receipt = load_json(successor_path)
    source_record = wide.repairs.lock(RECONCILIATION, QUOTES_SHA)
    quotes = load_json(RECONCILIATION)
    if quotes['summary']['source_receipt_sha256'] != previous['sha256']:
        raise ValueError('Снимок сверки использовал другую исходную ленту')
    accepted, refused, differences = verify_quotes(quotes, receipt['conditional_provenance_fallback'])
    tape, windows, rule, baseline = residual.input_tape()
    marks, events, _, clocks, _, _, _, trading, _, _ = tape
    days = sorted(clocks)
    features, holder = wide.readiness.checks.read_datapoints()
    before_entries, before_scope = wide.readiness.schedule_report(tape, windows, rule, features, holder)
    prices, _ = residual.add_prices(marks, trading, baseline, load_json(residual.PRICE_EVIDENCE))
    checked, _ = wide.apply_conditional(prices, trading, {'qualified': accepted})
    adjusted = checked, events, *tape[2:]
    after_entries, after_scope = wide.readiness.schedule_report(adjusted, windows, rule, features, holder)
    wide.compare_entry(before_entries, after_entries, before_scope, after_scope, load_json(wide.repairs.BASELINE))
    bridge = successor.IdentityBridge.read(successor.identity_receipt.MOVES)
    removed = {(row['date'], row['canonical_id']) for row in accepted}
    result = {}
    for horizon, groups in successor.held_sets(days, before_scope).items():
        result[horizon] = {}
        for group, native in groups.items():
            active = bridge.day_sets({day: native.get(day, set()) for day in days})
            before = wide.readiness.checks.mark_checks(prices, events, days, active)
            after = wide.readiness.checks.mark_checks(checked, events, days, active)
            old_gaps = wide.keys(before['gaps'].get('nominal_close', ()))
            new_gaps = wide.keys(after['gaps'].get('nominal_close', ()))
            expected = {(row['date'], row['new_id']) for row in
                        receipt['counts'][horizon][group]['newly_visible_successor_price_gaps']}
            if (old_gaps != expected or new_gaps != old_gaps - removed
                    or before['gaps'].get('corporate_terms') != after['gaps'].get('corporate_terms')):
                raise ValueError(f'Не совпали точные ключи поддержки {horizon}/{group}')
            result[horizon][group] = {'missing_marks_before': len(old_gaps), 'missing_marks_after': len(new_gaps),
                                      'valuation_keys_examined': after['positions_possible']}
    return {
        'inputs': [protocol, previous, source_record, file_info(Path(__file__))],
        'valuation_counts': result,
        'verified_by_cusip': dict(Counter(item['canonical_id'] for item in accepted)),
        'refused': refused, 'difference_vs_old_marks': differences,
        'source_confirmations_used_for_valuation_only': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(calculate(), ensure_ascii=False, indent=2) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Точные оценки преемников разошлись с квитанцией\n')
    else:
        print('Цены по действующим CUSIP совпали с квитанцией')


if __name__ == '__main__':
    main()
