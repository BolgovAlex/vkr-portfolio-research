"""R75 Astra. Годовой риск и попарные сравнения на общей мере М04"""

from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q

MODELS = ("H", "B", "M")
PAIRS = ("B-M", "H-M", "B-H")
COUNTS = (1, 4, 4)
START = 100_000_000_000


def _mass(n):
    return str(Q(n, 9))


def _product(values):
    return values[0] * values[1]**4 * values[2]**4


def _log_bp(numerator, denominator):
    """Точное отношение произведений до единственного логарифма"""
    if numerator == denominator:
        return "0.000000"
    with localcontext(Context(prec=90, rounding=ROUND_HALF_EVEN)):
        ratio = Decimal(numerator)/Decimal(denominator)
        value = ratio.ln()*10_000/9
        return str(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN))


def _book(values) -> dict:
    absent = sum(n for n, x in zip(COUNTS, values) if x is None)

    def probability(limit):
        hits = sum(n for n, x in zip(COUNTS, values) if x is not None and START-x > limit)
        return [_mass(hits), _mass(hits+absent)]

    p25 = probability(25_000_000_000)
    if Q(p25[0]) > Q(1, 20):
        verdict = "FAIL"
    elif Q(p25[1]) <= Q(1, 20):
        verdict = "PASS"
    else:
        verdict = "UNKNOWN"
    worst = gain = log = None
    if not absent:
        # Каждый атом тяжелее 5%, поэтому обе хвостовые меры равны худшей потере
        worst = START-min(values)
        gain = str(Q(sum(n*(x-START) for n, x in zip(COUNTS, values)), 9))
        log = "-Infinity" if 0 in values else _log_bp(_product(values), START**9)
    return dict(missing_mass=_mass(absent), p10=probability(10_000_000_000), p25=p25,
                var95_micro=worst, es95_micro=worst, expected_gain_micro=gain,
                expected_log_bp=log, verdict=verdict)


def _pair(left, right) -> dict:
    absent = lower = upper = 0
    for n, x, y in zip(COUNTS, left, right):
        if x is None or y is None:
            absent += n
            # При неизвестном X и известном нуле Y событие X < Y невозможно
            if y != 0:
                upper += n
        elif x < y:
            lower += n
            upper += n
    delta = paired = log = None
    if not absent:
        delta = min(right)-min(left)
        paired = max(y-x for x, y in zip(left, right))
        if 0 not in left and 0 not in right:
            log = _log_bp(_product(left), _product(right))
    return dict(missing_mass=_mass(absent), expected_log_diff_bp=log,
                var_diff_micro=delta, paired_var_micro=paired,
                p_x_lower=[_mass(lower), _mass(upper)])


def process(request) -> dict:
    if not isinstance(request, dict) or request.get("op") != "annual_risk":
        return {"status": "STOP", "reason": "нужна операция annual_risk"}
    if "valid_common" not in request:
        return {"status": "UNKNOWN", "reason": "нет valid_common"}
    if request["valid_common"] is not True:
        return {"status": "STOP", "reason": "valid_common должен быть логическим true"}
    if "terminal_micro" not in request:
        return {"status": "UNKNOWN", "reason": "нет terminal_micro"}
    accounts = request["terminal_micro"]
    if not isinstance(accounts, dict) or set(accounts) != set(MODELS):
        return {"status": "STOP", "reason": "terminal_micro требует ключи H, B, M"}
    for m in MODELS:
        row = accounts[m]
        if not isinstance(row, list) or len(row) != 3:
            return {"status": "STOP", "reason": f"terminal_micro.{m} требует список из трех записей"}
        for j, x in enumerate(row):
            if x is not None and (type(x) is not int or x < 0):
                return {"status": "STOP", "reason": f"terminal_micro.{m}[{j}] требует целое >= 0 или null"}
    books = {m: _book(accounts[m]) for m in MODELS}
    pairs = {key: _pair(accounts[key[0]], accounts[key[2]]) for key in PAIRS}
    return dict(status="OK", books=books, pairs=pairs)
