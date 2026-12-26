"""Пороги удорожания, вклады Шепли и граница защиты от дефицита"""

import argparse
import csv
import json
import sys
from pathlib import Path

# При запуске Python -I по пути добавить корень для импорта собственного пакета
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r48.results.sol_4.frontiers import (FRONTIER_FIELDS, analyze_frontiers, balances, capped_cost,
                                                             endpoint_costs, selected_bits)
from research.hq_reviews.r48.results.sol_4.inputs import (ALLOCATE, BASE, MODELS, PAYOUTS, SCOPE, TICK_WITH_FEE, Sources,
                                                          Stop, read_inputs, require)
from research.hq_reviews.r48.results.sol_4.protection import analyze_protection
from research.hq_reviews.r48.results.sol_4.shapley import analyze_shapley


RULES = ('FLOOR', 'REMAINDER')
STATUS = {
    'base_commit': BASE, 'scope': SCOPE, 'mode': 'STRICT', 'submission': 'STOP', 'transition': 'STOP', 's09_m2': 'STOP',
    'actual_market_execution': 'UNKNOWN', 'actual_market_depth': 'UNKNOWN', 'actual_credit': 'UNKNOWN',
    'actual_available_cash': 'UNKNOWN', 'slots_not_granted': 72, 'new_observations': 0, 'valuation_prices_read': 0,
}


def write_csv(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_json(out, name, value):
    (out / name).write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def load_allocator(sources):
    """Исполнить только функцию из закрепленного общего файла штаба"""
    raw = sources.pinned(ALLOCATE)
    namespace = {'__name__': 'r48_hq_allocate'}
    exec(compile(raw, ALLOCATE, 'exec'), namespace)
    function = namespace.get('allocate')
    require(callable(function), 'pinned allocator is unavailable', {'path': ALLOCATE})
    return function


def book_allocation(allocate, orders, cash, model, detailed):
    if cash < 0:
        return {'status': 'STOP', 'rules': {}}
    expected = {sid: q for sid, q, _ in orders}
    rules = {}
    for rule in RULES:
        held = allocate(cash, orders, rule)
        require(held.keys() == expected.keys() and all(0 <= held[sid] <= q for sid, q in expected.items()),
                'HQ allocation outside fixed demand', {'model': model, 'rule': rule})
        kept_reserve = sum(TICK_WITH_FEE * cents * held[sid] for sid, _, cents in orders)
        require(kept_reserve <= cash, 'HQ allocation exceeds available money', {'model': model, 'rule': rule})
        rules[rule] = {'remaining_shares': sum(held.values()), 'removed_shares': sum(expected.values()) - sum(held.values()),
                       'remaining_reserve_micro': kept_reserve}
        if detailed:
            rules[rule]['quantity_by_security_id'] = held
    return {'status': 'CONDITIONAL', 'rules': rules}


def scenario(experiment, allocate, payout, mask, k_cents, detailed=False):
    """Восстановить условный остаток и сокращения по одной маске"""
    add_cost = capped_cost(experiment.shocks, mask, k_cents)
    residual = balances(experiment.headrooms[payout], add_cost)
    prices = []
    for i in selected_bits(mask):
        shock = experiment.shocks[i]
        prices.append({'bit': i, 'security_id': shock.security_id, 'archive_cents': shock.archive_cents,
                       'scenario_cents': shock.archive_cents + min(k_cents, shock.gap_cents)})
    books = {}
    for i, model in enumerate(MODELS):
        available = residual[i] + experiment.reserves[i]
        books[model] = {
            'first_package_premium_micro': add_cost[i], 'full_second_reserve_micro': experiment.reserves[i],
            'available_micro': available, 'full_second_balance_micro': residual[i],
            'full_second_shortfall_micro': max(0, -residual[i]), 'full_second_status': 'STOP' if residual[i] < 0 else 'FUNDED',
            **book_allocation(allocate, experiment.buys[model], available, model, detailed),
        }
    return {'payout': payout, 'mask': mask, 'k_cents': k_cents, 'scope': SCOPE,
            'selected_prices': prices, 'books': books}


def witnesses(experiment, allocate, frontiers, costs):
    examples = []
    existing = set()
    for row in frontiers:
        condition = row['condition']
        group = row['payout'], condition
        if condition not in ('H', 'ALL_3') or group in existing:
            continue
        existing.add(group)
        cases = scenario(experiment, allocate, row['payout'], row['mask'], row['k_cents'])
        examples.append({**cases, 'frontier_condition': condition, 'previous_best_margin_micro': row['previous_best_margin_micro']})
    single_issue = []
    for payout, room in experiment.headrooms.items():
        margin, negmask = max((-max(balances(room, costs[1 << bit])), -(1 << bit)) for bit in range(len(experiment.shocks)))
        single_issue.append({'payout': payout, 'best_mask_at_limits': -negmask, 'best_all_3_margin_micro': margin,
                             'status': 'REACHABLE' if margin > 0 else 'UNREACHABLE', 'scope': SCOPE})
    return {'examples': examples, 'one_issue_at_limits': single_issue, 'scope': SCOPE}


def calculate(experiment, allocate, out):
    ids = tuple(shock.security_id for shock in experiment.shocks)
    costs = endpoint_costs(experiment.shocks)
    frontiers = analyze_frontiers(experiment.shocks, experiment.headrooms)
    shapley, rankings = analyze_shapley(ids, costs, experiment.headrooms)
    protections = analyze_protection(ids, costs, experiment.headrooms, rankings)
    for name, (fields, rows) in {**shapley, **protections, 'frontiers.csv': (FRONTIER_FIELDS, frontiers)}.items():
        write_csv(out, name, fields, rows)
    write_json(out, 'witnesses.json', witnesses(experiment, allocate, frontiers, costs))
    all_fail = {payout: sum(max(balances(room, premium)) < 0 for premium in costs)
                for payout, room in experiment.headrooms.items()}
    return {'endpoint_masks': len(costs), 'frontier_rows': len(frontiers), 'issues': len(ids), 'all_fail_masks': all_fail}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--mask', type=int, help='восстановить один сценарий по десятичной маске')
    parser.add_argument('--payout', choices=PAYOUTS, default='PLAN')
    parser.add_argument('--k-cents', type=int, help='потолок общей надбавки для выбранной маски')
    args = parser.parse_args()
    if args.mask is None and args.k_cents is not None:
        parser.error('--k-cents requires --mask')
    args.out.mkdir(parents=True, exist_ok=False)
    sources = Sources(args.repository)
    exit_status = 0
    try:
        experiment = read_inputs(sources)
        allocate = load_allocator(sources)
        if args.mask is None:
            stats = calculate(experiment, allocate, args.out)
        else:
            cap = args.k_cents if args.k_cents is not None else max(shock.gap_cents for shock in experiment.shocks)
            write_json(args.out, 'scenario.json', scenario(experiment, allocate, args.payout, args.mask, cap, detailed=True))
            stats = {'payout': args.payout, 'mask': args.mask, 'k_cents': cap}
        write_json(args.out, 'status.json', {**STATUS, **stats, 'status': 'PASS'})
    except Stop as error:
        write_json(args.out, 'status.json', {**STATUS, 'status': 'STOP', 'reason': str(error), 'first_key': error.key})
        exit_status = 2
    write_csv(args.out, 'input_hashes.csv', ('path', 'sha256'),
              [{'path': path, 'sha256': digest} for path, digest in sorted(sources.hashes.items())])
    return exit_status


if __name__ == '__main__':
    sys.exit(main())
