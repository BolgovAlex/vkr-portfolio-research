"""Проверить существование альтернативных лотов при двух точных бюджетах P5."""

from argparse import ArgumentParser
from dataclasses import dataclass
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path

import numpy as np


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '205f932ccd2d0f593f54d5532841f19106488c640ea4909e1cafbb787f4083c4'
GROUPS = ('small_capacity', 'large_capacity')


@dataclass(frozen=True)
class Order:
    name: str
    mark: D
    limit: D
    native: int
    baseline: int
    cap: int


def checked_json(path, expected):
    body = path.read_bytes()
    if sha256(body).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return json.loads(body)


def canonical_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def cents(amount):
    scaled = amount * 100
    if scaled != int(scaled):
        raise ValueError(f'Сумма должна содержать целое число центов: {amount}')
    return int(scaled)


def suffix_support(prices, caps, budget):
    """Два битовых набора на суффикс: достижимость и минимум два способа."""
    assert budget >= 0 and all(price > 0 for price in prices)
    assert all(cap >= 0 for cap in caps) and len(prices) == len(caps)
    trim = (1 << (budget + 1)) - 1
    suffix = [(1, 0)] * (len(prices) + 1)
    for i in reversed(range(len(prices))):
        price, cap = prices[i], caps[i]
        later_any, later_multiple = suffix[i + 1]
        any_way, multiple = 0, 0
        for q in range(min(cap, budget // price) + 1):
            paid = q * price
            shifted = (later_any << paid) & trim
            multiple |= ((later_multiple << paid) & trim) | (any_way & shifted)
            any_way |= shifted
        suffix[i] = any_way, multiple
    return suffix


def capped_count(bitsets, target):
    any_way, multiple = bitsets
    return ((any_way >> target) & 1) + ((multiple >> target) & 1)


def rank_witness(prices, caps, target, suffix, rank):
    assert 1 <= rank <= capped_count(suffix[0], target)
    lots = []
    for i, (price, cap) in enumerate(zip(prices, caps, strict=True)):
        for q in range(min(cap, target // price) + 1):
            remaining = target - q * price
            count = capped_count(suffix[i + 1], remaining)
            if rank <= count:
                lots.append(q)
                target = remaining
                break
            rank -= count
    assert target == 0 and len(lots) == len(prices) and rank == 1
    return lots


def independent_count(prices, caps, target):
    """Прямая свертка по отдельным суммам с насыщением на двух."""
    counts = np.zeros(target + 1, dtype=np.uint8)
    counts[0] = 1
    for price, cap in zip(prices, caps, strict=True):
        updated = counts.copy()
        for q in range(1, min(cap, target // price) + 1):
            spent = q * price
            np.minimum(updated[spent:] + counts[:target + 1 - spent], 2, out=updated[spent:])
        counts = updated
    return int(counts[target]), int(np.count_nonzero(counts)), int(np.count_nonzero(counts == 2))


def group_witness(prices, caps, baseline, target):
    assert all(0 <= q <= cap for q, cap in zip(baseline, caps, strict=True))
    assert sum(price * q for price, q in zip(prices, baseline, strict=True)) == target
    suffix = suffix_support(prices, caps, target)
    any_way, multiple = suffix[0]
    count = capped_count(suffix[0], target)
    assert (count, any_way.bit_count(), multiple.bit_count()) == independent_count(prices, caps, target)
    assert count in (1, 2)
    first = rank_witness(prices, caps, target, suffix, 1)
    if count == 1:
        assert first == baseline
        alternative = None
    else:
        alternative = first if first != baseline else rank_witness(prices, caps, target, suffix, 2)
        assert alternative != baseline
        assert sum(price * q for price, q in zip(prices, alternative, strict=True)) == target
        assert all(0 <= q <= cap for q, cap in zip(alternative, caps, strict=True))
    return alternative, {'count_capped_at_two': count, 'reachable_sums': any_way.bit_count(),
                         'sums_with_multiple_ways': multiple.bit_count(), 'independent_count_agrees': True,
                         'alternative_exists': alternative is not None}


def frozen_inputs(protocol):
    p4_dir = HERE.parent / 'holding_allocation_cash_prefix'
    p5_dir = HERE.parent / 'holding_allocation_lot_budget'
    p4 = checked_json(p4_dir / 'result.json', protocol['p4_result_sha256'])
    p5 = checked_json(p5_dir / 'result.json', protocol['p5_result_sha256'])
    checked_json(p5_dir / 'protocol.json', protocol['p5_protocol_sha256'])
    assert p4['status'] == 'complete' and p5['status'] == 'admitted'
    assert p5['source_result_sha256'] == protocol['p4_result_sha256']
    assert p5['protocol_sha256'] == protocol['p5_protocol_sha256']
    assert p5['signal'] == protocol['signal'] and p5['execution'] == protocol['execution_reference']
    assert p4['source']['execution_pairs'][protocol['signal']] == p5['execution']
    assert p5['money']['fee_bps'] == protocol['fee_bps'] and p5['money']['settled_cash_usd'] == protocol['settled_cash_usd']
    cash, fee = D(protocol['settled_cash_usd']), D(protocol['fee_bps']) / 10000
    raw = p5['rounding']['orders']
    source = {row['security_id']: (int(row['native_lots']), D(row['signal_mark_usd']), D(row['limit_usd']))
              for row in p4['first_admission']['names']}
    assert source == {row['security_id']: (row['native_lots'], D(row['signal_mark_usd']), D(row['limit_usd'])) for row in raw}
    assert len(source) == len(raw) == protocol['source_order_count']
    baseline = {row['security_id']: row['budget_lots'] for row in raw if row['budget_lots']}
    assert len(baseline) == protocol['p5_positive_order_count']
    assert canonical_hash(baseline) == protocol['p5_positive_lots_sha256']
    maximum = max(D(row['signal_mark_usd']) * row['budget_lots'] for row in raw)
    assert maximum == D(protocol['maximum_p5_name_marked_usd'])
    rows = []
    for name, (native, mark, limit) in source.items():
        assert cents(mark) > 0 and cents(limit) >= cents(mark) and native > 0
        cap = min(native, cents(maximum) // cents(mark))
        q = baseline.get(name, 0)
        assert type(q) is int and 0 <= q <= cap
        rows.append(Order(name, mark, limit, native, q, cap))
    rows.sort(key=lambda row: (row.mark * row.native, row.name))
    center = len(rows) // 2
    groups = {GROUPS[0]: rows[:center], GROUPS[1]: rows[center:]}
    for tag, group in groups.items():
        spec = protocol['groups'][tag]
        assert len(group) == spec['name_count'] and canonical_hash(sorted(row.name for row in group)) == spec['sorted_ids_sha256']
        assert sum(row.mark * row.baseline for row in group) == D(spec['marked_budget_usd'])
    assert sum(row.mark * row.baseline for row in rows) == D(protocol['marked_budget_usd'])
    assert sum(row.limit * row.baseline * (1 + fee) for row in rows) == D(p5['money']['reserved_usd'])
    return groups, rows, fee, cash


def cash_receipt(rows, lots, cash, fee):
    assert all(type(q) is int and 0 <= q <= row.cap for row, q in zip(rows, lots, strict=True))
    marked = sum(q * row.mark for row, q in zip(rows, lots, strict=True))
    limit = sum(q * row.limit for row, q in zip(rows, lots, strict=True))
    fees = limit * fee
    reserve = limit + fees
    assert 0 <= reserve <= cash
    positive = {row.name: q for row, q in zip(rows, lots, strict=True) if q}
    return {'marked_usd': str(marked), 'limit_notional_usd': str(limit), 'fee_usd': str(fees),
            'reserved_usd': str(reserve), 'remaining_settled_cash_usd': str(cash - reserve),
            'positive_lots': positive, 'positive_lots_sha256': canonical_hash(positive)}


def run():
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    groups, rows, fee, cash = frozen_inputs(protocol)
    # Граница по платежу на доллар оценки доказывает кассу для всех решений ДП
    maximum_ratio = max(F(row.limit * (1 + fee)) / F(row.mark) for row in rows)
    reserve_bound = F(D(protocol['marked_budget_usd'])) * maximum_ratio
    assert reserve_bound <= F(cash)
    reserve_bound_cents = -(-reserve_bound.numerator * 100 // reserve_bound.denominator)
    output_groups, combined = {}, []
    for tag, group in groups.items():
        target = D(protocol['groups'][tag]['marked_budget_usd'])
        prices = [cents(row.mark) for row in group]
        caps = [row.cap for row in group]
        baseline = [row.baseline for row in group]
        alternative, proof = group_witness(prices, caps, baseline, cents(target))
        witness = baseline if alternative is None else alternative
        combined.extend(witness)
        payment = cash_receipt(group, witness, cash, fee)
        assert D(payment['marked_usd']) == target
        output_groups[tag] = {
            'target_usd': str(target), **proof, 'changed_names': sum(q != row.baseline for row, q in zip(group, witness, strict=True)),
            'witness': payment,
            'orders': [{'security_id': row.name, 'rank_in_group': i + 1, 'signal_mark_usd': str(row.mark),
                        'limit_usd': str(row.limit), 'native_lots': row.native, 'global_cap': row.cap,
                        'p5_lots': row.baseline, 'witness_lots': q} for i, (row, q) in enumerate(zip(group, witness, strict=True))],
        }
    baseline = [row.baseline for row in rows]
    baseline_cash = cash_receipt(rows, baseline, cash, fee)
    combined_cash = cash_receipt(rows, combined, cash, fee)
    assert baseline_cash['marked_usd'] == combined_cash['marked_usd'] == protocol['marked_budget_usd']
    exists = any(group['alternative_exists'] for group in output_groups.values())
    assert exists == (combined != baseline)
    return {
        'protocol_sha256': PROTOCOL_SHA256, 'p5_result_sha256': protocol['p5_result_sha256'],
        'signal': protocol['signal'], 'status': 'distinct_package_exists' if exists else 'unique_baseline',
        'maximum_marked_name_usd': protocol['maximum_p5_name_marked_usd'],
        'settled_cash_usd': str(cash), 'maximum_limit_payment_to_mark_ratio': str(maximum_ratio),
        'universal_reserve_upper_bound_exact_usd': str(reserve_bound),
        'universal_reserve_upper_bound_rounded_up_usd': f'{D(reserve_bound_cents) / 100:.2f}',
        'groups': output_groups, 'p5_baseline': baseline_cash, 'combined_witness': combined_cash,
        'combined_changed_names': sum(a != b for a, b in zip(baseline, combined, strict=True)),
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
