"""Точный независимый контроль лотов и стоимости лимитных заявок"""

from decimal import Decimal
from fractions import Fraction
from math import ceil, floor


def number(value):
    return Fraction(Decimal(str(value)))


def direct_orders(target, marks, holdings, initial_nav, settled_cash, fee_bps, band):
    nav = number(initial_nav)
    cash = number(settled_cash)
    fee = number(fee_bps) / 10000
    band = number(band)
    sell, buy = [], []
    for key in sorted(target.keys() | holdings.keys()):
        mark = number(marks[key])
        target_qty = floor(nav * number(target.get(key, 0)) / mark)
        position = number(holdings.get(key, 0))
        assert position >= 0 and position.denominator == 1
        delta = target_qty - int(position)
        if delta < 0:
            limit_cents = ceil(100 * mark * (1 - band))
            sell.append((key, delta, Fraction(limit_cents, 100)))
        if delta > 0:
            limit_cents = floor(100 * mark * (1 + band))
            buy.append((key, delta, Fraction(limit_cents, 100)))
    required = sum(qty * limit * (1 + fee) for _, qty, limit in buy)
    affordable = min(Fraction(1), cash / required) if required else Fraction(1)
    scaled = [(key, floor(qty * affordable), limit) for key, qty, limit in buy]
    purchase = [(key, qty, limit) for key, qty, limit in scaled if qty]
    buy_notional = sum(qty * limit for _, qty, limit in purchase)
    assert buy_notional * (1 + fee) <= cash
    return sell + purchase, buy_notional, buy_notional * fee


def confirm(snapshot, marks, holdings, nav, cash, fee_bps, band):
    orders, value, fees = direct_orders(snapshot['target'], marks, holdings, nav, cash, fee_bps, band)
    reported = [(k,number(q),number(lim)) for k,q,lim in snapshot['orders']]
    assert orders == reported
    assert value == number(snapshot['buy_notional_at_limits_usd'])
    assert sum(q > 0 for k,q,lim in orders) == snapshot['buy_orders']
    return value, fees


# Пороги conservative по research/studies/path_allocation/protocol.json снимка a9fb83d
CONFIG_SHA = 'cbabe60e51d5c0c3e212ff793c414b45d5aa1e92e3e562f806ae982a22987c91'
GATE_SHA = 'fab41fedf2106b30d49992c5786a907cee016f8ab0e30e121d772a2afdb8a198'
FROZEN_PROTOCOL_SHA = 'b90db1ff938d784d9948e52a08b391b9466f0be61a63c2aef66484ef2c038a7c'
LIMITS = {
    'expected_shortfall': 0.10,
    'tail_drawdown_constraint_value': 0.15,
    'annualized_volatility': 0.15,
    'risky_weight': 0.80,
    'largest_weight': 0.10,
}
REQUIRED_MASKS = ('all_fills', 'no_sales', 'no_buys')
PHASES = {'design': 'submitted_design_states', 'evaluation': 'independent_candidate_before_fallback'}


def usd(value):
    return format(Decimal(value.numerator) / Decimal(value.denominator), 'f')


def states_from_orders(state, marks, orders, fee):
    initial_nav = number(state['nav'])
    initial_cash = number(state['settled_cash'])
    out = {}
    for mask in (*REQUIRED_MASKS, 'no_fills'):
        held = {key: number(value) for key, value in state['holdings'].items()}
        nav = initial_nav
        cash = initial_cash
        for key, qty, limit in orders:
            if mask == 'no_fills' or mask == 'no_buys' and qty > 0 or mask == 'no_sales' and qty < 0:
                continue
            held[key] = held.get(key, 0) + qty
            cost = fee * abs(qty) * limit
            nav += qty * (number(marks[key]) - limit) - cost
            if qty > 0:
                cash -= qty * limit + cost
        assert cash >= 0 and nav > 0 and min(held.values(), default=0) >= 0
        weights = [qty * number(marks[k]) / nav for k, qty in held.items()]
        out[mask] = (nav, cash, sum(weights), max(weights,default=0))
    return out


def risk_maxima(audit, projected, phase):
    rows = audit[PHASES[phase]]
    assert set(rows) == set(projected)
    limits = dict(LIMITS)
    if phase == 'evaluation':
        limits['var_upper_95'] = 0.10
    for mask, row in rows.items():
        nav, cash, equity, single = projected[mask]
        if phase == 'design':
            assert number(row['projected_nav_usd']) == nav
            assert number(row['projected_settled_cash_usd']) == cash
        assert abs(float(equity) - row['risky_weight']) <= 1e-12
        assert abs(float(single) - row['largest_weight']) <= 1e-12
        if mask in REQUIRED_MASKS:
            assert row['passes_fixed_target_profile']
    maximum = {}
    for metric, ceiling in limits.items():
        mask = max(REQUIRED_MASKS, key=lambda variant: rows[variant][metric])
        observed = rows[mask][metric]
        # В данном опыте все ограничения проходят даже без допуска реализации 1e-8
        assert observed <= ceiling
        maximum[metric] = {'observed': observed, 'limit': ceiling, 'slack': ceiling - observed, 'mask': mask}
    return maximum


