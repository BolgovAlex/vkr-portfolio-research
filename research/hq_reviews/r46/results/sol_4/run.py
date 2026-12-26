"""Два этапа R46: самостоятельный проход, затем сверка по уровням"""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

# Изолированный запуск Python -I не добавляет каталог скрипта в sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from contrasts import CONTRAST_FIELDS, compare, verify_controls
from groups import G_FIELDS, summarize, usd_text
from reference import REFERENCE, check
from source import BASE, CASES, LEVELS, SCOPE, Stop, arrival, read_inputs, require
from walk import walk


KEY = ('case', 'model', 'security_id')
COSTS = ('gross_usd', 'move_usd', 'spread_usd', 'depth_usd', 'fee_usd')
FILL_FIELDS = (*KEY, 'signed_qty', 'remaining_qty', *COSTS, 'scope')
LEVEL_FIELDS = (*KEY, 'level', 'signed_qty', 'price_cents', 'scope')
ORDER_FIELDS = (*KEY, 'trade_side', 'requested_qty', 'visible_filled_qty', 'remaining_qty', 'arrival_ms',
                'mark_cents', 'limit_cents', 'midpoint_cents', 'best_cents', 'top_qty', 'last_price_cents',
                'vwap_cents', 'fill_fraction', 'slippage_bps', 'depth_bps', *COSTS, 'status', 'reason', 'scope')
HASH_FIELDS = ('path', 'sha256', 'phase')
INDEPENDENT_TABLES = ('fills.csv', 'levels.csv', 'orders.csv', 'groups.csv', 'contrasts.csv')
ASSIGNMENT_STATUS = {
    'scope': SCOPE,
    'mode': 'STRICT',
    'transition': 'STOP',
    'submission': 'STOP',
    's09_m2': 'STOP',
    'fe': 'STOP',
    'real_depth': 'UNKNOWN',
    'real_execution': 'UNKNOWN',
    'real_slippage': 'UNKNOWN',
    'real_queues': 'UNKNOWN',
    'slots_not_granted': 72,
}


