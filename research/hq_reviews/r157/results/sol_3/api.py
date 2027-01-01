"""Переводы в целых центах при трех ограничениях риска"""

from fractions import Fraction


CENTS = 10_000_000


def transfer(z):
    """Перевод и внешний денежный остаток в центах"""
    if not isinstance(z, (int, Fraction)) or not 0 <= z <= 1:
        raise ValueError("Нужна точная доля от 0 до 1")
    exact = z * CENTS
    amount = exact.numerator // exact.denominator
    return amount, CENTS - amount


def cash(rows):
    """Счетчики одной книги после округления вниз"""
    counts = dict(changed=0, peak=0, over_r=0, over_d=0, cent=0)
    for row in rows:
        r, s, d, cap = (transfer(row[key])[0] for key in ("z_r", "z_s", "z_d", "cap_d"))
        counts["changed"] += r != d
        counts["peak"] += s != d
        counts["over_r"] += r > cap
        counts["over_d"] += d > cap
        # Для целой суммы m сравнения m > N × cap_d и m > floor(N × cap_d) совпадают
        counts["cent"] += d < CENTS and d + 1 > cap
    return counts
