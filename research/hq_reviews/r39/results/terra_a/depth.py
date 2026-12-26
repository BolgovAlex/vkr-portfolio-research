"""Точные границы условной глубины для покупок и продаж R39"""

from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import product
from math import gcd, prod

# Ограничение количества состояний каждой половины до их материализации
MAX_HALF_STATES = 600_000
# Полный поиск неоднозначности используется только при умеренном произведении
MAX_AMBIGUITY_PAIRS = 1_000_000
# Полный перебор достижимой сетки D ограничен числом проверок половин
MAX_AMBIGUITY_DEPTH_WORK = 25_000_000
# До этой размерности балансировка половин минимизирует максимальный размер
MAX_EXACT_PARTITION_POSITIONS = 20


def _normalize(positions, net):
    if not isinstance(positions, list):
        raise ValueError('positions должен быть списком')
    if not isinstance(net, Fraction) or net != Fraction(9997, 10000):
        raise ValueError('net должен задавать комиссию 3 базисных пункта')
    seen = set()
    result = []
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError('позиция должна быть словарем')
        sid, side = position.get('security_id'), position.get('side')
        if not isinstance(sid, str) or not sid or sid != sid.strip() or sid in seen:
            raise ValueError('неверный или повторный security_id')
        if side not in ('BUY', 'SELL'):
            raise ValueError('неверная сторона')
        seen.add(sid)
        q, mark, limit = (position.get(k) for k in ('Q', 'S', 'L'))
        if any(type(x) is not int or x <= 0 for x in (q, mark, limit)):
            raise ValueError('Q, S и L должны быть положительными целыми')
        if (side == 'BUY' and limit < mark) or (side == 'SELL' and limit > mark):
            raise ValueError('лимит находится на неверной стороне отметки')
        weight = (20000 - net.numerator) * (limit - mark) if side == 'BUY' else net.numerator * (mark - limit)
        result.append({'security_id': sid, 'side': side, 'Q': q, 'S': mark, 'L': limit, 'weight': weight})
    return sorted(result, key=lambda row: row['security_id'])


