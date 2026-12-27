"""R73 Astra. Одна бумага, две равновероятные доходности, старт в деньгах"""

from fractions import Fraction as Q

ISSUE = Q(1, 10)
TOTAL = Q(4, 5)
BPS = 10_000
MICRO_PER_CENT = 10_000


def ceiling(fee):
    """Потолки применяются к стоимости после комиссии"""
    return min(limit/(1+limit*fee) for limit in (ISSUE, TOTAL))


def optimum(a, b, upper):
    """Чистые доходности a > b, положительные множители на [0, upper]"""
    if a+b <= 0:
        return Q(0), "ZERO"
    if a+b+2*a*b*upper >= 0:
        return upper, "CAP"
    return -(a+b)/(2*a*b), "INNER"


def process(request) -> dict:
    if not isinstance(request, dict) or request.get("op") != "target":
        return {"status": "STOP", "reason": "нужна операция target"}
    fields = ("bp", "up_bp", "down_bp", "capital_micro", "price_cents")
    data = tuple(request.get(k) for k in fields)
    if any(v is not None and type(v) is not int for v in data):
        return {"status": "STOP", "reason": "нужны целые значения"}
    bp, up, down, capital, price = data
    if bp is not None and bp not in (3, 10):
        return {"status": "STOP", "reason": "неизвестный тариф"}
    if ((down is not None and down <= -BPS) or (up is not None and up <= -BPS+1)
            or (up is not None and down is not None and up <= down)):
        return {"status": "STOP", "reason": "нужно up_bp > down_bp > -10000"}
    if any(v is not None and v <= 0 for v in (capital, price)):
        return {"status": "STOP", "reason": "капитал и цена должны быть положительными"}
    if bp is None or up is None or down is None or capital is None or price is None:
        return {"status": "UNKNOWN", "reason": "нет одного из параметров цели"}
    fee = Q(bp, BPS)
    x, boundary = optimum(Q(up-bp, BPS), Q(down-bp, BPS), ceiling(fee))
    shares = (capital*x)//(price*MICRO_PER_CENT)
    return dict(status="OK", x=str(x), shares=shares, boundary=boundary)
