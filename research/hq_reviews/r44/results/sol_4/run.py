"""Условные объемы и комиссии для пяти наборов искусственных цен"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source import (BASE, CASES, K_FIELDS, MODELS, SCOPE, SIGNAL, index_synthetic, read_inputs,
                    require, validate_conditions, validate_orders, validate_preflight)


FILLS_FIELDS = (*K_FIELDS, 'case', 'security_id', 'close_cents', 'filled_signed', 'gross_usd', 'fee_usd', 'scope')
SUMMARY_FIELDS = (*K_FIELDS, 'case', 'fill_count', 'refusal_count', 'buy_fill_count', 'sell_fill_count',
                  'buy_gross_usd', 'sell_gross_usd', 'gross_usd', 'fee_usd', 'scope', 'submission', 'actual_execution')
CONTEXT = {
    'base_commit': BASE, 'signal': SIGNAL, 'scope': SCOPE, 'fee_bps': 3,
    'real_price_reads': 0, 'strict_price_reads': 0, 'actual_price': 'UNKNOWN', 'actual_depth': 'UNKNOWN',
    'actual_execution': 'UNKNOWN', 'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
    'FE': 'STOP', 'submission': 'STOP', 'trading': 'STOP', 'transition_2020_03_02': 'STOP',
    'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT', 'third_decision_budget': 'EXHAUSTED',
    'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN',
}


def fee_usd(gross_cents):
    # 3 б.п. от каждого цента равны 3 миллионным долям USD
    whole, fractional = divmod(3 * gross_cents, 1_000_000)
    return f'{whole}.{fractional:06d}'


def conditional_fill(side, quantity, limit, close, pricing):
    """Вернуть знаковое исполнение и абсолютный оборот в центах"""
    if type(quantity) is not int or quantity <= 0:
        raise ValueError('order quantity must be a positive integer')
    pricing.require_positive_cents(close)
    band = pricing.common_band([(side, limit)])
    if band.evaluate(close) == 'PASS':
        return (quantity if side == 'BUY' else -quantity), quantity * close
    return 0, 0


def evaluate(preflight, prices, conditions, synthetic, pricing):
    """Чистый расчет на переданных тестовых таблицах, без записей счета"""
    books = validate_preflight(preflight)
    terms = validate_conditions(conditions, pricing)
    orders = validate_orders(prices, books, terms)
    closes = index_synthetic(synthetic, terms)
    fills, summary = [], []
    for model in MODELS:
        version = books[model]
        for case in CASES:
            buy_count = sell_count = buy_gross = sell_gross = 0
            for sid, side, quantity, limit in orders[model]:
                close = closes[case, sid]
                signed, gross = conditional_fill(side, quantity, limit, close, pricing)
                if signed > 0:
                    buy_count += 1
                    buy_gross += gross
                elif signed < 0:
                    sell_count += 1
                    sell_gross += gross
                fills.append({**version, 'case': case, 'security_id': sid, 'close_cents': str(close),
                              'filled_signed': str(signed), 'gross_usd': pricing.usd(gross),
                              'fee_usd': fee_usd(gross), 'scope': SCOPE})
            fill_count = buy_count + sell_count
            gross = buy_gross + sell_gross
            summary.append({**version, 'case': case, 'fill_count': str(fill_count), 'refusal_count': str(len(orders[model]) - fill_count),
                            'buy_fill_count': str(buy_count), 'sell_fill_count': str(sell_count), 'buy_gross_usd': pricing.usd(buy_gross),
                            'sell_gross_usd': pricing.usd(sell_gross), 'gross_usd': pricing.usd(gross), 'fee_usd': fee_usd(gross),
                            'scope': SCOPE, 'submission': 'STOP', 'actual_execution': 'UNKNOWN'})
    return fills, summary


def write_csv(path, rows, columns):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(output, values):
    (output / 'status.json').write_text(json.dumps({**CONTEXT, **values}, ensure_ascii=False,
                                                  indent=2, sort_keys=True) + '\n', encoding='utf-8')


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        inputs, pricing, hashes = read_inputs(root)
        fills, summary = evaluate(**inputs, pricing=pricing)
        require(len(fills) == 205 and len(summary) == 15, 'incomplete conditional outcome coverage')
    except ValueError as error:
        write_status(output, {'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {})})
        return 2
    write_csv(output / 'fills.csv', fills, FILLS_FIELDS)
    write_csv(output / 'summary.csv', summary, SUMMARY_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': value} for path, value in sorted(hashes.items())],
              ('path', 'sha256'))
    count = sum(int(r['fill_count']) for r in summary)
    write_status(output, {'status': 'OK', 'synthetic_price_rows': len(inputs['synthetic']), 'orders': len(inputs['prices']),
                          'case_rows': len(summary), 'fill_rows': len(fills), 'conditional_fills': count,
                          'conditional_refusals': len(fills) - count})
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
