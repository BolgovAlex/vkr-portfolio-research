"""Точная условная диагностика агрегации одной книги, без сделок."""

from fractions import Fraction
from itertools import product


NET_FACTOR = Fraction(9997, 10000)
MAX_LOSS = Fraction(1, 1000)
IMPOSSIBLE = "IMPOSSIBLE"
NOT_APPLICABLE = "NOT_APPLICABLE"


def _positions(positions):
    if not isinstance(positions, list):
        raise TypeError("positions must be a list")
    if not positions:
        raise ValueError("positions must not be empty")
    checked = []
    seen = set()
    for row in positions:
        if not isinstance(row, dict):
            raise TypeError("each position must be a dictionary")
        try:
            security_id = row["security_id"]
            quantity = row["Q"]
            prices = tuple(row[name] for name in ("S", "L", "P"))
        except KeyError as exc:
            raise ValueError(f"missing position field: {exc.args[0]}") from exc
        if not isinstance(security_id, str):
            raise TypeError("security_id must be a string")
        if not security_id.strip():
            raise ValueError("security_id must not be empty")
        if security_id in seen:
            raise ValueError("duplicate security_id")
        seen.add(security_id)
        if type(quantity) is not int:
            raise TypeError("Q must be an integer")
        if quantity <= 0:
            raise ValueError("Q must be positive")
        if any(not isinstance(price, Fraction) for price in prices):
            raise TypeError("S, L and P must be Fraction values")
        if any(price <= 0 for price in prices):
            raise ValueError("S, L and P must be positive")
        if prices[2] < prices[1]:
            raise ValueError("P must not be below L")
        checked.append({"security_id": security_id, "Q": quantity,
                        "S": prices[0], "L": prices[1], "P": prices[2]})
    return sorted(checked, key=lambda row: row["security_id"])


def _gross(row, k):
    return k * row["P"] + (row["Q"] - k) * row["L"]


def _witness(positions, allocation, mark):
    proceeds = NET_FACTOR * sum((_gross(row, allocation[row["security_id"]])
                                 for row in positions), Fraction())
    violations = [row["security_id"] for row in positions
                  if NET_FACTOR * _gross(row, allocation[row["security_id"]])
                  < (1 - MAX_LOSS) * row["Q"] * row["S"]]
    return {"allocation": dict(allocation), "net_proceeds": proceeds,
            "loss_bps": 10000 * (mark - proceeds) / mark,
            "violations": violations}


def _fill(positions, lower, upper, count):
    """Максимизирует выручку при заданной сумме и целых границах."""
    if not sum(lower.values()) <= count <= sum(upper.values()):
        return None
    allocation = dict(lower)
    remaining = count - sum(lower.values())
    order = sorted(positions, key=lambda row: (-(row["P"] - row["L"]),
                                               row["security_id"]))
    for row in order:
        security_id = row["security_id"]
        add = min(remaining, upper[security_id] - lower[security_id])
        allocation[security_id] += add
        remaining -= add
    return allocation


def _individual_minima(positions, r35):
    minima = {}
    for row in positions:
        result = r35.at_price(row["Q"], row["S"], row["L"], row["P"])
        minimum = result["min_k"]
        if result["status"] == "PASS":
            if type(minimum) is not int or not 0 <= minimum <= row["Q"]:
                raise ValueError("invalid individual minimum from R35")
        elif result["status"] == IMPOSSIBLE and minimum == IMPOSSIBLE:
            pass
        else:
            raise ValueError("invalid individual status from R35")
        minima[row["security_id"]] = minimum
    return minima


