"""Денежный перевод на учебном счете и точная проверка VaR95"""

from fractions import Fraction


CENTS = 10_000_000
LIMIT = Fraction(1, 4)


def transfer(z, *, round_up=False):
    """Перевод и внешний остаток в целых центах"""
    if not isinstance(z, (int, Fraction)) or not 0 <= z <= 1:
        raise ValueError("Доля перевода должна быть точной и принадлежать отрезку от 0 до 1")
    exact = z * CENTS
    amount, remainder = divmod(exact.numerator, exact.denominator)
    if round_up and remainder:
        amount += 1
    return amount, CENTS - amount


def risk(amount, quantile):
    """Квантиль потери всего капитала в долях и в USD"""
    return Fraction(amount, CENTS) * quantile, Fraction(amount, 100) * quantile


def cash(rows):
    """Счетчики переводов и превышений порога для одной книги"""
    totals = dict(changed_cents=0, over_i=0, over_r=0, ceil_over=0)
    for row in rows:
        zi, zr, q = row["z_i"], row["z_r"], row["q_max"]
        if not isinstance(q, (int, Fraction)) or zr > zi:
            raise ValueError("Нарушена точность квантиля или порядок долей")
        i, _ = transfer(zi)
        r, _ = transfer(zr)
        r_up, _ = transfer(zr, round_up=True)
        totals["changed_cents"] += i != r
        totals["over_i"] += i * q > LIMIT * CENTS
        totals["over_r"] += r * q > LIMIT * CENTS
        totals["ceil_over"] += r_up * q > LIMIT * CENTS
    return totals
