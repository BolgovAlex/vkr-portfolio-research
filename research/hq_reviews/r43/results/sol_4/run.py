"""Передача лимитов Sol 2 и перечень требуемых цен"""

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pricing import common_band, usd
from source import BASE, K_FIELDS, MODELS, SIGNAL, read_inputs, require


PRICES_FIELDS = (*K_FIELDS, 'security_id', 'trade_side', 'quantity', 'mark_usd', 'limit_usd', 'actual_depth', 'actual_execution')
REQUIREMENT_FIELDS = ('security_id', 'signal', 'dependent_books', 'buy_books', 'sell_books', 'min_price_cents', 'max_price_cents',
                      'joint_condition', 'common_price_set', 'next_price_cents', 'price_check', 'actual_depth', 'actual_execution')
CONTEXT = {
    'base_commit': BASE, 'signal': SIGNAL, 'scope': 'CONDITIONAL', 'decision': 'R39_FIXED_28FEB',
    'price_basis': 'ONE_POSITIVE_INTEGER_CENT_PRICE_PER_SECURITY', 'price_reads': 0,
    'next_price': 'UNKNOWN', 'actual_execution': 'UNKNOWN', 'actual_depth': 'UNKNOWN',
    'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
    'FE': 'STOP', 'submission': 'STOP', 'trading': 'STOP', 'transition_2020_03_02': 'STOP',
    'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT', 'third_decision_budget': 'EXHAUSTED',
    'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN',
}


def describe(band):
    if band.empty:
        return 'EMPTY'
    if band.lower is None:
        return f'P<={band.upper}'
    if band.upper is None:
        return f'P>={band.lower}'
    return f'{band.lower}<=P<={band.upper}'


def evaluate(orders):
    prices, by_issue = [], defaultdict(list)
    for key in sorted(orders, key=lambda k: (MODELS.index(k[0]), k[1], k[2])):
        row = orders[key]
        prices.append({**{k: row[k] for k in K_FIELDS}, 'security_id': row['security_id'], 'trade_side': row['trade_side'],
                       'quantity': str(row['quantity']), 'mark_usd': usd(row['mark_cents']), 'limit_usd': usd(row['limit_cents']),
                       'actual_depth': 'UNKNOWN', 'actual_execution': 'UNKNOWN'})
        by_issue[row['security_id']].append(row)
    quotes = []
    for sid, rows in sorted(by_issue.items()):
        band = common_band((r['trade_side'], r['limit_cents']) for r in rows)
        buys = [r['model'] for r in rows if r['trade_side'] == 'BUY']
        sells = [r['model'] for r in rows if r['trade_side'] == 'SELL']
        quotes.append({'security_id': sid, 'signal': rows[0]['signal'], 'dependent_books': '|'.join(r['model'] for r in rows),
                       'buy_books': '|'.join(buys) or 'NOT_APPLICABLE', 'sell_books': '|'.join(sells) or 'NOT_APPLICABLE',
                       'min_price_cents': band.lower if band.lower is not None else 'NOT_APPLICABLE',
                       'max_price_cents': band.upper if band.upper is not None else 'NOT_APPLICABLE',
                       'joint_condition': describe(band), 'common_price_set': 'EMPTY' if band.empty else 'NONEMPTY',
                       'next_price_cents': 'UNKNOWN', 'price_check': band.evaluate(None),
                       'actual_depth': 'UNKNOWN', 'actual_execution': 'UNKNOWN'})
    return prices, quotes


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
        orders, counts, hashes = read_inputs(root)
        prices, quotes = evaluate(orders)
        require(len(prices) == 41 and len(quotes) == 19, 'incomplete price conditions')
    except ValueError as error:
        write_status(output, {'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {})})
        return 2
    write_csv(output / 'prices.csv', prices, PRICES_FIELDS)
    write_csv(output / 'quote_requirements.csv', quotes, REQUIREMENT_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': value} for path, value in sorted(hashes.items())],
              ('path', 'sha256'))
    write_status(output, {**counts, 'status': 'OK', 'price_rows': len(prices), 'distinct_required_quotes': len(quotes),
                          'buy_only_issues': sum(r['sell_books'] == 'NOT_APPLICABLE' for r in quotes),
                          'sell_only_issues': sum(r['buy_books'] == 'NOT_APPLICABLE' for r in quotes),
                          'mixed_side_issues': sum(r['buy_books'] != 'NOT_APPLICABLE' and r['sell_books'] != 'NOT_APPLICABLE' for r in quotes),
                          'empty_joint_conditions': sum(r['common_price_set'] == 'EMPTY' for r in quotes)})
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
