"""Вымышленные двухисходные примеры без поиска по параметрам или лотам"""

from fractions import Fraction as Q

from adapter import BPS, ISSUE, TOTAL, ceiling, optimum, process
from binding import LABEL, RATES, START_USD, require

PRICE = 100
CASES = (
    ("COMMON", 606, -594, START_USD),
    ("FLOOR_ZERO", 4011, -3989, START_USD),
    ("SAME_LOT", 100, 20, START_USD),
    ("CAP_LOT", 100, 20, 100_005),
    ("ZERO_TOUCH", 603, -597, START_USD),
    ("BOTH_NEGATIVE", -100, -200, START_USD),
    ("ONE_ZERO", 10, -5, START_USD),
)
HOLD = (
    ("BUY", 1010, -990, Q(1, 20)),
    ("SELL", 1000, -1000, Q(1, 20)),
    ("ROUND_HOLD", 1008, -992, Q(1, 20)),
    ("TOUCH", 2000, -2000, Q(1, 40)),
    ("ACTIVE_CAP", 1030, -970, Q(1, 10)),
)


def request(bp, up=606, down=-594, capital=START_USD) -> dict:
    return dict(op="target", bp=bp, up_bp=up, down_bp=down,
                capital_micro=capital*10**6, price_cents=PRICE*100)


def slope(x, a, b):
    return (a/(1+a*x)+b/(1+b*x))/2


def targets():
    result = []
    for case, up, down, capital in CASES:
        for bp in RATES:
            fee = Q(bp, BPS)
            q = request(bp, up, down, capital)
            response = process(q)
            require(response["status"] == "OK", case)
            x, count = Q(response["x"]), response["shares"]
            upper = ceiling(fee)
            a, b = Q(up-bp, BPS), Q(down-bp, BPS)
            actual = Q(count*PRICE, capital)
            lot = Q(PRICE, capital)
            derivative = slope(x, a, b)
            require(0 <= actual <= x < actual + lot and x <= ISSUE*(1-fee*x)
                    and x <= TOTAL*(1-fee*x), "лот или предел")
            require((x == 0 and derivative <= 0) or (x == upper and derivative >= 0)
                    or (0 < x < upper and derivative == 0), "условие максимума")
            require((count > 0) == (lot <= upper and slope(lot, a, b) >= 0), "первый лот")
            result.append(dict(
                source=LABEL, case=case, bp=bp, up_bp=up, down_bp=down,
                start_usd=capital, price_usd=PRICE, fee=fee, mean_bp=Q(up+down, 2),
                upper=upper, slope_zero=slope(Q(0), a, b), slope_cap=slope(upper, a, b),
                slope_lot=slope(lot, a, b), slope_x=derivative, boundary=response["boundary"],
                x=x, continuous_shares=x/lot, shares=count, remainder=x/lot-count,
                lot_share=actual, fee_continuous_usd=fee*x*capital, fee_continuous_share=fee*x,
                fee_lot_usd=fee*actual*capital, fee_lot_share=fee*actual))
    return result


def changes(rows):
    out = []
    for left, right in zip(rows[::2], rows[1::2], strict=True):
        require((left["bp"], right["bp"]) == RATES and left["case"] == right["case"], "пара")
        diff = left["continuous_shares"] - right["continuous_shares"]
        rounding = right["remainder"] - left["remainder"]
        lots = left["shares"] - right["shares"]
        require(diff+rounding == lots, "разложение округления")
        out.append(dict(source=LABEL, case=left["case"], bp_from=3, bp_to=10,
                        continuous_drop=diff, rounding_term=rounding, shares_drop=lots,
                        residual=lots-diff-rounding))
    return out


def holding(case, up, down, h, bp) -> dict:
    """h и x нормированы на капитал до комиссии. В этой иллюстрации h допустимо"""
    require(0 < h <= ISSUE and up > down > -BPS and bp in RATES, "условия удержания")
    a, b, fee = Q(up, BPS), Q(down, BPS), Q(bp, BPS)
    mean = (a+b)/2
    k = (mean + h*a*b)/(1 + h*mean)
    left = ((a+fee)/(1+h*a) + (b+fee)/(1+h*b))/2
    right = ((a-fee)/(1+h*a) + (b-fee)/(1+h*b))/2
    weight = (1+h*mean)/((1+h*a)*(1+h*b))
    require(left == weight*(k+fee) and right == weight*(k-fee), "производные")
    upper = (1 + fee*h)*ceiling(fee)
    if right > 0 and h < upper:
        action = "BUY"
        z, _ = optimum(a-fee, b-fee, ceiling(fee))
        x = z*(1+fee*h)
    elif left < 0:
        action = "SELL"
        scale = 1-fee*h
        z, _ = optimum(a+fee, b+fee, h/scale)
        x = z*scale
    else:
        x = h
        action = "HOLD_CAP" if h == upper and right > 0 else (
            "HOLD_TOUCH" if k in (-fee, fee) else "HOLD_STRICT")
    fee_share = fee*abs(x-h)
    require(0 <= x <= ISSUE*(1-fee_share) and x <= TOTAL*(1-fee_share), "нарушен потолок")
    require((x > h) == (action == "BUY") and (x < h) == (action == "SELL"), "сторона")
    units = Q(START_USD, PRICE)
    require((h*units).denominator == 1, "дробная стартовая позиция")
    lots, initial = int(x*units), int(h*units)
    lot_cost = abs(lots-initial)*PRICE*fee
    return dict(source=LABEL, case=case, bp=bp, up_bp=up, down_bp=down, start_usd=START_USD,
                price_usd=PRICE, h=h, upper=upper, left=left, right=right,
                trigger_bp=BPS*k, hold_margin_bp=bp-abs(k)*BPS,
                continuous_action=action, x=x, continuous_shares=x*units,
                initial_shares=initial, target_shares=lots, change_shares=lots-initial,
                fee_continuous_usd=fee_share*START_USD, fee_continuous_share=fee_share,
                fee_lot_usd=lot_cost, fee_lot_share=lot_cost/START_USD)


def holds():
    return [holding(*case, bp) for case in HOLD for bp in RATES]


def examples():
    good = request(3)
    unknown = dict(request(10), capital_micro=None)
    bad = dict(request(10), down_bp=606)
    return [dict(source=LABEL, request=q, response=process(q)) for q in (good, unknown, bad)]


def equalities():
    """Рациональные чистые доходности для проверки касания вне целочисленного API"""
    out = []
    for bp in RATES:
        upper = ceiling(Q(bp, BPS))
        d = Q(1, 10)
        for label, a, b in (("LEFT", d, -d), ("RIGHT", d/(1-2*d*upper), -d)):
            x, boundary = optimum(a, b, upper)
            derivative = slope(x, a, b)
            require(derivative == 0 and x == (0 if label == "LEFT" else upper),
                    "касание на неверной границе")
            out.append(dict(source=LABEL, case=label, bp=bp, net_up=a, net_down=b,
                            upper=upper, x=x, slope=derivative, boundary=boundary))
    return out
