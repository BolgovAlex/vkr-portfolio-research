"""Точные границы номинала при условной полной глубине до лимита"""

from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import product


def _positions(positions):
    if not isinstance(positions, list) or not positions:
        raise ValueError("positions must be a nonempty list")
    result = []
    seen = set()
    for row in positions:
        if not isinstance(row, dict):
            raise TypeError("a position must be a dictionary")
        security_id = row.get("security_id")
        if not isinstance(security_id, str) or not security_id.strip():
            raise ValueError("security_id must be a nonempty string")
        if security_id in seen:
            raise ValueError("duplicate security_id")
        seen.add(security_id)
        for field in ("Q", "S", "L", "P"):
            if type(row.get(field)) is not int or row[field] <= 0:
                raise ValueError(f"{field} must be a positive integer")
        if row["P"] < row["L"]:
            raise ValueError("P must not be below L")
        result.append({key: row[key] for key in ("security_id", "Q", "S", "L", "P")})
    return sorted(result, key=lambda row: row["security_id"])


def _states(positions):
    """Состояния одной половины в порядке D, прирост, целый вектор"""
    result = []
    for vector in product(*(range(row["Q"] + 1) for row in positions)):
        d_cents = sum(k * row["S"] for k, row in zip(vector, positions))
        gain = sum(9997 * (row["P"] - row["L"]) * k
                   for k, row in zip(vector, positions))
        result.append((d_cents, gain, vector))
    return result


def _personal_minima(positions, r35):
    """Сверка минимума R35 с целочисленным неравенством"""
    minima = []
    for row in positions:
        q, s, limit, price = (row[key] for key in ("Q", "S", "L", "P"))
        threshold = 9990 * q * s - 9997 * q * limit
        gain = 9997 * (price - limit)
        if threshold <= 0:
            expected = 0
        elif gain == 0:
            expected = None
        else:
            candidate = (threshold + gain - 1) // gain
            expected = candidate if candidate <= q else None
        actual = r35.at_price(q, Fraction(s, 100), Fraction(limit, 100),
                              Fraction(price, 100))
        if expected is None:
            if actual.get("status") != "IMPOSSIBLE" or actual.get("min_k") != "IMPOSSIBLE":
                raise ValueError("R35 impossible status disagrees with exact criterion")
        elif (actual.get("status") != "PASS" or type(actual.get("min_k")) is not int
              or actual["min_k"] != expected):
            raise ValueError("R35 minimum disagrees with exact criterion")
        minima.append(expected)
    return tuple(minima)


def _witness(positions, vector):
    reference = sum(row["Q"] * row["S"] for row in positions)
    gross = sum(k * row["P"] + (row["Q"] - k) * row["L"]
                for k, row in zip(vector, positions))
    book_loss = Fraction(10000 * reference - 9997 * gross, reference)
    losses = {}
    for k, row in zip(vector, positions):
        individual_reference = row["Q"] * row["S"]
        individual_gross = k * row["P"] + (row["Q"] - k) * row["L"]
        losses[row["security_id"]] = Fraction(
            10000 * individual_reference - 9997 * individual_gross,
            individual_reference,
        )
    return {
        "status": "FOUND",
        "D_cents": sum(k * row["S"] for k, row in zip(vector, positions)),
        "allocation": {row["security_id"]: k for k, row in zip(vector, positions)},
        "quantity_sum": sum(vector),
        "book_loss_bps": book_loss,
        "personal_loss_bps": losses,
        "book_pass": book_loss <= 10,
        "personal_pass": all(loss <= 10 for loss in losses.values()),
    }


def _boundary(positions, candidate, missing_status):
    if candidate is None:
        return {"status": missing_status, "D_cents": None, "allocation": None}
    return _witness(positions, candidate[1])


def _book_extrema(left, right, threshold, reference_k):
    """MITM: суффиксные минимумы и префиксные максимумы по приросту"""
    by_gain = sorted(right, key=lambda state: (state[1], state[0], state[2]))
    gains = [state[1] for state in by_gain]
    suffix = by_gain[:]
    prefix = by_gain[:]
    best = None
    for index in range(len(by_gain) - 1, -1, -1):
        state = by_gain[index]
        if best is None or (state[0], state[2]) < (best[0], best[2]):
            best = state
        suffix[index] = best
    best = None
    for index, state in enumerate(by_gain):
        if best is None or (-state[0], state[2]) < (-best[0], best[2]):
            best = state
        prefix[index] = best

    grouped = {}
    if reference_k is not None:
        for _, gain, vector in right:
            grouped.setdefault(sum(vector), []).append(gain)
        for group in grouped.values():
            group.sort()
    minimum = maximum = None
    passing_count = passing_reference_count = 0
    for dl, gl, vl in left:
        index = bisect_left(gains, threshold - gl)
        passing_count += len(right) - index
        if reference_k is not None:
            matching = grouped.get(reference_k - sum(vl), ())
            passing_reference_count += len(matching) - bisect_left(matching, threshold - gl)
        if index < len(right):
            dr, _, vr = suffix[index]
            candidate = (dl + dr, vl + vr)
            if minimum is None or candidate < minimum:
                minimum = candidate
        if index:
            dr, _, vr = prefix[index - 1]
            candidate = (dl + dr, vl + vr)
            if maximum is None or (-candidate[0], candidate[1]) < (-maximum[0], maximum[1]):
                maximum = candidate
    return minimum, maximum, passing_count, (
        passing_reference_count if reference_k is not None else None
    )


