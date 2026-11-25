"""Recalculate terminal NAV bounds under arbitrary partial fills at the fixed close."""

import argparse
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
from pathlib import Path


D = Decimal


def evaluate(path):
    source = path.read_bytes()
    observed = json.loads(source)
    first_session = observed['execution_session']
    end = observed['cash_availability_through']
    branches = observed['branches']
    assert observed['id'] == 's01-terminal-liquidation-vendor-close-sensitivity-r1'
    assert first_session == '2019-04-02' and end == '2019-04-05'
    candidate = D(branches['kelly']['native_s04_carry'][-1]['nav_usd'])
    result = {}
    for name, branch in branches.items():
        native = branch['native_s04_carry'][-1]
        all_fills = branch['vendor_close_full_fill_sensitivity'][-1]
        assert native['date'] == all_fills['date'] == end
        assert native['dividend_receivables_usd'] == all_fills['dividend_receivables_usd']
        assert D(native['unsettled_sales_usd']) == D(all_fills['unsettled_sales_usd']) == 0
        marked_nav = D(native['nav_usd'])
        effects = {}
        for order in branch['terminal_orders']:
            security = order['security_id']
            units = D(order['sell_quantity'])
            assert units > 0 and units == units.to_integral_value()
            retained = D(observed['nominal_vendor_close_witnesses'][security]['rows'][end]['nominal_close_usd'])
            sold = D(order['next_close_usd']) * D('.999')
            effect = sold - retained
            assert units * sold == D(order['at_close_gross_usd']) - D(order['at_close_fee_usd'])
            effects[security] = {'order_shares': int(units), 'nav_effect_per_sold_share_usd': str(effect),
                                 'nav_effect_for_entire_order_usd': str(effect * units)}
        contribution = [D(row['nav_effect_for_entire_order_usd']) for row in effects.values()]
        lower = marked_nav + sum(delta for delta in contribution if delta < 0)
        upper = marked_nav + sum(delta for delta in contribution if delta > 0)
        assert marked_nav + sum(contribution) == D(all_fills['nav_usd'])
        combinations = [marked_nav + sum(bit * change for bit, change in zip(bits, contribution, strict=True))
                        for bits in product((0, 1), repeat=len(contribution))]
        assert (lower, upper) == (min(combinations), max(combinations))
        result[name] = {'number_endpoint_combinations_checked': len(combinations),
                        'min_nav_usd': str(lower), 'max_nav_usd': str(upper),
                        'min_kelly_minus_branch_nav_usd': str(candidate - upper),
                        'max_kelly_minus_branch_nav_usd': str(candidate - lower), 'per_issue': effects}
    return {'scope': 'Any partial share fill at the fixed April 2 close with proportional 10 bps cost, before April 5 '
                     'cash availability. These are conditional arithmetic bounds, with no execution claim.',
            'terminal_result_sha256': sha256(source).hexdigest(), 'branches': result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('terminal_result', type=Path)
    parser.add_argument('bounds_result', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = evaluate(args.terminal_result)
    if args.check:
        assert json.loads(args.bounds_result.read_bytes()) == result
    else:
        args.bounds_result.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('Verified fixed-reference partial-fill bounds for', len(result['branches']), 'accounts.')


if __name__ == '__main__':
    main()
