"""R74 Astra. Стартовый предел годовой потери на фиксированной мере М04"""

from fractions import Fraction as Q

START = 100_000_000_000
LIMIT = 25_000_000_000
WEIGHTS = (Q(1, 9), Q(4, 9), Q(4, 9))
TAIL = Q(1, 20)


def verdict(lower, upper):
    """Равенство 5% допускается для левого квантиля"""
    if lower > TAIL:
        return "FAIL"
    if upper <= TAIL:
        return "PASS"
    return "UNKNOWN"


def process(request) -> dict:
    if not isinstance(request, dict) or request.get("op") != "loss_limit":
        return {"status": "STOP", "reason": "нужна операция loss_limit"}
    if "terminal_micro" not in request:
        return {"status": "UNKNOWN", "reason": "нет поля terminal_micro"}
    values = request["terminal_micro"]
    if not isinstance(values, list) or len(values) != 3:
        return {"status": "STOP", "reason": "нужен список для режимов 0, 1, 2"}
    bad, missing = Q(0), Q(0)
    for value, weight in zip(values, WEIGHTS):
        if value is None:
            missing += weight
        elif type(value) is not int or value < 0:
            return {"status": "STOP", "reason": "нужен неотрицательный целый капитал или null"}
        elif START-value > LIMIT:
            bad += weight
    # В данной мере каждый атом тяжелее 5%, включая наименьший
    worst = None if missing else START-min(values)
    return dict(status="OK", bad_mass=str(bad), missing_mass=str(missing),
                upper_mass=str(bad+missing), verdict=verdict(bad, bad+missing),
                var95_micro=worst, es95_micro=worst)
