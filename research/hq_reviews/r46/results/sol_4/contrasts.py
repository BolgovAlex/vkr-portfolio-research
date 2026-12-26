"""Сопоставление LAG и THIN с WALK на одинаковых заявках"""

from groups import usd_text
from source import LEVELS, MODELS, SCOPE, Stop, require
from walk import measure


COMPONENTS = ('move_usd', 'spread_usd', 'depth_usd', 'fee_usd')
CONTRAST_FIELDS = ('case', 'baseline', 'model', 'status', 'orders', 'unknown_orders', 'requested_qty',
                   'walk_filled_qty', 'case_filled_qty', 'matched_qty', 'delta_filled_qty', 'changed_fill_orders',
                   'move_delta_usd', 'spread_delta_usd', 'depth_delta_usd', 'fee_delta_usd', 'all_in_delta_usd',
                   'matched_qty_depth_delta_usd', 'matched_qty_all_in_delta_usd', 'volume_effect_all_in_usd', 'scope')


def verify_controls(orders, snapshots):
    """Сверить неизменные условия двух пар сценариев по входным уровням"""
    sides = {o.security_id: 1 if o.change > 0 else -1 for o in orders}
    for (sid, sign) in sorted(sides.items()):
        walk, lag, thin = (snapshots[c, sid] for c in ('WALK', 'LAG', 'THIN'))
        for base, delayed, reduced in zip(walk, lag, thin, strict=True):
            level = base['level']
            key = {'security_id': sid, 'level': level}
            for side in ('bid', 'ask'):
                price, qty = side + '_cents', side + '_qty'
                require(delayed[qty] == base[qty], 'LAG volume differs from WALK', key)
                require(reduced[price] == base[price], 'THIN price differs from WALK', key)
                require(reduced[qty] <= base[qty] if level < LEVELS[-1] else reduced[qty] == base[qty],
                        'THIN volume is inconsistent with WALK', key)
                if level < LEVELS[-1]:
                    require(delayed[price] - base[price] == 4 * sign, 'LAG price shift differs from protocol', key)
            if level == LEVELS[-1]:
                face = 'ask_cents' if sign > 0 else 'bid_cents'
                require(delayed[face] == base[face], 'LAG fourth opposing price differs from WALK', key)
    return len(sides)


def total(metrics):
    return sum(metrics[k] for k in COMPONENTS)


def trim(report, target):
    metrics = report['metrics']
    parts = []
    rest = target
    for part in metrics['slices']:
        quantity = min(rest, abs(part['signed_qty']))
        if quantity:
            parts.append((part['price_cents'], quantity))
        rest -= quantity
    require(rest == 0, 'matched quantity is not covered by the ordered slices',
            {'case': report['case'], 'model': report['model'], 'security_id': report['security_id']})
    return measure(report['change'], metrics['mark_cents'], metrics['midpoint_cents'], metrics['best_cents'], parts)


def compare(reports):
    table = {(r['case'], r['model'], r['security_id']): r for r in reports}
    require(len(table) == len(reports), 'duplicated report in scenario comparison')
    output = []
    for variant in ('LAG', 'THIN'):
        for model in MODELS:
            pairs = []
            for (case, m, sid), baseline in sorted(table.items()):
                if case != 'WALK' or m != model:
                    continue
                candidate = table.get((variant, model, sid))
                if candidate is None:
                    key = {'case': variant, 'model': model, 'security_id': sid}
                    raise Stop('incomplete paired scenario results', key)
                pairs.append((baseline, candidate))
            require(pairs, 'missing WALK reference orders', {'case': variant, 'model': model})
            requested = sum(abs(left['change']) for left, _ in pairs)
            known = [(left, right) for left, right in pairs if left['metrics']['status'] == right['metrics']['status'] == 'OK']
            row = {'case': variant, 'baseline': 'WALK', 'model': model, 'scope': SCOPE, 'orders': len(pairs),
                   'requested_qty': requested, 'unknown_orders': len(pairs) - len(known)}
            if len(known) < len(pairs):
                row.update({name: 'UNKNOWN' for name in CONTRAST_FIELDS if name not in row})
                output.append(row)
                continue
            walk_qty = variant_qty = matched_qty = changed = 0
            deltas = {key: 0 for key in COMPONENTS}
            matched_depth = matched_total = 0
            for left, right in known:
                key = {'case': variant, 'model': model, 'security_id': left['security_id']}
                require(left['change'] == right['change'], 'requested quantity differs between matched scenarios', key)
                a, b = left['metrics'], right['metrics']
                va, vb = abs(a['signed_qty']), abs(b['signed_qty'])
                common = min(va, vb)
                x, y = trim(left, common), trim(right, common)
                walk_qty += va
                variant_qty += vb
                matched_qty += common
                changed += va != vb
                for field in COMPONENTS:
                    deltas[field] += b[field] - a[field]
                matched_depth += y['depth_usd'] - x['depth_usd']
                matched_total += total(y) - total(x)
            delta = sum(deltas.values())
            row.update(status='OK', walk_filled_qty=walk_qty, case_filled_qty=variant_qty, matched_qty=matched_qty,
                       delta_filled_qty=variant_qty - walk_qty, changed_fill_orders=changed,
                       move_delta_usd=usd_text(deltas['move_usd']), spread_delta_usd=usd_text(deltas['spread_usd']),
                       depth_delta_usd=usd_text(deltas['depth_usd']), fee_delta_usd=usd_text(deltas['fee_usd']),
                       all_in_delta_usd=usd_text(delta), matched_qty_depth_delta_usd=usd_text(matched_depth),
                       matched_qty_all_in_delta_usd=usd_text(matched_total), volume_effect_all_in_usd=usd_text(delta - matched_total))
            output.append(row)
    return output