def case_receipt(case, state):
    marks = case['valuation_marks_usd']
    holdings = state['holdings']
    cash = number(state['settled_cash'])
    nav = number(state['nav'])
    stored_account = state['settled_cash_plus_other_assets']
    equity = sum(number(q) * number(marks[key]) for key, q in holdings.items())
    assert len(marks) == 341 and all(number(marks[k])==number(v) for k,v in state['marks'].items())
    assert nav == cash + equity + number(stored_account['unsettled_sales_usd']) + number(stored_account['dividend_receivables_usd'])
    fee = number(case['fee_rate'])
    assert fee == number('0.0003')
    treatment = case['valuation_only']
    for label in ('native','valuation_only'):
        action = case[label]
        assert 'after_trade' not in action['audit']
        assert 'CUSIP.67066G104' not in action['target']
        assert sum(number(v) for v in action['target'].values()) <= number('0.2')
        assert all(qty < 0 for key,qty,_ in [(k,number(q),lim) for k,q,lim in action['orders']] if key=='CUSIP.67066G104')
        confirm(action, marks, holdings, state['nav'], state['settled_cash'], usd(fee*10000), case['limit_band'])
    native = case['native']
    assert native['buy_orders'] == 0 and native['audit']['status']=='no_supported_order_batch_reduce_only'
    assert native['audit']['before_trade_risk']['missing_held_history']==['CUSIP.67066G104']
    baseline = [[k,number(q),number(lim)] for k,q,lim in native['orders']]
    assert baseline == [[k,number(q),number(lim)] for k,q,lim in state['orders']]
    audit=treatment['audit']
    assert treatment['buy_orders']>0 and audit['status']=='passed_design_and_independent_checks'
    assert audit['submitted_fraction']==0.2 and audit['design_grid']==[{'fraction':0.2,'orders':len(treatment['orders']),'design_pass':True}]
    orders, purchase, fees = direct_orders(treatment['target'], marks, holdings, state['nav'], state['settled_cash'], usd(fee*10000), case['limit_band'])
    assert purchase + fees == number(case['required_purchase_cash_usd']) and purchase + fees <= cash
    projected=states_from_orders(state,marks,orders,fee)
    return {
        'original_buys': native['buy_orders'],
        'submitted_fraction': audit['submitted_fraction'],
        'target_equity_weight': usd(sum(number(weight) for weight in treatment['target'].values())),
        'buy_orders': treatment['buy_orders'], 'shares_to_buy': sum(q for _,q,_ in orders if q>0),
        'sell_orders': sum(q<0 for _,q,_ in orders), 'shares_to_sell': -sum(q for _,q,_ in orders if q<0),
        'settled_cash_usd': usd(cash), 'buy_notional_usd': usd(purchase), 'buy_fees_usd': usd(fees),
        'required_cash_usd': usd(purchase+fees), 'cash_after_purchases_usd': usd(cash-purchase-fees),
        'criteria': {phase:risk_maxima(audit,projected,phase) for phase in PHASES},
    }


def main():
    import argparse
    import hashlib
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result', type=Path)
    parser.add_argument('protocol', type=Path)
    parser.add_argument('pilot_inputs', type=Path)
    parser.add_argument('--archived-path-protocol', type=Path)
    args=parser.parse_args()
    digest=lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    payload=json.loads(args.result.read_bytes())
    manifest=json.loads(args.protocol.read_bytes())
    pilot=json.loads(args.pilot_inputs.read_bytes())
    if args.archived_path_protocol:
        assert digest(args.archived_path_protocol)==CONFIG_SHA
        config=json.loads(args.archived_path_protocol.read_bytes())
        profile=config['profiles']['conservative']
        assert (profile['annual_loss_limit'],profile['drawdown_limit'],profile['annual_volatility_limit'],config['max_equity_fraction'],config['max_name_fraction'])==tuple(LIMITS.values())
        assert (config['selection_paths'],config['evaluation_paths'])==(768,4096)
        assert (profile['var_confidence'],profile['drawdown_breach_budget'])==(.99,.05)
    assert digest(args.protocol)==payload['protocol_sha256']==payload['source']['protocol_sha256']==FROZEN_PROTOCOL_SHA
    assert digest(args.pilot_inputs)==payload['pilot_inputs_sha256']
    assert payload['source']['close_array_sha256_le_f8']==manifest['additional_history']['close_array_sha256_le_f8']
    assert payload['source']['close_count']==253
    aug=payload['augmentation']; assert aug['original_count']==340 and aug['block_count']==232
    for field in ('history','law','covariance','design'):
        assert aug['parts'][field]['original_sha256']==aug['parts'][field]['retained_sha256']
    for target in aug['parts']['targets'].values():
        assert target['original_sha256']==target['retained_sha256']
    assert aug['original_selection_starts_sha256']==aug['extended_selection_starts_sha256']
    assert payload['placebo_passed'] and payload['cases']['pair_12']==payload['cases']['pair_13']
    assert pilot['source_runtime_sha256']['ledger_gate']==GATE_SHA
    states={item['id']:item for item in pilot['cases']}
    result={'frozen_protocol_sha256':digest(args.protocol),'result_sha256':digest(args.result),
            'pilot_inputs_sha256':digest(args.pilot_inputs),'native_path_protocol_sha256':CONFIG_SHA,
            'native_gate_sha256':GATE_SHA,'samples':{'design':768,'evaluation':4096},
            'required_fill_masks':list(REQUIRED_MASKS),'diagnostic_fill_mask':'no_fills',
            'pair_12_pair_13_equal':True,
            'cases':{key:case_receipt(case,states[key]) for key,case in payload['cases'].items()}}
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__':
    main()
