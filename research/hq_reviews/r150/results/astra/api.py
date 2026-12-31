"""Точная правая граница для целых покупок при заданных продажах"""

from fractions import Fraction as Q

from r150 import feed


def frontier(row, arm):
    """Вернуть последний допустимый вектор позиций и его интервал"""
    plan = row["plans"][arm]
    if plan["status"] not in feed.USABLE:
        return None
    target = plan["n"]
    buys = [(i, n - m) for i, (n, m) in enumerate(zip(target, row["m"], strict=True))
            if n > m]

    def allowed(n):
        return min(feed.scores(row, n, short=True).values()) >= 0

    if allowed(target):
        return dict(status="KEEP", n=target, lo=Q(int(bool(buys))), hi=Q(1), closed=True)

    empty = feed.scale(row, target, Q(0))
    if not buys or not allowed(empty):
        return dict(status="STOP", n=None, lo=None, hi=None, closed=None)

    # Между разными порогами j/b расстояние не меньше 1 / max(b)²
    size = max(b for _, b in buys) ** 2
    left, right = 0, size
    last = empty
    while right - left > 1:
        mid = (left + right) // 2
        trial = feed.scale(row, target, Q(mid, size))
        if allowed(trial):
            left, last = mid, trial
        else:
            right = mid

    lo = max(Q(last[i] - row["m"][i], b) for i, b in buys)
    hi = min(Q(last[i] - row["m"][i] + 1, b) for i, b in buys)
    return dict(status="TRIM", n=last, lo=lo, hi=hi, closed=False)
