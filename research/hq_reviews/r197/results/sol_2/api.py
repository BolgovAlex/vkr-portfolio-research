from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from math import prod

from r197 import feed


def _check_pair(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        raise ValueError("STOP")
    if a not in feed.BOOKS or b not in feed.BOOKS or a == b:
        raise ValueError("STOP")


def _sign(number):
    return (number > 0) - (number < 0)


def _annual_log_bp(product, years):
    with localcontext() as ctx:
        ctx.prec = 70
        ctx.rounding = ROUND_HALF_EVEN
        log_ratio = Decimal(product.numerator).ln() - Decimal(product.denominator).ln()
        return format(10000 * log_ratio / years, ".18f")


def _unknown(a, b, reason, n=0, years=None):
    return {
        "status": "UNKNOWN",
        "reason": reason,
        "a": a,
        "b": b,
        "years": years,
        "n": n,
        "mean_delta": None,
        "growth_ratio": None,
        "log_bp": None,
        "idle": None,
        "distinct_left": None,
        "distinct_right": None,
        "sum_left": None,
        "sum_right": None,
    }


def _observations(group, a, b):
    years = group[0].years if isinstance(group[0], feed.Outcome) else None
    if type(years) is not int or years < 1:
        raise ValueError("STOP")
    previous_start = ""
    observations = []
    for row in group:
        if not isinstance(row, feed.Outcome) or type(row.years) is not int or row.years != years:
            raise ValueError("STOP")
        try:
            start, end = date.fromisoformat(row.start), date.fromisoformat(row.end)
        except (ValueError, TypeError):
            raise ValueError("STOP") from None
        if (
            row.start != start.isoformat()
            or row.end != end.isoformat()
            or row.start <= previous_start
            or start.month != 12
            or end.month != 12
            or end.year - start.year != years
        ):
            raise ValueError("STOP")
        if row.ready is not None and (type(row.ready) is not int or not 0 <= row.ready <= 12 * years):
            raise ValueError("STOP")
        previous_start = row.start
        if row.value is not None and not isinstance(row.value, dict):
            raise ValueError("STOP")
        values = row.value or {}
        x, y = values.get(a), values.get(b)
        for value in (x, y):
            if value is not None and (not isinstance(value, Fraction) or value <= 0):
                raise ValueError("STOP")
        observations.append((x, y, row.ready))
    return years, observations


def profile(group, a, b):
    """Сравнивает равновесные отрезки одного срока на шкале исходного капитала"""
    _check_pair(a, b)
    if group is None:
        return _unknown(a, b, "NO_INPUT")
    if not isinstance(group, tuple):
        raise ValueError("STOP")
    if not group:
        return _unknown(a, b, "NO_OUTCOMES")
    years, observations = _observations(group, a, b)
    n = len(group)
    if any(None in row for row in observations):
        return _unknown(a, b, "MISSING_OUTCOME", n, years)

    left, right, ready = zip(*observations)
    sum_left, sum_right = sum(left), sum(right)
    mean_delta = (sum_left - sum_right) / n
    product = prod(x / y for x, y in zip(left, right))
    multiplicity = {
        str(y): sum(row.includes(y) for row in group)
        for y in feed.YEARS
    }
    if sum(multiplicity.values()) != n * years:
        raise ValueError("STOP")
    base = feed.CAPITAL
    return {
        "status": "PASS",
        "a": a,
        "b": b,
        "years": years,
        "n": n,
        "first_start": group[0].start,
        "last_end": group[-1].end,
        "base_capital": feed.ratio(base),
        "sum_left": feed.ratio(sum_left),
        "sum_right": feed.ratio(sum_right),
        "mean_delta": feed.ratio(mean_delta),
        "mean_sign": _sign(mean_delta),
        "growth_ratio": feed.ratio(product),
        "log_bp": _annual_log_bp(product, n * years),
        "log_sign": _sign(product - 1),
        "idle": ready.count(0),
        "distinct_left": len(set(left)),
        "distinct_right": len(set(right)),
        "at_initial": {
            "left": left.count(base),
            "right": right.count(base),
            "both_with_ready": sum(x == y == base and m > 0 for x, y, m in observations),
            "both_without_ready": sum(x == y == base and m == 0 for x, y, m in observations),
        },
        "multiplicity": multiplicity,
    }


def _money(amount):
    units, cents = divmod(round(amount * 100), 100)
    return f"{units:,}".replace(",", " ") + f",{cents:02d}"


def _year_word(years):
    last = years % 10
    if 11 <= years % 100 <= 14:
        return "лет"
    if last == 1:
        return "год"
    return "года" if 2 <= last <= 4 else "лет"


def describe(report, a, b, years, capital):
    """Формирует краткое сравнение на заданную начальную сумму в USD"""
    _check_pair(a, b)
    if (
        not isinstance(report, dict)
        or type(years) is not int
        or years <= 0
        or type(capital) is not int
        or capital <= 0
        or (report.get("a"), report.get("b")) != (a, b)
    ):
        raise ValueError("STOP")
    if report.get("status") == "UNKNOWN":
        return f"Для {a} против {b} на сроке {years} {_year_word(years)} результат неизвестен"
    n = report.get("n")
    if report.get("status") != "PASS" or type(n) is not int or n <= 0 or report.get("years") != years:
        raise ValueError("STOP")
    keys = ("sum_left", "sum_right", "base_capital", "growth_ratio", "log_bp")
    if any(not isinstance(report.get(key), str) for key in keys):
        raise ValueError("STOP")
    try:
        left, right, base, ratio = (Fraction(report[key]) for key in keys[:-1])
        log_bp = Decimal(report["log_bp"])
    except (ValueError, ZeroDivisionError, InvalidOperation):
        raise ValueError("STOP") from None
    if min(left, right, base, ratio) <= 0 or not log_bp.is_finite():
        raise ValueError("STOP")
    scaled_left = capital * left / (base * n)
    scaled_right = capital * right / (base * n)
    delta = scaled_left - scaled_right
    gap = abs(delta)
    if delta:
        lead = a if delta > 0 else b
        printed = f"на {_money(gap)} USD" if round(gap * 100) else "меньше чем на 0,01 USD"
        mean_text = f"По средней итоговой сумме впереди {lead} {printed}"
    else:
        mean_text = "Средние итоговые суммы равны"
    if ratio != 1:
        lead = a if ratio > 1 else b
        absolute_bp = log_bp.copy_abs()
        amount = f"{absolute_bp:.2f}".replace(".", ",")
        printed = f"на {amount} б.п."
        if absolute_bp < Decimal("0.005"):
            printed = "меньше чем на 0,01 б.п."
        log_text = f"По среднегодовому логарифмическому росту впереди {lead} {printed}"
    else:
        log_text = "Среднегодовой логарифмический рост совпадает"
    capital_text = f"{capital:,}".replace(",", " ")
    return (
        f"При старте {capital_text} USD и сроке {years} {_year_word(years)} "
        f"средний итог {a} составляет {_money(scaled_left)} USD, "
        f"у {b} {_money(scaled_right)} USD. {mean_text}. {log_text.rstrip('.')}. "
        f"Число отрезков с равным весом {n}"
    )


def _decomposition(report, annual):
    powers = {}
    for year, count in report["multiplicity"].items():
        if count:
            powers.setdefault(count, []).append(annual[int(year)])
    factors = {count: prod(values) ** count for count, values in powers.items()}
    if prod(factors.values()) != Fraction(report["growth_ratio"]):
        raise ValueError("STOP")
    scale = report["n"] * report["years"]
    return {str(count): _annual_log_bp(value, scale) for count, value in sorted(factors.items())}


def study():
    raw_cases = tuple(feed.cases())
    cases = {key: profile(group, a, b) for key, group, a, b in raw_cases}
    annual = {
        (a, b): {int(row.end[:4]): row.value[a] / row.value[b] for row in group}
        for key, group, a, b in raw_cases
        if cases[key]["status"] == "PASS" and cases[key]["years"] == 1
    }
    for report in cases.values():
        if report["status"] != "PASS":
            continue
        factors = annual.get((report["a"], report["b"]), {})
        needed = {int(y) for y, count in report["multiplicity"].items() if count}
        if needed <= factors.keys():
            report["log_by_multiplicity_bp"] = _decomposition(report, factors)
        else:
            report["log_by_multiplicity_bp"] = None
            report["log_decomposition_reason"] = "NO_ANNUAL_OUTCOMES"
    summary = {
        "n_cases": len(cases),
        "primary": "B-H/1",
        "sign_disagreements": [key for key, report in cases.items()
                               if report.get("mean_sign", 0) * report.get("log_sign", 0) < 0],
        "example_50000": describe(cases["B-H/1"], "B", "H", 1, 50000),
    }
    return {"cases": cases, "summary": summary}
