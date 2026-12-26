"""Журнал исполнения, переоценки и преждевременной подстановки редакции"""

from .trade_math import fill_at


SCOPE = 'SYNTHETIC_ONLY'
MODELS = ('H', 'B', 'M')
MONEY_PER_CENT = 10_000
JOURNAL_FIELDS = ('tick', 'model', 'security_id', 'method', 'held', 'requested_qty', 'limit_cents', 'required_exit',
                  'execution_quote_cents', 'trade_cents', 'valuation_cents', 'signed_qty', 'held_after', 'gross_micro',
                  'fee_micro', 'buy_debit_micro', 'sales_net_micro', 'trade_flow_micro', 'reason', 'scope')
MONEY_DELTAS = ('gross_delta_micro', 'signed_nominal_delta_micro', 'fee_delta_micro', 'trade_flow_delta_micro',
                'quantity_value_delta_micro')
REVISION_FIELDS = ('tick', 'model', 'security_id', 'valuation_cents', 'quote_changed_this_tick', 'locked_filled_qty',
                   'restated_filled_qty', 'quantity_delta', *MONEY_DELTAS, 'value_delta_micro', 'scope')
LOOKAHEAD_FIELDS = ('tick', 'model', 'future_prices_global', 'future_prices_in_book', 'future_orders', 'changed_fills',
                    *MONEY_DELTAS, 'premature_revaluation_micro', 'value_delta_micro', 'scope')


def _fill_deltas(order, before, after, valuation_cents):
    quantity_delta = after['signed_qty'] - before['signed_qty']
    gross_delta = after['gross_micro'] - before['gross_micro']
    fee_delta = after['fee_micro'] - before['fee_micro']
    signed_nominal_delta = -gross_delta if order['change'] > 0 else gross_delta
    quantity_value_delta = quantity_delta * valuation_cents * MONEY_PER_CENT
    return {'gross_delta_micro': gross_delta, 'signed_nominal_delta_micro': signed_nominal_delta,
            'fee_delta_micro': fee_delta, 'trade_flow_delta_micro': signed_nominal_delta - fee_delta,
            'quantity_value_delta_micro': quantity_value_delta}


def _journal_line(tick, order, method, execution_quote, valuation, fill):
    return {
        'tick': tick, 'model': order['model'], 'security_id': order['security_id'], 'method': method,
        'held': order['held'], 'requested_qty': order['change'], 'limit_cents': order['limit_cents'],
        'required_exit': 'YES' if order['required_exit'] else 'NO',
        'execution_quote_cents': execution_quote, 'trade_cents': fill['trade_cents'], 'valuation_cents': valuation,
        'signed_qty': fill['signed_qty'], 'held_after': order['held'] + fill['signed_qty'],
        'gross_micro': fill['gross_micro'], 'fee_micro': fill['fee_micro'], 'buy_debit_micro': fill['buy_debit_micro'],
        'sales_net_micro': fill['sales_net_micro'], 'trade_flow_micro': fill['trade_flow_micro'],
        'reason': fill['reason'], 'scope': SCOPE,
    }


def analyze_journal(packets, prices_by_tick):
    """Сравнить RESTATED с LOCKED и подстановку последней цены с RESTATED на заданном тике"""
    ticks = sorted(prices_by_tick)
    initial = prices_by_tick[0]
    final = prices_by_tick[ticks[-1]]
    by_model = {model: sorted((row for row in packets if row['model'] == model), key=lambda row: row['security_id'])
                for model in MODELS}
    locked = {(model, row['security_id']): fill_at(row, initial[row['security_id']])
              for model, rows in by_model.items() for row in rows if row['change']}
    latest = {(model, row['security_id']): fill_at(row, final[row['security_id']])
              for model, rows in by_model.items() for row in rows if row['change']}

    journal, revisions, lookahead = [], [], []
    previous = initial
    for tick in ticks:
        current = prices_by_tick[tick]
        future = {sid for sid, cents in final.items() if current[sid] != cents}
        for model, rows in by_model.items():
            money = dict.fromkeys(MONEY_DELTAS, 0)
            future_prices_in_book = future_orders = changed_fills = revaluation = 0
            for row in rows:
                sid = row['security_id']
                if row['held'] or row['change']:
                    future_prices_in_book += int(sid in future)
                held_after = row['held']
                if row['change']:
                    key = (model, sid)
                    fixed = locked[key]
                    available = fill_at(row, current[sid])
                    leaked = latest[key]
                    held_after += available['signed_qty']
                    journal.append(_journal_line(tick, row, 'LOCKED', initial[sid], current[sid], fixed))
                    journal.append(_journal_line(tick, row, 'RESTATED', current[sid], current[sid], available))
                    revision = _fill_deltas(row, fixed, available, current[sid])
                    revisions.append({
                        'tick': tick, 'model': model, 'security_id': sid, 'valuation_cents': current[sid],
                        'quote_changed_this_tick': int(current[sid] != previous[sid]),
                        'locked_filled_qty': fixed['signed_qty'], 'restated_filled_qty': available['signed_qty'],
                        'quantity_delta': available['signed_qty'] - fixed['signed_qty'], **revision,
                        'value_delta_micro': revision['trade_flow_delta_micro'] + revision['quantity_value_delta_micro'],
                        'scope': SCOPE,
                    })
                    future_orders += int(sid in future)
                    changed_fills += int(available['signed_qty'] != leaked['signed_qty'])
                    deltas = _fill_deltas(row, available, leaked, final[sid])
                    for field in MONEY_DELTAS:
                        money[field] += deltas[field]
                if held_after:
                    revaluation += held_after * (final[sid] - current[sid]) * MONEY_PER_CENT
            lookahead.append({
                'tick': tick, 'model': model, 'future_prices_global': len(future),
                'future_prices_in_book': future_prices_in_book, 'future_orders': future_orders,
                'changed_fills': changed_fills, **money, 'premature_revaluation_micro': revaluation,
                'value_delta_micro': money['trade_flow_delta_micro'] + money['quantity_value_delta_micro'] + revaluation,
                'scope': SCOPE,
            })
        previous = current
    return {'journal.csv': (JOURNAL_FIELDS, journal), 'revision_effects.csv': (REVISION_FIELDS, revisions),
            'lookahead.csv': (LOOKAHEAD_FIELDS, lookahead)}
