"""Денежная сверка целых заявок в долях входящего счета"""

from fractions import Fraction as Q


ZERO = Q(0)
FEE = Q(1, 1000)


def cash(row, arm, n=None):
    """Вернуть кассу сейчас и после расчета при двух сценариях продаж"""
    plan = row["plans"][arm]
    if plan["status"] in ("INACTIVE", "UNKNOWN", "STOP"):
        return None
    if plan["status"] not in ("FULL", "PARTIAL"):
        raise ValueError("PLAN_STATUS")
    target = plan["n"] if n is None else n

    held = buys = sales = withheld = ZERO
    for m, k, z in zip(row["m"], target, row["z"], strict=True):
        if type(m) is not int or type(k) is not int or min(m, k) < 0:
            raise ValueError("SHARE_COUNT")
        if m == k == 0:
            continue
        if z is None or z <= 0:
            raise ValueError("MISSING_MARK")
        held += m * z
        if k > m:
            buys += (k - m) * z
        elif k < m:
            sales += (m - k) * z
            withheld += z

    exit_value = row["e"]
    free = 1 - exit_value - held - (1 + FEE) * buys
    exit_net = (1 - FEE) * exit_value
    current_net = (1 - FEE) * sales
    settled = free + exit_net + current_net
    short_settled = free + exit_net + (1 - FEE) * (sales - withheld)
    return dict(
        free=free, locked=free - row["residue"], settled=settled, short_settled=short_settled,
        exit_required=exit_value > 0,
    )
