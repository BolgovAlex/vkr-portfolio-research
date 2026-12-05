"""Точные границы чувствительности зафиксированных исполнений P17."""

from argparse import ArgumentParser
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '7af97c5122d913cd46a50cfc3ddc67353db36562d482111fc5d513de35e42148'
ARMS = ('p5', 'p15')


def checked_json(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return json.loads(data)


def money(value):
    return {'exact': str(value), 'decimal': f'{Decimal(value.numerator) / Decimal(value.denominator):.12f}'}


def radius(value, closed):
    return {'relative': money(value), 'bps': money(value * 10000), 'boundary_included': closed}


def unit_cash(q, fee):
    return -q - abs(q) * fee


def price_limit(order):
    price, limit, quantity = F(order['modeled_close_usd']), F(order['limit_usd']), F(order['lots'])
    assert price > 0 and limit > 0 and quantity != 0
    side = 1 if quantity > 0 else -1
    crossing = side * (limit - price) / price
    if order['status'] == 'filled':
        assert crossing >= 0
        return crossing, True
    assert order['status'] == 'outside_presubmitted_limit' and crossing < 0
    return -crossing, False


def status_bounds(books):
    constraints, prices = [], {}
    for arm, book in books.items():
        for signal, batch in book['execution'].items():
            day = batch['scheduled_close']
            for order in batch['orders']:
                key = day, order['security_id']
                observed = F(order['modeled_close_usd'])
                assert prices.setdefault(key, observed) == observed
                bound, closed = price_limit(order)
                constraints.append((bound, closed, {'arm': arm, 'signal': signal, 'execution': day, **order}))
    minimum = min(bound for bound, _, _ in constraints)
    at_boundary = [(closed, order) for bound, closed, order in constraints if bound == minimum]
    return prices, minimum, all(closed for closed, _ in at_boundary), [order for _, order in at_boundary]


def cash_bounds(books, fills, fee, initial):
    limits = []
    for arm, book in books.items():
        for signal, batch in sorted(book['execution'].items()):
            day = batch['scheduled_close']
            prior_buys = sum((q * price * (1 + fee) for (stamp, _), (q, price) in fills[arm].items()
                              if stamp < day and q > 0), F(0))
            reserve = sum((F(order['lots']) * F(order['limit_usd']) * (1 + fee)
                          for order in batch['orders'] if F(order['lots']) > 0), F(0))
            headroom = initial - prior_buys - reserve
            assert headroom >= 0
            limits.append((arm, signal, prior_buys, reserve, headroom))
    cash_radius = min((headroom / buys for _, _, buys, _, headroom in limits if buys), default=None)
    return cash_radius, limits


def cash_headroom(limits, t):
    return [{
        'arm': arm, 'signal': signal, 'previous_actual_buys_with_fee_usd': money(prior_buys),
        'all_submitted_limit_reserve_usd': money(reserve),
        'conservative_remaining_after_reserve_usd': money(headroom - t * prior_buys),
    } for arm, signal, prior_buys, reserve, headroom in limits]


def run():
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    source = checked_json(HERE.parent / 'holding_allocation_group_budget_cash_second' / 'result.json', protocol['p17_result_sha256'])
    assert source['protocol_sha256'] == protocol['p17_protocol_sha256'] and source['status'] == 'complete'
    assert source['comparison_direction'] == protocol['comparison_direction']
    books = {arm: source['books'][arm] for arm in ARMS}
    fee = F(protocol['fee_bps'], 10000)
    first = '2020-12-31'
    terminal = protocol['terminal_date']
    initial = F(books['p5']['checkpoints'][first]['settled_cash_usd'])
    assert initial == F(books['p15']['checkpoints'][first]['settled_cash_usd'])
    end = {arm: book['checkpoints'][terminal] for arm, book in books.items()}
    assert {key: F(q) for key, q in end['p5']['positions'].items()} == {key: F(q) for key, q in end['p15']['positions'].items()}
    assert F(end['p5']['marked_positions_usd']) == F(end['p15']['marked_positions_usd'])

    prices, fit_bound, fit_closed, binding = status_bounds(books)
    fills, fixed_nav = {}, {}
    for arm, book in books.items():
        fills[arm] = {(day, name): (F(q), F(p)) for day, name, q, p, _ in book['fills']}
        assert len(fills[arm]) == len(book['fills'])
        assert all(prices[key] == price for key, (_, price) in fills[arm].items())
        assert all(F(paid_fee) == abs(F(q)) * F(p) * fee for _, _, q, p, paid_fee in book['fills'])
        fixed_nav[arm] = (initial + F(book['accounting']['gross_distributions_usd'])
                          + F(end[arm]['marked_positions_usd']) + F(end[arm]['dividend_receivables_usd']))
        restored = fixed_nav[arm] + sum(unit_cash(q, fee) * price for q, price in fills[arm].values())
        assert restored == F(end[arm]['nav_usd'])

    base_delta = F(end['p15']['nav_usd']) - F(end['p5']['nav_usd'])
    assert base_delta == F(protocol['observed_nav_delta_usd']) == F(source['checkpoint_comparison'][terminal]['nav_delta_usd']) < 0
    coefficients = {}
    for key in sorted(fills['p5'].keys() | fills['p15'].keys()):
        q0, q1 = (fills[arm][key][0] if key in fills[arm] else F(0) for arm in ARMS)
        coefficient = prices[key] * (unit_cash(q1, fee) - unit_cash(q0, fee))
        if coefficient:
            coefficients[key] = coefficient
    slope = sum((abs(coefficient) for coefficient in coefficients.values()), F(0))
    cash_bound, cash_limits = cash_bounds(books, fills, fee, initial)
    sign_bound = -base_delta / slope if slope else None
    bounds = [('positive_price', F(1), False), ('price_status', fit_bound, fit_closed)]
    if sign_bound is not None:
        bounds.append(('negative_nav', sign_bound, False))
    if cash_bound is not None:
        bounds.append(('conservative_cash', cash_bound, True))
    joint = min(value for _, value, _ in bounds)
    joint_closed = all(close for _, value, close in bounds if joint == value)

    def actualizes(t, favorable):
        shifted = {}
        for arm in ARMS:
            shifted[arm] = fixed_nav[arm] + sum(
                unit_cash(q, fee) * price * (1 + t * favorable * (1 if coefficients[key] > 0 else -1))
                if key in coefficients else unit_cash(q, fee) * price
                for key, (q, price) in fills[arm].items()
            )
        return shifted['p15'] - shifted['p5']

    diagnostics = []
    for bps in protocol['diagnostic_t_bps']:
        t = F(bps, 10000)
        lo, hi = base_delta - slope * t, base_delta + slope * t
        assert lo == actualizes(t, -1) and hi == actualizes(t, 1)
        status_ok = t < fit_bound or (t == fit_bound and fit_closed)
        cash_ok = cash_bound is None or t <= cash_bound
        diagnostics.append({'radius_bps': bps, 'formal_min_nav_delta_usd': money(lo), 'formal_max_nav_delta_usd': money(hi),
                            'negative_with_fixed_fills': hi < 0, 'all_price_statuses_preserved': status_ok,
                            'conservative_cash_sufficient': cash_ok, 'applicable_to_frozen_execution': status_ok and cash_ok,
                            'negative_under_all_checks': status_ok and cash_ok and hi < 0})

    return {
        'protocol_sha256': PROTOCOL_SHA256, 'p17_result_sha256': protocol['p17_result_sha256'],
        'comparison_direction': protocol['comparison_direction'], 'base_nav_delta_usd': money(base_delta),
        'coefficient_l1_usd_per_unit_epsilon': money(slope),
        'nonzero_coordinates': [{'execution': day, 'security_id': key, 'coefficient_usd': money(value)}
                                for (day, key), value in coefficients.items()],
        'strict_negative_nav_radius': radius(sign_bound, False) if sign_bound is not None else None,
        'price_status_radius': radius(fit_bound, fit_closed), 'binding_price_status_orders': binding,
        'conservative_cash_radius': radius(cash_bound, True) if cash_bound is not None else None,
        'joint_radius': radius(joint, joint_closed), 'joint_binding_constraints': [tag for tag, value, _ in bounds if value == joint],
        'cash_headroom_at_price_status_boundary': cash_headroom(cash_limits, fit_bound), 'diagnostics': diagnostics,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    body = (json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    if args.check:
        assert path.read_bytes() == body
    else:
        path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
