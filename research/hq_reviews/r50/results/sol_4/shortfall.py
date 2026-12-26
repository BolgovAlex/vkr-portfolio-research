"""Разложение затрат от сигнальной отметки до условного исполнения"""

from collections import defaultdict

from .inputs import COMMISSION_MICRO_PER_CENT, MICRO_PER_CENT, MODELS, PERIODS, SCOPE


SHORTFALL_FIELDS = ('model', 'signal', 'execution', 'step', 'security_id', 'side', 'signed_qty', 'mark_cents',
                    'price_cents', 'limit_cents', 'signal_notional_micro', 'execution_notional_micro',
                    'limit_notional_micro', 'buy_limit_reserve_micro', 'price_move_cost_cents', 'price_move_micro',
                    'commission_micro', 'total_shortfall_micro', 'scope')
GROUP_AMOUNTS = ('signal_notional_micro', 'execution_notional_micro', 'buy_limit_reserve_micro',
                 'price_move_micro', 'commission_micro', 'total_shortfall_micro')
SUMMARY_FIELDS = ('period', 'model', 'side', 'fills', 'executed_shares', 'favorable_fills', 'adverse_fills', 'flat_fills',
                  'favorable_move_micro', 'adverse_move_micro', *GROUP_AMOUNTS, 'scope')
ISSUE_FIELDS = (*SUMMARY_FIELDS[:3], 'security_id', *SUMMARY_FIELDS[3:])


def measure_trade(trade):
    quantity = trade['signed_qty']
    size = abs(quantity)
    direction = 1 if quantity > 0 else -1
    signal, execution, limit = trade['mark_cents'], trade['price_cents'], trade['limit_cents']
    cost_cents = direction * (execution - signal)
    price_move = size * cost_cents * MICRO_PER_CENT
    return {
        **{field: trade[field] for field in ('model', 'signal', 'execution', 'step', 'security_id', 'signed_qty',
                                             'mark_cents', 'price_cents', 'limit_cents', 'commission_micro')},
        'side': 'BUY' if direction > 0 else 'SELL', 'scope': SCOPE,
        'signal_notional_micro': size * signal * MICRO_PER_CENT,
        'execution_notional_micro': size * execution * MICRO_PER_CENT,
        'limit_notional_micro': size * limit * MICRO_PER_CENT,
        'buy_limit_reserve_micro': size * limit * (MICRO_PER_CENT + COMMISSION_MICRO_PER_CENT) if direction > 0 else 0,
        'price_move_cost_cents': cost_cents, 'price_move_micro': price_move,
        'total_shortfall_micro': price_move + trade['commission_micro'],
    }


def summarize_group(rows):
    moves = [row['price_move_micro'] for row in rows]
    return {
        'fills': len(rows), 'executed_shares': sum(abs(row['signed_qty']) for row in rows),
        'favorable_fills': sum(value < 0 for value in moves), 'adverse_fills': sum(value > 0 for value in moves),
        'flat_fills': sum(value == 0 for value in moves),
        'favorable_move_micro': sum(value for value in moves if value < 0),
        'adverse_move_micro': sum(value for value in moves if value > 0),
        **{field: sum(row[field] for row in rows) for field in GROUP_AMOUNTS}, 'scope': SCOPE,
    }


def shortfall_summaries(shortfalls):
    books = []
    issues = []
    for period, (first, last) in PERIODS.items():
        by_book = defaultdict(list)
        by_issue = defaultdict(list)
        for row in shortfalls:
            if first < row['step'] <= last:
                model, side, sid = row['model'], row['side'], row['security_id']
                by_book[(model, 'ALL')].append(row)
                by_book[(model, side)].append(row)
                by_issue[(model, side, sid)].append(row)
        for model in MODELS:
            for side in ('ALL', 'BUY', 'SELL'):
                books.append({'period': period, 'model': model, 'side': side, **summarize_group(by_book[(model, side)])})
        for (model, side, sid), rows in sorted(by_issue.items()):
            issues.append({'period': period, 'model': model, 'side': side, 'security_id': sid, **summarize_group(rows)})
    return {'shortfall_summary.csv': (SUMMARY_FIELDS, books), 'shortfall_by_issue.csv': (ISSUE_FIELDS, issues)}