def _next_above(left, right, maximum):
    """Первый достижимый D строго выше максимального D нарушения"""
    by_d = sorted(right, key=lambda state: (state[0], state[2]))
    ds = [state[0] for state in by_d]
    minimum = None
    for dl, _, vl in left:
        index = bisect_right(ds, maximum - dl)
        if index < len(by_d):
            dr, _, vr = by_d[index]
            candidate = (dl + dr, vl + vr)
            if minimum is None or candidate < minimum:
                minimum = candidate
    return minimum


def _criterion(positions, left, right, minimum, maximum):
    result = {
        "min_pass": _boundary(positions, minimum, "NO_PASS"),
        "max_violation": _boundary(positions, maximum, "NO_VIOLATION"),
    }
    if maximum is None:
        result["next_D"] = _boundary(positions, None, "NO_VIOLATION")
        zero = _witness(positions, (0,) * len(positions))
        zero["status"] = "ALL_D_PASS"
        zero["from_D_cents"] = 0
        result["guarantee"] = zero
    else:
        next_candidate = _next_above(left, right, maximum[0])
        result["next_D"] = _boundary(positions, next_candidate, "NO_REACHABLE_ABOVE")
        if next_candidate is None:
            result["guarantee"] = {
                "status": "NO_REACHABLE_GUARANTEE", "from_D_cents": None,
                "D_cents": None, "allocation": None,
            }
        else:
            guarantee = _witness(positions, next_candidate[1])
            guarantee["from_D_cents"] = next_candidate[0]
            result["guarantee"] = guarantee
    result["guarantee"]["depth_condition"] = "CONDITIONAL_ON_Q_PER_SECURITY"
    result["guarantee"]["actual_execution"] = "UNKNOWN"
    return result


def analyze(positions, r35, reference_k=None):
    """Границы для одной книги и цены; S, L, P - целые центы

    r35 - модуль с at_price(Q, S, L, P), принимающий цены в USD
    reference_k задает сумму акций для отдельного подсчета проходов BOOK
    """
    positions = _positions(positions)
    if reference_k is not None and (type(reference_k) is not int or reference_k < 0):
        raise ValueError("reference_k must be a nonnegative integer or None")
    minima = _personal_minima(positions, r35)
    midpoint = len(positions) // 2
    left = _states(positions[:midpoint])
    right = _states(positions[midpoint:])
    threshold = sum(9990 * row["Q"] * row["S"] - 9997 * row["Q"] * row["L"]
                    for row in positions)
    book_min, book_max, count, count_at_k = _book_extrema(
        left, right, threshold, reference_k
    )
    personal_min = None
    if all(minimum is not None for minimum in minima):
        personal_min = (
            sum(row["S"] * k for row, k in zip(positions, minima)), minima
        )
    personal_max = None
    for i, minimum in enumerate(minima):
        if minimum == 0:
            continue
        vector = [row["Q"] for row in positions]
        vector[i] = positions[i]["Q"] if minimum is None else minimum - 1
        vector = tuple(vector)
        candidate = (sum(row["S"] * k for row, k in zip(positions, vector)), vector)
        if personal_max is None or (-candidate[0], candidate[1]) < (-personal_max[0], personal_max[1]):
            personal_max = candidate
    return {
        "BOOK": _criterion(positions, left, right, book_min, book_max),
        "PERSONAL": _criterion(positions, left, right, personal_min, personal_max),
        "personal_minima": {row["security_id"]: minimum
                            for row, minimum in zip(positions, minima)},
        "book_pass_counts": {
            "all": count, "reference_k": reference_k, "at_reference_k": count_at_k,
        },
    }


def assess_coverage(positions, depth_by_security):
    """Проверка глубины по каждому выпуску отдельно от условных границ"""
    positions = _positions(positions)
    if not isinstance(depth_by_security, dict):
        raise TypeError("depth_by_security must be a dictionary")
    ids = {row["security_id"] for row in positions}
    if set(depth_by_security) - ids:
        raise ValueError("depth contains unknown security_id")
    by_security = {}
    for row in positions:
        depth = depth_by_security.get(row["security_id"])
        if depth is not None and (type(depth) is not int or depth < 0):
            raise ValueError("depth must be a nonnegative integer or None")
        by_security[row["security_id"]] = (
            "UNKNOWN" if depth is None else
            "NOT_PROVEN" if depth < row["Q"] else "CONDITIONAL"
        )
    statuses = set(by_security.values())
    status = ("NOT_PROVEN" if "NOT_PROVEN" in statuses else
              "UNKNOWN" if "UNKNOWN" in statuses else "CONDITIONAL")
    return {"status": status, "by_security": by_security, "actual_execution": "UNKNOWN"}
