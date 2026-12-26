"""Три правила фиксации цены для одной конечной оценки"""

from .trade_math import MICRO_PER_CENT, MODELS, fill_at


FINAL_TICK = 19
FIX_0 = 'FIX_0'
AS_OF_T = 'AS_OF_T'
LATEST_19 = 'LATEST_19'
LOCK_FIELDS = (
    'tick', 'model', 'method', 'rule', 'price_tick', 'valuation_tick',
    'turnover_micro', 'buy_fills', 'buy_refusals', 'sales_fills', 'sales_refusals',
    'required_exits_executed', 'required_exits_refused',
    'sales_net_micro', 'foregone_sales_net_micro', 'buy_debit_micro',
    'released_buy_reserve_micro', 'fee_micro', 'cost_vs_initial_mark_micro',
    'equity_micro', 'trade_flow_delta_vs_fix0_micro',
    'equity_delta_vs_fix0_micro', 'value_delta_vs_fix0_micro', 'scope',
)


def _with_fixed_price(rows, trade_quotes, initial_quotes, valuation_quotes, cash):
    values = dict(
        turnover_micro=0, buy_fills=0, buy_refusals=0, sales_fills=0, sales_refusals=0,
        required_exits_executed=0, required_exits_refused=0, sales_net_micro=0,
        buy_debit_micro=0, fee_micro=0, cost_vs_initial_mark_micro=0, equity_micro=0,
    )
    reserve = 0
    for row in rows:
        security_id = row['security_id']
        change = row['change']
        quantity = row['held']
        if change:
            quote = trade_quotes[security_id]
            deal = fill_at(row, quote)
            filled = deal['signed_qty']
            quantity += filled
            reserve += deal['reserve_micro']
            values['turnover_micro'] += deal['gross_micro']
            values['buy_debit_micro'] += deal['buy_debit_micro']
            values['sales_net_micro'] += deal['sales_net_micro']
            values['fee_micro'] += deal['fee_micro']
            values['cost_vs_initial_mark_micro'] += deal['fee_micro'] + (
                filled * (quote - initial_quotes[security_id]) * MICRO_PER_CENT
            )
            if change > 0:
                field = 'buy_fills' if filled else 'buy_refusals'
            else:
                field = 'sales_fills' if filled else 'sales_refusals'
            values[field] += 1
        if row['required_exit']:
            field = 'required_exits_executed' if quantity == 0 else 'required_exits_refused'
            values[field] += 1
        if quantity:
            values['equity_micro'] += quantity * valuation_quotes[security_id] * MICRO_PER_CENT

    if reserve != cash['reserve_micro']:
        raise ValueError(f'Резерв покупок по заявкам {reserve} расходится с входом {cash["reserve_micro"]}')
    if values['buy_debit_micro'] > reserve or reserve > cash['cash_micro']:
        raise ValueError('Касса и резерв не покрывают покупки по правилам R54')
    values['released_buy_reserve_micro'] = reserve - values['buy_debit_micro']
    return values


def _compared_to_fix0(values, baseline):
    foregone_sales = baseline['sales_net_micro'] - values['sales_net_micro']
    flow_change = baseline['buy_debit_micro'] - values['buy_debit_micro'] - foregone_sales
    equity_change = values['equity_micro'] - baseline['equity_micro']
    return dict(
        foregone_sales_net_micro=foregone_sales,
        trade_flow_delta_vs_fix0_micro=flow_change,
        equity_delta_vs_fix0_micro=equity_change,
        value_delta_vs_fix0_micro=flow_change + equity_change,
    )


def analyze_locks(packets, cash_by_model, prices_by_tick):
    """Сравнить фиксацию цены при неизменной переоценке на тике 19"""
    initial = prices_by_tick[0]
    valuation = prices_by_tick[FINAL_TICK]
    by_book = {model: [row for row in packets if row['model'] == model] for model in MODELS}
    snapshots = {
        (tick, model): _with_fixed_price(by_book[model], prices_by_tick[tick],
                                        initial, valuation, cash_by_model[model])
        for tick in range(FINAL_TICK + 1)
        for model in MODELS
    }

    result = []
    for tick in range(FINAL_TICK + 1):
        for model in MODELS:
            baseline = snapshots[0, model]
            rules = ((FIX_0, 0), (AS_OF_T, tick), (LATEST_19, FINAL_TICK))
            for rule, price_tick in rules:
                values = snapshots[price_tick, model]
                result.append(dict(
                    tick=tick, model=model, method='LOCKED' if rule == FIX_0 else 'RESTATED',
                    rule=rule, price_tick=price_tick, valuation_tick=FINAL_TICK,
                    **values, **_compared_to_fix0(values, baseline), scope='SYNTHETIC_ONLY',
                ))
    return {'price_locks.csv': (LOCK_FIELDS, result)}
