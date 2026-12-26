"""Точные пороги условной глубины через DP по недостающей стоимости"""

import hashlib
import struct
from array import array
from collections import deque
from fractions import Fraction
from math import gcd


MAX_STEPS = 25_000_000
MAX_MEMORY_BYTES = 64_000_000
INT64_MAX = (1 << 63) - 1


def _normalize(positions):
    if not isinstance(positions, list):
        raise ValueError('positions должен быть списком')
    seen = set()
    rows = []
    for p in positions:
        if not isinstance(p, dict):
            raise ValueError('позиция должна быть словарем')
        sid, side = p.get('security_id'), p.get('side')
        if not isinstance(sid, str) or not sid or sid != sid.strip() or sid in seen:
            raise ValueError('неверный или повторный security_id')
        if side not in ('BUY', 'SELL'):
            raise ValueError('неверная сторона')
        seen.add(sid)
        q, mark, limit = (p.get(name) for name in ('Q', 'S', 'L'))
        if any(type(x) is not int or x <= 0 for x in (q, mark, limit)):
            raise ValueError('Q, S и L должны быть положительными целыми')
        if (side == 'BUY' and limit < mark) or (side == 'SELL' and limit > mark):
            raise ValueError('лимит находится на неверной стороне отметки')
        weight = (10003 * (limit - mark) if side == 'BUY' else 9997 * (mark - limit))
        rows.append({'security_id': sid, 'side': side, 'Q': q, 'S': mark, 'L': limit, 'w': weight})
    return sorted(rows, key=lambda row: row['security_id'])


def _first_vector(rows, missing):
    return {row['security_id']: row['Q'] - x for row, x in zip(rows, missing)}


def _type_for(maximum):
    if maximum <= 255:
        return 'B', 1
    if maximum <= 65535:
        return 'H', 2
    if maximum <= (1 << 32) - 1:
        return 'I', 4
    raise OverflowError('индекс глубины превышает поддерживаемый диапазон')