def _partition(rows):
    n = len(rows)
    factors = [row['Q'] + 1 for row in rows]
    total = prod(factors)
    if n <= MAX_EXACT_PARTITION_POSITIONS:
        best = [None, None]

        def visit(i, size, mask):
            if i == n:
                score = (max(size, total // size), mask)
                if best[0] is None or score < best[0]:
                    best[:] = [score, mask]
                return
            visit(i + 1, size, mask)
            visit(i + 1, size * factors[i], mask | (1 << i))

        visit(1, factors[0], 1)
        mask = best[1]
        left = [i for i in range(n) if mask & (1 << i)]
        right = [i for i in range(n) if not mask & (1 << i)]
    else:
        left, right, a, b = [], [], 1, 1
        for i in sorted(range(n), key=lambda j: (-factors[j], rows[j]['security_id'])):
            if a <= b:
                left.append(i)
                a *= factors[i]
            else:
                right.append(i)
                b *= factors[i]
        left.sort()
        right.sort()
    return left, right, prod(factors[i] for i in left), prod(factors[i] for i in right)


def _states(rows, indices):
    result = []
    for vector in product(*(range(rows[i]['Q'] + 1) for i in indices)):
        d = sum(k * rows[i]['S'] for i, k in zip(indices, vector))
        gain = sum(k * rows[i]['weight'] for i, k in zip(indices, vector))
        result.append((d, gain, vector))
    return result


def _merge_vector(a, b, left, right, n):
    vector = [0] * n
    for i, k in zip(left, a):
        vector[i] = k
    for i, k in zip(right, b):
        vector[i] = k
    return tuple(vector)


def _as_dict(rows, vector):
    return {row['security_id']: k for row, k in zip(rows, vector)}


def _extrema(left_states, right_states, left, right, n, threshold):
    ordered = sorted(right_states, key=lambda state: (state[1], state[0], state[2]))
    gains = [state[1] for state in ordered]
    suffix = [None] * len(ordered)
    prefix = [None] * len(ordered)
    best = None
    for i in range(len(ordered) - 1, -1, -1):
        state = ordered[i]
        if best is None or (state[0], state[2]) < (best[0], best[2]):
            best = state
        suffix[i] = best
    best = None
    for i, state in enumerate(ordered):
        if best is None or (-state[0], state[2]) < (-best[0], best[2]):
            best = state
        prefix[i] = best
    minimum = maximum = None
    for dl, gl, vl in left_states:
        index = bisect_left(gains, threshold - gl)
        if index < len(ordered):
            dr, _, vr = suffix[index]
            d = dl + dr
            if minimum is None or d <= minimum[0]:
                candidate = (d, _merge_vector(vl, vr, left, right, n))
                if minimum is None or candidate < minimum:
                    minimum = candidate
        if index:
            dr, _, vr = prefix[index - 1]
            d = dl + dr
            if maximum is None or d >= maximum[0]:
                candidate = (d, _merge_vector(vl, vr, left, right, n))
                if maximum is None or (-candidate[0], candidate[1]) < (-maximum[0], maximum[1]):
                    maximum = candidate
    return minimum, maximum


def _next_depth(left_states, right_states, left, right, n, maximum):
    ordered = sorted(right_states, key=lambda state: (state[0], state[2]))
    depths = [state[0] for state in ordered]
    result = None
    for dl, _, vl in left_states:
        index = bisect_right(depths, maximum - dl)
        if index < len(ordered):
            dr, _, vr = ordered[index]
            d = dl + dr
            if result is None or d <= result[0]:
                candidate = (d, _merge_vector(vl, vr, left, right, n))
                if result is None or candidate < result:
                    result = candidate
    return result


def _right_extremes(states):
    grouped = {}
    for state in states:
        d, gain, vector = state
        low, high = grouped.get(d, (None, None))
        if low is None or (gain, vector) < (low[1], low[2]):
            low = state
        if high is None or (-gain, vector) < (-high[1], high[2]):
            high = state
        grouped[d] = low, high
    return grouped


def _at_depth(target, left_states, right_by_depth, left, right, n, threshold):
    passing = failing = None
    for dl, gl, vl in left_states:
        pair = right_by_depth.get(target - dl)
        if pair is None:
            continue
        for state in pair:
            _, gr, vr = state
            if gl + gr >= threshold:
                if passing is None:
                    passing = _merge_vector(vl, vr, left, right, n)
            elif failing is None:
                failing = _merge_vector(vl, vr, left, right, n)
        if passing is not None and failing is not None:
            return passing, failing
    return None


def _find_ambiguity(left_states, right_states, left, right, n, threshold, minimum, maximum, depth_step):
    if maximum is None or minimum > maximum:
        return 'NONE', None, 0
    # Все достижимые D кратны НОД отметок, поскольку k целые
    estimated_work = ((maximum - minimum) // depth_step + 1) * len(left_states)
    right_by_depth = _right_extremes(right_states)
    for target in sorted({minimum, maximum}):
        found = _at_depth(target, left_states, right_by_depth, left, right, n, threshold)
        if found is not None:
            return 'FOUND', found, estimated_work
    if estimated_work <= MAX_AMBIGUITY_DEPTH_WORK:
        for target in range(minimum, maximum + 1, depth_step):
            found = _at_depth(target, left_states, right_by_depth, left, right, n, threshold)
            if found is not None:
                return 'FOUND', found, estimated_work
        return 'NONE', None, estimated_work
    if len(left_states) * len(right_states) > MAX_AMBIGUITY_PAIRS:
        return 'UNKNOWN', None, estimated_work
    # Полный перебор группирует оба исхода по одной и той же стоимости
    outcomes = {}
    for dl, gl, vl in left_states:
        for dr, gr, vr in right_states:
            depth = dl + dr
            passed = gl + gr >= threshold
            previous = outcomes.get(depth)
            if previous is not None and previous[0] != passed:
                current = _merge_vector(vl, vr, left, right, n)
                pair = (current, previous[1]) if passed else (previous[1], current)
                return 'FOUND', pair, estimated_work
            if previous is None:
                outcomes[depth] = (passed, _merge_vector(vl, vr, left, right, n))
    return 'NONE', None, estimated_work


def analyze(positions, net):
    """Найти точные границы для одной книги и одной группы сторон"""
    rows = _normalize(positions, net)
    turnover = sum(row['Q'] * row['S'] for row in rows)
    loss = sum(row['Q'] * row['weight'] for row in rows)
    result = {'status': None, 'reason': None, 'turnover_cents': turnover,
              'min_depth_cents': None, 'max_failure_cents': None, 'guarantee_cents': None,
              'threshold_gain': loss - 10 * turnover if rows else None,
              'total_loss_units': loss if rows else None, 'vectors': {},
              'ambiguity_status': 'NOT_APPLICABLE' if not rows else 'UNKNOWN',
              'left_states': None, 'right_states': None, 'half_state_budget': MAX_HALF_STATES,
              'ambiguity_pair_budget': MAX_AMBIGUITY_PAIRS,
              'ambiguity_depth_work_budget': MAX_AMBIGUITY_DEPTH_WORK, 'ambiguity_depth_work_estimate': None}
    if not rows:
        result['status'] = 'NOT_APPLICABLE'
        return result
    threshold = result['threshold_gain']
    zeros = {row['security_id']: 0 for row in rows}
    if threshold <= 0:
        result.update(status='OK', min_depth_cents=0, guarantee_cents=0, ambiguity_status='NONE',
                      ambiguity_depth_work_estimate=0,
                      vectors={'minimum': dict(zeros), 'max_failure': None, 'guarantee': dict(zeros)})
        return result
    try:
        left, right, size_left, size_right = _partition(rows)
        result.update(left_states=size_left, right_states=size_right)
        if max(size_left, size_right) > MAX_HALF_STATES:
            result.update(status='UNKNOWN', reason='RESOURCE_LIMIT')
            return result
        left_states = _states(rows, left)
        right_states = _states(rows, right)
        minimum, maximum = _extrema(left_states, right_states, left, right, len(rows), threshold)
        if minimum is None:
            raise AssertionError('полная глубина обязана проходить')
        if maximum is None:
            guarantee = (0, tuple(0 for _ in rows))
        else:
            guarantee = _next_depth(left_states, right_states, left, right, len(rows), maximum[0])
            if guarantee is None:
                raise AssertionError('выше последнего провала должна быть полная глубина')
        ambiguous, example, depth_work = _find_ambiguity(left_states, right_states, left, right, len(rows), threshold,
                                                         minimum[0], maximum[0] if maximum is not None else None,
                                                         gcd(*(row['S'] for row in rows)))
        vectors = {'minimum': _as_dict(rows, minimum[1]),
                   'max_failure': _as_dict(rows, maximum[1]) if maximum is not None else None,
                   'guarantee': _as_dict(rows, guarantee[1])}
        if example is not None:
            vectors.update(ambiguity_pass=_as_dict(rows, example[0]), ambiguity_fail=_as_dict(rows, example[1]))
        result.update(status='OK', min_depth_cents=minimum[0],
                      max_failure_cents=maximum[0] if maximum is not None else None,
                      guarantee_cents=guarantee[0], vectors=vectors, ambiguity_status=ambiguous,
                      ambiguity_depth_work_estimate=depth_work)
        return result
    except (MemoryError, KeyboardInterrupt) as error:
        result.update(status='UNKNOWN', reason='INTERRUPTED' if isinstance(error, KeyboardInterrupt) else 'RESOURCE_LIMIT',
                      min_depth_cents=None, max_failure_cents=None, guarantee_cents=None,
                      vectors={}, ambiguity_status='UNKNOWN')
        return result