def solve(positions, r35):
    """Находит K и диапазон личных нарушений среди условно проходящих книг.

    Цены должны быть Fraction, K и k - целые. Свидетели и денежные значения
    возвращаются без округления. Проверка глубины выполняется отдельно.
    """
    positions = _positions(positions)
    mark = sum((row["Q"] * row["S"] for row in positions), Fraction())
    target = (1 - MAX_LOSS) * mark
    minima = _individual_minima(positions, r35)
    individual_sum = (IMPOSSIBLE if IMPOSSIBLE in minima.values()
                      else sum(minima.values()))
    zero = {row["security_id"]: 0 for row in positions}
    full = {row["security_id"]: row["Q"] for row in positions}
    base = _witness(positions, zero, mark)["net_proceeds"]
    shortfall = target - base
    minimum = 0
    for row in sorted(positions, key=lambda item: (-(item["P"] - item["L"]),
                                                   item["security_id"])):
        if shortfall <= 0:
            break
        gain = NET_FACTOR * (row["P"] - row["L"])
        if gain == 0:
            continue
        ratio = shortfall / gain
        need = -(-ratio.numerator // ratio.denominator)
        taken = min(row["Q"], need)
        minimum += taken
        shortfall -= taken * gain

    result = {"status": "PASS", "book_mark": mark,
              "target_proceeds": target, "individual_minima": minima,
              "individual_sum": individual_sum,
              "individual_comparison": NOT_APPLICABLE,
              "min_total_k": minimum,
              "min_violations": NOT_APPLICABLE,
              "max_violations": NOT_APPLICABLE,
              "min_witness": NOT_APPLICABLE,
              "max_witness": NOT_APPLICABLE,
              "previous_witness": NOT_APPLICABLE,
              "best_witness": NOT_APPLICABLE}
    if shortfall > 0:
        result.update(status=IMPOSSIBLE, min_total_k=IMPOSSIBLE,
                      best_witness=_witness(positions, full, mark))
        return result

    if individual_sum != IMPOSSIBLE:
        if individual_sum < minimum:
            raise ValueError("individual minima contradict aggregate minimum")
        result["individual_comparison"] = ("EQUAL" if individual_sum == minimum
                                           else "GREATER")
    if minimum:
        previous = _fill(positions, zero, full, minimum - 1)
        result["previous_witness"] = _witness(positions, previous, mark)

    # Каждая маска задает точные интервалы k для личных нарушений
    for mask in product((False, True), repeat=len(positions)):
        lower = {}
        upper = {}
        for row, violates in zip(positions, mask):
            security_id = row["security_id"]
            threshold = minima[security_id]
            if violates:
                if threshold == 0:
                    break
                lower[security_id] = 0
                upper[security_id] = (row["Q"] if threshold == IMPOSSIBLE
                                      else threshold - 1)
            else:
                if threshold == IMPOSSIBLE:
                    break
                lower[security_id] = threshold
                upper[security_id] = row["Q"]
        else:
            allocation = _fill(positions, lower, upper, minimum)
            if allocation is None:
                continue
            witness = _witness(positions, allocation, mark)
            if witness["net_proceeds"] < target:
                continue
            count = len(witness["violations"])
            if (result["min_violations"] == NOT_APPLICABLE
                    or count < result["min_violations"]
                    or (count == result["min_violations"]
                        and witness["violations"] < result["min_witness"]["violations"])):
                result["min_violations"] = count
                result["min_witness"] = witness
            if (result["max_violations"] == NOT_APPLICABLE
                    or count > result["max_violations"]
                    or (count == result["max_violations"]
                        and witness["violations"] < result["max_witness"]["violations"])):
                result["max_violations"] = count
                result["max_witness"] = witness

    if result["min_violations"] == NOT_APPLICABLE:
        raise ValueError("no feasible mask for calculated aggregate minimum")
    return result


def assess_coverage(positions, depth_by_security, r35):
    """Проверяет условную глубину каждого выпуска отдельно."""
    positions = _positions(positions)
    if not isinstance(depth_by_security, dict):
        raise TypeError("depth_by_security must be a dictionary")
    by_security = {}
    for row in positions:
        security_id = row["security_id"]
        depth = depth_by_security.get(security_id)
        if depth is not None and type(depth) is not int:
            raise TypeError("depth must be an integer or None")
        if depth is not None and depth < 0:
            raise ValueError("depth must be nonnegative")
        status = r35.coverage(row["Q"], depth)["status"]
        if status not in ("NOT_PROVEN", "UNKNOWN", "CONDITIONAL"):
            raise ValueError("invalid coverage status from R35")
        by_security[security_id] = status
    statuses = set(by_security.values())
    status = ("NOT_PROVEN" if "NOT_PROVEN" in statuses else
              "UNKNOWN" if "UNKNOWN" in statuses else "CONDITIONAL")
    return {"status": status, "by_security": by_security,
            "actual_execution": "UNKNOWN"}