def _failure_bound(rows, cap):
    """Провальный вектор дает доказанную верхнюю границу первого провала U"""
    order = sorted(range(len(rows)), key=lambda i: (-Fraction(rows[i]['w'], rows[i]['S']), rows[i]['security_id']))
    missing = [0] * len(rows)
    loss = u = 0
    for i in order:
        row = rows[i]
        if not row['w']:
            continue
        q = min(row['Q'], (cap - loss) // row['w'] + 1)
        missing[i] = q
        loss += q * row['w']
        u += q * row['S']
        if loss > cap:
            return u, loss, missing
    raise AssertionError('провальный вектор должен существовать')


def _advance(previous_min, previous_max, mark, weight, q, cap, code):
    """Один слой ограниченного рюкзака с двумя монотонными очередями"""
    width = len(previous_min)
    unreachable = cap + 2
    ceiling = cap + 1
    new_min = array('q', [unreachable]) * width
    new_max = array('q', [-1]) * width
    min_pick = array(code, [0]) * width
    max_pick = array(code, [0]) * width
    work = 2 * width
    for residue in range(min(mark, width)):
        low, high = deque(), deque()
        for j, u in enumerate(range(residue, width, mark)):
            earliest = j - q
            while low and low[0][0] < earliest:
                low.popleft()
                work += 1
            while high and high[0][0] < earliest:
                high.popleft()
                work += 1
            old = previous_min[u]
            if old != unreachable:
                value = old - j * weight
                while low and low[-1][1] >= value:
                    low.pop()
                    work += 1
                low.append((j, value))
                work += 1
            old = previous_max[u]
            if old != -1:
                value = old - j * weight
                while high and high[-1][1] <= value:
                    high.pop()
                    work += 1
                high.append((j, value))
                work += 1
            if low:
                new_min[u] = min(ceiling, j * weight + low[0][1])
                min_pick[u] = j - low[0][0]
            if high:
                new_max[u] = min(ceiling, j * weight + high[0][1])
                max_pick[u] = j - high[0][0]
    return new_min, new_max, min_pick, max_pick, work


def _restore(rows, grid_marks, histories, target):
    """Восстановить целые количества первой ступени из сохраненных выборов"""
    missing = [0] * len(rows)
    for i in range(len(rows) - 1, -1, -1):
        count = histories[i][target]
        missing[i] = count
        target -= count * grid_marks[i]
        if target < 0:
            raise AssertionError('ошибка восстановления состояния')
    if target:
        raise AssertionError('восстановление не завершено')
    return _first_vector(rows, missing)


def solve(positions, *, max_steps=MAX_STEPS, max_memory_bytes=MAX_MEMORY_BYTES):
    """Вернуть точные пороги или UNKNOWN с доказанными интервалами"""
    if type(max_steps) is not int or max_steps < 0 or type(max_memory_bytes) is not int or max_memory_bytes < 0:
        raise ValueError('лимиты ресурсов должны быть неотрицательными целыми')
    rows = _normalize(positions)
    turnover = sum(row['Q'] * row['S'] for row in rows)
    cap = 10 * turnover
    base_steps = 4 * len(rows) + 3
    result = {'status': None, 'reason': None, 'turnover_cents': turnover,
              'cap_units': cap if rows else None, 'necessary_cents': None, 'sufficient_cents': None,
              'minimum_cents': None, 'max_failure_cents': None, 'guarantee_cents': None,
              'intervals': {}, 'vectors': {}, 'proof': {'algorithm': 'U_BOUNDED_DP_MIN_MAX',
                  'step_budget': max_steps, 'memory_budget_bytes': max_memory_bytes,
                  'steps': 0, 'estimated_memory_bytes': 0, 'complete': False},
              'actual_depth': 'UNKNOWN', 'execution': 'UNKNOWN'}
    if not rows:
        result['status'] = 'NOT_APPLICABLE'
        return result
    if base_steps > max_steps:
        result.update(status='UNKNOWN', reason='STEP_LIMIT', necessary_cents=0, sufficient_cents=turnover,
                      intervals={'minimum_cents': [0, turnover], 'max_failure_cents': None,
                                 'guarantee_cents': [0, turnover]},
                      vectors={'known_pass': {row['security_id']: row['Q'] for row in rows}})
        return result
    result['proof']['steps'] = base_steps
    total_loss = sum(row['Q'] * row['w'] for row in rows)
    ratios = [Fraction(row['w'], row['S']) for row in rows]
    max_ratio = max(ratios)
    min_ratio = min(ratios)
    necessary = max(0, turnover - (cap // min_ratio)) if min_ratio else 0
    sufficient = max(0, turnover - (cap // max_ratio)) if max_ratio else 0
    result.update(necessary_cents=necessary, sufficient_cents=sufficient)
    zeros = {row['security_id']: 0 for row in rows}
    if total_loss <= cap:
        result.update(status='OK', minimum_cents=0, guarantee_cents=0,
                      intervals={'minimum_cents': [0, 0], 'max_failure_cents': None, 'guarantee_cents': [0, 0]},
                      vectors={'minimum': dict(zeros), 'max_failure': None, 'guarantee': dict(zeros)})
        result['proof'].update(complete=True, method='ALL_PASS', total_loss_units=total_loss)
        return result
    failure_u, failure_loss, failure_missing = _failure_bound(rows, cap)
    failure_d = turnover - failure_u
    witness_failure = _first_vector(rows, failure_missing)
    result['intervals'] = {'minimum_cents': [necessary, turnover],
                           'max_failure_cents': [failure_d, sufficient - 1],
                           'guarantee_cents': [failure_d + 1, turnover]}
    result['vectors'] = {'known_failure': witness_failure,
                         'known_pass': {row['security_id']: row['Q'] for row in rows}}
    positive = [ratio for ratio in ratios if ratio]
    free_depth = sum(row['Q'] * row['S'] for row in rows if row['w'] == 0)
    pass_upper = min(turnover, free_depth + (cap // min(positive)))
    upper = min(turnover, max(pass_upper, failure_u))
    divisor = gcd(*(row['S'] for row in rows))
    grid_upper = upper // divisor
    width = grid_upper + 1
    grid_marks = [row['S'] // divisor for row in rows]
    effective_q = [min(row['Q'], grid_upper // mark) for row, mark in zip(rows, grid_marks)]
    try:
        kinds = [_type_for(q) for q in effective_q]
    except OverflowError:
        result.update(status='UNKNOWN', reason='INTEGER_RANGE')
        return result
    peak_queue = max(effective_q, default=0) + 1
    estimated_memory = (32 * width + 2 * width * sum(size for _, size in kinds)
                        + 320 * peak_queue + 1_048_576 + 256 * len(rows))
    estimated_steps = base_steps + 6 * len(rows) * width + 7 * width + 5 * len(rows)
    proof = result['proof']
    proof.update(total_loss_units=total_loss, failure_bound_u_cents=failure_u,
                 failure_bound_loss_units=failure_loss, pass_upper_u_cents=pass_upper,
                 upper_u_cents=upper, gcd_cents=divisor, grid_size=width,
                 estimated_steps=estimated_steps, estimated_memory_bytes=estimated_memory,
                 step_definition='MIN_AND_MAX_STATE_UPDATES_QUEUE_MUTATIONS_SCAN_HASH_AND_RECOVERY')
    if estimated_steps > max_steps:
        result.update(status='UNKNOWN', reason='STEP_LIMIT')
        return result
    if estimated_memory > max_memory_bytes:
        result.update(status='UNKNOWN', reason='MEMORY_LIMIT')
        return result
    if cap + 2 > INT64_MAX or any(row['w'] > INT64_MAX for row in rows):
        result.update(status='UNKNOWN', reason='INTEGER_RANGE')
        return result
    try:
        unreachable = cap + 2
        min_losses = array('q', [unreachable]) * width
        max_losses = array('q', [-1]) * width
        min_losses[0] = max_losses[0] = 0
        min_history, max_history = [], []
        for row, mark, q, (code, _) in zip(rows, grid_marks, effective_q, kinds):
            min_losses, max_losses, low, high, work = _advance(min_losses, max_losses, mark, row['w'], q, cap, code)
            min_history.append(low)
            max_history.append(high)
            proof['steps'] += work
        min_hash, max_hash = hashlib.sha256(), hashlib.sha256()
        pass_u = fail_u = guarantee_u = last_reachable = ambiguous_u = None
        reachable_count = passing_count = failing_count = 0
        for u, (lowest, highest) in enumerate(zip(min_losses, max_losses)):
            min_hash.update(struct.pack('>q', lowest))
            max_hash.update(struct.pack('>q', highest))
            if highest < 0:
                continue
            reachable_count += 1
            if lowest <= cap:
                pass_u = u
                passing_count += 1
            if highest > cap:
                failing_count += 1
                if fail_u is None:
                    fail_u, guarantee_u = u, last_reachable
            elif fail_u is None:
                last_reachable = u
            if lowest <= cap < highest and ambiguous_u is None:
                ambiguous_u = u
        proof['steps'] += 4 * width
        if pass_u is None or fail_u is None or guarantee_u is None:
            raise AssertionError('не найдены доказанные проход и провал')
        better_pass = sum(1 for u in range(pass_u + 1, width) if min_losses[u] <= cap)
        earlier_failure = sum(1 for u in range(fail_u) if max_losses[u] > cap)
        closer_reachable = sum(1 for u in range(guarantee_u + 1, fail_u) if max_losses[u] >= 0)
        proof['steps'] += 3 * width
        if better_pass or earlier_failure or closer_reachable:
            raise AssertionError('проверка отсутствия лучшей альтернативы не прошла')
        vectors = {'minimum': _restore(rows, grid_marks, min_history, pass_u),
                   'max_failure': _restore(rows, grid_marks, max_history, fail_u),
                   'guarantee': _restore(rows, grid_marks, min_history, guarantee_u)}
        used = 3
        if ambiguous_u is not None:
            vectors['ambiguity_pass'] = _restore(rows, grid_marks, min_history, ambiguous_u)
            vectors['ambiguity_fail'] = _restore(rows, grid_marks, max_history, ambiguous_u)
            used += 2
        proof['steps'] += used * len(rows)
        minimum = turnover - pass_u * divisor
        max_failure = turnover - fail_u * divisor
        guarantee = turnover - guarantee_u * divisor
        proof.update(complete=True, method='MONOTONE_QUEUE_BOUNDED_DP',
                     loss_array_encoding='SIGNED_INT64_BIG_ENDIAN', capped_loss_units=cap + 1,
                     unreachable_min=unreachable, unreachable_max=-1,
                     min_loss_sha256=min_hash.hexdigest(), max_loss_sha256=max_hash.hexdigest(),
                     reachable_u_count=reachable_count, passing_u_count=passing_count, failing_u_count=failing_count,
                     max_pass_u_cents=pass_u * divisor, min_fail_u_cents=fail_u * divisor,
                     prior_reachable_u_cents=guarantee_u * divisor,
                     ambiguity_u_cents=None if ambiguous_u is None else ambiguous_u * divisor,
                     pass_after_max_count=better_pass, fail_before_min_count=earlier_failure,
                     reachable_between_failure_and_prior_count=closer_reachable)
        result.update(status='OK', minimum_cents=minimum, max_failure_cents=max_failure,
                      guarantee_cents=guarantee, vectors=vectors,
                      intervals={'minimum_cents': [minimum, minimum],
                                 'max_failure_cents': [max_failure, max_failure],
                                 'guarantee_cents': [guarantee, guarantee]})
        return result
    except (MemoryError, KeyboardInterrupt) as error:
        proof['completed_steps_lower_bound'] = proof['steps']
        proof['steps'] = estimated_steps
        proof['steps_basis'] = 'CONSERVATIVE_UPPER_AFTER_INTERRUPTION'
        result.update(status='UNKNOWN', reason='INTERRUPTED' if isinstance(error, KeyboardInterrupt) else 'MEMORY_LIMIT')
        return result
