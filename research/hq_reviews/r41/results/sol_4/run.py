"""Изолированное проскальзывание для закрепленного решения 28 февраля"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shock import first_failure, usd
from source import BASE, MODELS, SIGNAL, Stop, read_inputs


SHOCK_FIELDS = ('model', 'security_id', 'trade_side', 'quantity', 'unit_loss_usd', 'cap_usd', 'max_loss_usd',
                'first_fail_shares', 'last_pass_loss_usd', 'first_fail_loss_usd')
SUMMARY_FIELDS = ('model', 'signal', 'side', 'order_count', 'reachable_fail_count', 'unreachable_fail_count',
                  'book_turnover_usd', 'cap_usd', 'max_single_loss_usd', 'max_loss_security_id',
                  'all_at_limit_loss_usd', 'actual_depth', 'actual_execution')
CONTEXT = {
    'base_commit': BASE, 'signal': SIGNAL, 'scope': 'CONDITIONAL', 'decision': 'R39_FIXED_28FEB',
    'fee_bps': 3, 'loss_cap_bps': 10, 'cap_basis': 'FULL_BOOK_MARK_TURNOVER',
    'loss_reference': 'ALL_AT_MARK_INCLUDING_FEE', 'equality': 'PASS',
    'actual_depth': 'UNKNOWN', 'actual_first_price': 'UNKNOWN', 'actual_execution': 'UNKNOWN',
    'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
    'FE': 'STOP', 'submission': 'STOP', 'trading': 'STOP', 'transition_2020_03_02': 'STOP',
    'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT', 'third_decision_budget': 'EXHAUSTED',
    'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN',
}
UNREACHABLE = 'UNREACHABLE'


def evaluate(orders, books):
    shocks, by_book = [], {model: [] for model in MODELS}
    for (model, _, security_id), order in sorted(orders.items(), key=lambda item: (MODELS.index(item[0][0]), item[0][2])):
        quantity, unit, cap = order['quantity'], order['unit_loss'], books[model]['cap']
        result = first_failure(quantity, unit, cap)
        by_book[model].append((order, result))
        shocks.append(dict(model=model, security_id=security_id, trade_side=order['side'], quantity=quantity,
                           unit_loss_usd=usd(unit), cap_usd=usd(cap), max_loss_usd=usd(result.max_loss),
                           first_fail_shares=UNREACHABLE if result.first_fail_shares is None else result.first_fail_shares,
                           last_pass_loss_usd=usd(result.last_pass_loss),
                           first_fail_loss_usd=UNREACHABLE if result.first_fail_loss is None else usd(result.first_fail_loss)))
    summary = []
    for model in MODELS:
        book = books[model]
        for side in ('BUY', 'SELL', 'ALL'):
            group = [(r, x) for r, x in by_book[model] if side == 'ALL' or r['side'] == side]
            reachable = sum(x.first_fail_shares is not None for _, x in group)
            maximum = max((x.max_loss for _, x in group), default=None)
            ties = [r['security_id'] for r, x in group if x.max_loss == maximum]
            summary.append(dict(model=model, signal=SIGNAL, side=side, order_count=len(group),
                                reachable_fail_count=reachable, unreachable_fail_count=len(group) - reachable,
                                book_turnover_usd=usd(book['turnover']), cap_usd=usd(book['cap']),
                                max_single_loss_usd='NOT_APPLICABLE' if maximum is None else usd(maximum),
                                max_loss_security_id='|'.join(ties) if ties else 'NOT_APPLICABLE',
                                all_at_limit_loss_usd=usd(sum(x.max_loss for _, x in group)),
                                actual_depth='UNKNOWN', actual_execution='UNKNOWN'))
    return shocks, summary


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
        orders, books, info, hashes = read_inputs(root)
        shocks, summary = evaluate(orders, books)
    except (Stop, ValueError) as error:
        write_status(output, {'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {})})
        return 2
    write_csv(output / 'shocks.csv', shocks, SHOCK_FIELDS)
    write_csv(output / 'summary.csv', summary, SUMMARY_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': value} for path, value in sorted(hashes.items())],
              ('path', 'sha256'))
    write_status(output, {**info, 'status': 'OK', 'shock_rows': len(shocks), 'summary_rows': len(summary),
                          'single_row_failure_reachable': sum(r['first_fail_shares'] != UNREACHABLE for r in shocks),
                          'single_row_failure_unreachable': sum(r['first_fail_shares'] == UNREACHABLE for r in shocks)})
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
