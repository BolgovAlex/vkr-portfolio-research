"""R76 Astra. Парные вклады в годовой логарифмический рост"""

from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as Q
from math import prod

COUNTS = (1, 4, 4)
KEYS = ("B-M", "H-M", "B-H")


def _ln(ratio):
    """Знак и точное равенство единице проверяются на рациональном числе"""
    if ratio == 1:
        return Decimal(0)
    # Дополнительные знаки при отношении, очень близком к единице
    n, d = ratio.numerator, ratio.denominator
    with localcontext() as ctx:
        ctx.prec += max(0, d.bit_length() - abs(n-d).bit_length())//3 + 2
        value = (Decimal(n)/Decimal(d)).ln()
    return +value


def _bp(log):
    return None if log is None else format(log*10_000, ".6f")


def _threshold(ratios, j):
    # Остаток сохраняет исходные пропорции, логарифм его произведения
    # имеет тот же знак, что и условное среднее при t = 0
    rest = prod(r**n for i, (r, n) in enumerate(zip(ratios, COUNTS)) if i != j)
    here = ratios[j]
    if not (rest < 1 < here or here < 1 < rest):
        return None
    a = _ln(rest)/(9-COUNTS[j])
    b = _ln(here)
    return format(a/(a-b), ".12f")


def _pair(left, right) -> dict:
    diff, ratios, logs, contributions = [], [], [], []
    missing = 0
    for x, y, n in zip(left, right, COUNTS):
        if x is None or y is None:
            missing += n
            diff.append(None)
        else:
            diff.append(x-y)
        ratio = Q(x, y) if x and y else None
        log = _ln(ratio) if ratio is not None else None
        ratios.append(ratio)
        logs.append(_bp(log))
        contributions.append(_bp(log*n/9) if log is not None else None)

    money = mean = None
    thresholds = [None]*3
    if not missing:
        money = str(Q(sum(v*n for v, n in zip(diff, COUNTS)), 9))
    if None not in ratios:
        # Логарифм точного произведения равен сумме вкладов до округления
        joint = prod(r**n for r, n in zip(ratios, COUNTS))
        mean = _bp(_ln(joint)/9)
        thresholds = [_threshold(ratios, j) for j in range(3)]
    return dict(log_bp=logs, contribution_bp=contributions, diff_micro=diff,
                expected_log_diff_bp=mean, expected_diff_micro=money,
                missing_mass=str(Q(missing, 9)), critical_mass=thresholds)


def process(request) -> dict:
    if not isinstance(request, dict) or request.get("op") != "log_attribution":
        return {"status": "STOP", "reason": "нужна операция log_attribution"}
    if "terminal_micro" not in request:
        return {"status": "UNKNOWN", "reason": "нет terminal_micro"}
    accounts = request["terminal_micro"]
    if not isinstance(accounts, dict) or set(accounts) != {"H", "B", "M"}:
        return {"status": "STOP", "reason": "terminal_micro требует ключи H, B, M"}
    for m in "HBM":
        row = accounts[m]
        if not isinstance(row, list) or len(row) != 3:
            return {"status": "STOP", "reason": f"terminal_micro.{m} требует список из трех записей"}
        for j, v in enumerate(row):
            if v is not None and (type(v) is not int or v < 0):
                return {"status": "STOP",
                        "reason": f"terminal_micro.{m}[{j}] требует целое >= 0 или null"}
    with localcontext(Context(prec=96, rounding=ROUND_HALF_EVEN)):
        pairs = {k: _pair(accounts[k[0]], accounts[k[2]]) for k in KEYS}
    return {"status": "OK", "pairs": pairs}