def write_table(out, name, fields, rows):
    with (out / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_json(out, name, record):
    (out / name).write_text(json.dumps(record, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_hashes(out, primary, reference=None):
    rows = [{'path': path, 'sha256': digest, 'phase': 'INDEPENDENT'} for path, digest in sorted(primary.items())]
    if reference is not None:
        path, digest = reference
        rows.append({'path': path, 'sha256': digest, 'phase': 'REFERENCE'})
    write_table(out, 'input_hashes.csv', HASH_FIELDS, rows)


def status(out, outcome, verification, **details):
    write_json(out, 'status.json', {**ASSIGNMENT_STATUS, 'status': outcome, 'reference_check': verification, **details})


def optional(value, empty='UNKNOWN'):
    return empty if value is None else value


def validate_walk(order, metrics, key):
    """Проверить закон сохранения количества и точное разложение расходов"""
    if metrics['status'] != 'OK':
        require(metrics['status'] == 'UNKNOWN' and metrics['remaining_qty'] is None, 'invalid unresolved remainder', key)
        return
    signed, rest = metrics['signed_qty'], metrics['remaining_qty']
    size = abs(signed)
    direction = 1 if order.change > 0 else -1
    slices = metrics['slices']
    require(signed == sum(s['signed_qty'] for s in slices) and signed * direction >= 0
            and rest >= 0 and size + rest == abs(order.change), 'filled and remaining shares do not reconcile', key)
    require(all(s['signed_qty'] * direction >= 0 and
                (s['signed_qty'] == 0 or direction * (s['price_cents'] - order.limit_cents) <= 0) for s in slices),
            'slice violates direction or limit', key)
    gross = Fraction(sum(abs(s['signed_qty']) * s['price_cents'] for s in slices), 100)
    relative_to_mark = direction * (gross - Fraction(size * order.mark_cents, 100))
    require(metrics['gross_usd'] == gross and metrics['fee_usd'] == gross * Fraction(3, 10_000)
            and sum(metrics[f] for f in ('move_usd', 'spread_usd', 'depth_usd')) == relative_to_mark,
            'turnover, cost attribution, or fee does not reconcile', key)


def calculate(orders, snapshots):
    controls = verify_controls(orders, snapshots)
    reports, fills, levels, order_rows = [], [], [], []
    for case in CASES:
        for order in orders:
            key = dict(zip(KEY, (case, order.model, order.security_id), strict=True))
            try:
                metrics = walk(order.change, order.limit_cents, order.mark_cents, arrival(case),
                               snapshots[case, order.security_id])
            except ValueError as error:
                raise Stop(str(error), key) from error
            validate_walk(order, metrics, key)
            reports.append({**key, 'change': order.change, 'metrics': metrics})
            signed = metrics['signed_qty']
            rest = metrics['remaining_qty']
            filled = abs(signed) if signed is not None else None
            exact = metrics['status'] == 'OK'
            certified_costs = {field: usd_text(metrics[field]) if exact else 'UNKNOWN' for field in COSTS}
            fills.append({**key, 'signed_qty': optional(signed) if exact else 'UNKNOWN',
                          'remaining_qty': optional(rest), **certified_costs, 'scope': SCOPE})
            levels.extend({**key, **s, 'signed_qty': optional(s['signed_qty']), 'scope': SCOPE} for s in metrics['slices'])
            order_rows.append({
                **key, 'trade_side': 'BUY' if order.change > 0 else 'SELL', 'requested_qty': abs(order.change),
                'visible_filled_qty': optional(filled), 'remaining_qty': optional(rest), 'arrival_ms': arrival(case),
                'mark_cents': order.mark_cents, 'limit_cents': order.limit_cents,
                'midpoint_cents': optional(metrics['midpoint_cents']), 'best_cents': optional(metrics['best_cents']),
                'top_qty': optional(metrics['top_qty']),
                **{field: optional(metrics[field], 'UNDEFINED') if exact else 'UNKNOWN'
                   for field in ('last_price_cents', 'vwap_cents', 'slippage_bps', 'depth_bps')},
                'fill_fraction': Fraction(filled, abs(order.change)) if exact and filled is not None else 'UNKNOWN',
                **certified_costs, 'status': metrics['status'], 'reason': metrics['reason'], 'scope': SCOPE,
            })
    require(len(fills) == 287 and len(levels) == 287 * len(LEVELS), 'unexpected independent output coverage')
    return (fills, levels, order_rows, summarize(reports), compare(reports)), controls


def write_independent(root, out):
    orders, snapshots, hashes = read_inputs(root)
    tables, controls = calculate(orders, snapshots)
    fields = (FILL_FIELDS, LEVEL_FIELDS, ORDER_FIELDS, G_FIELDS, CONTRAST_FIELDS)
    for name, header, rows in zip(INDEPENDENT_TABLES, fields, tables, strict=True):
        write_table(out, name, header, rows)
    manifest = {
        'base_commit': BASE, 'scope': SCOPE, 'reference_read': False,
        'input_sha256': hashes, 'output_sha256': {name: sha(out / name) for name in INDEPENDENT_TABLES},
        'orders': len(tables[0]), 'levels': len(tables[1]), 'zero_levels': sum(s['signed_qty'] == 0 for s in tables[1]),
        'unknown_orders': sum(row['status'] != 'OK' for row in tables[2]), 'lag_thin_control_securities': controls,
    }
    write_hashes(out, hashes)
    write_json(out, 'independent.json', manifest)
    status(out, 'INDEPENDENT_READY', 'NOT_READ', unknown_orders=manifest['unknown_orders'])
    return manifest


def write_comparison(root, out):
    result, manifest = check(root, out, INDEPENDENT_TABLES, LEVEL_FIELDS)
    write_json(out, 'comparison.json', result)
    digest = result['reference_sha256']
    if digest is not None and manifest is not None:
        write_hashes(out, manifest['input_sha256'], (REFERENCE, digest))
    details = {'matched_levels': result.get('matched_levels'), 'matched_zero_levels': result.get('matched_zero_levels')}
    if manifest is not None:
        details['unknown_orders'] = manifest['unknown_orders']
    if result['status'] != 'PASS':
        details.update(first_key=result['first_key'], reason=result['reason'])
    status(out, result['status'], result['status'], **details)
    return 0 if result['status'] == 'PASS' else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument('--independent', action='store_true', help='зафиксировать только собственный результат')
    phases.add_argument('--compare-only', action='store_true', help='сверить уже зафиксированный результат')
    args = parser.parse_args()
    if args.compare_only:
        if not args.out.is_dir():
            parser.error('--compare-only requires an existing output directory')
        return write_comparison(args.repository, args.out)
    args.out.mkdir(parents=True, exist_ok=False)
    try:
        write_independent(args.repository, args.out)
    except Stop as error:
        status(args.out, 'STOP', 'NOT_READ', first_key=error.key, reason=str(error))
        return 2
    return 0 if args.independent else write_comparison(args.repository, args.out)


if __name__ == '__main__':
    sys.exit(main())
