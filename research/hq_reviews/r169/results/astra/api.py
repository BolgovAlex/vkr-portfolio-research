"""Сертификат максимума ES95 по всем вероятностным смесям H и B"""

from collections import Counter
from fractions import Fraction as Q

from r169 import feed

TAIL = Q(1, 20)
HALF = Q(1, 2)


def _law(values, t):
    """Значение функции риска, массы строго выше и не ниже порога"""
    n = len(values)
    feed.require(n > 0, "STOP - пустой закон")
    above = [v for v in values if v > t]
    mass = Q(len(above), n)
    excess = sum((v - t for v in above), feed.ZERO)
    return t + excess / (n * TAIL), mass, mass + Q(values.count(t), n)


def _weights(h, b, t):
    """Пересечение условий активности и двух нестрогих ограничений на массу"""
    fh, gh, eh = _law(h, t)
    fb, gb, eb = _law(b, t)
    lo = feed.ONE if fh > fb else feed.ZERO
    hi = feed.ZERO if fb > fh else feed.ONE
    # Значения каждой линейной невязки при весе H, равном нулю и единице
    for at_b, at_h in ((gb - TAIL, gh - TAIL), (TAIL - eb, TAIL - eh)):
        if at_h == at_b:
            feed.require(at_b <= 0, "STOP - недостижимая масса хвоста")
        elif at_h > at_b:
            hi = min(hi, -at_b / (at_h - at_b))
        else:
            lo = max(lo, -at_b / (at_h - at_b))
    feed.require(lo <= hi, "STOP - нет достигающей смеси")
    return max(fh, fb), lo, hi


def _atoms(h, b):
    """Вероятности одинаковых потерь суммируем отдельно для каждого закона"""
    ch, cb = Counter(h), Counter(b)
    return [
        (v, Q(ch[v], len(h)), Q(cb[v], len(b)))
        for v in sorted(ch.keys() | cb.keys(), reverse=True)
    ]


def _fill(atoms, weight):
    """Прямое заполнение верхних 5% без использования порога огибающей"""
    rest = TAIL
    total = feed.ZERO
    for loss, ph, pb in atoms:
        take = min(rest, weight * ph + (1 - weight) * pb)
        total += take * loss
        rest -= take
        if not rest:
            return total / TAIL
    raise ValueError("STOP - хвост не заполнен")


def _certificate(h, b, t, risk):
    upper, lo, hi = _weights(h, b, t)
    feed.require(upper == risk["ROBUST"], "STOP - верхняя оценка ES")
    atoms = _atoms(h, b)
    for weight in {lo, hi, (lo + hi) / 2}:
        feed.require(_fill(atoms, weight) == upper, "STOP - нижняя оценка ES")
    for key, weight in (("H", feed.ONE), ("B", feed.ZERO), ("MIX", HALF)):
        feed.require(_fill(atoms, weight) == risk[key], "STOP - заполнение хвоста")
    feed.require(
        risk["MAX"] == max(risk["H"], risk["B"])
        and upper >= max(risk["MAX"], risk["MIX"])
        and (upper == risk["MAX"]) == (lo == 0 or hi == 1)
        and (upper == risk["MIX"]) == (lo <= HALF <= hi),
        "STOP - крайние веса или равная смесь",
    )
    return lo, hi


def _check_steps(book, h, b, t, lo, hi):
    """Проверка выбранных размеров на потерях после списания комиссии"""
    risk, steps = book["risk"], book["k"]
    kr = steps["ROBUST"]
    feed.require(
        steps["MAX"] == min(steps["H"], steps["B"])
        and kr <= min(steps["MAX"], steps["MIX"]),
        "STOP - вложенность ступеней",
    )
    zero = feed.trade(book, 0)
    for key in feed.ARMS:
        k = steps[key]
        feed.require(
            feed.fits(zero, risk[key]) and feed.fits(feed.trade(book, k), risk[key])
            and (k == feed.GRID or not feed.fits(feed.trade(book, k + 1), risk[key])),
            "STOP - граница допуска",
        )
    for k in set(steps.values()):
        plan = feed.trade(book, k)
        scale, fee = plan["alpha"], plan["fee"]
        post = {arm: scale * value + fee for arm, value in risk.items()}
        scaled = _certificate(
            tuple(scale * x + fee for x in h),
            tuple(scale * x + fee for x in b),
            scale * t + fee, post,
        )
        expected = (lo, hi) if scale else (feed.ZERO, feed.ONE)
        feed.require(scaled == expected, "STOP - веса после масштабирования")
        feed.require(
            (post["ROBUST"] > feed.BUDGET) == (k > kr),
            "STOP - нарушение бюджета смеси",
        )


def _check(book):
    h, b = (book["losses"][k] for k in ("H", "B"))
    t, risk, steps = book["t"], book["risk"], book["k"]
    lo, hi = _certificate(h, b, t, risk)
    _check_steps(book, h, b, t, lo, hi)
    feed.require(min(min(h), min(b)) <= t <= max(max(h), max(b)), "STOP - порог")
    return dict(
        gap=risk["ROBUST"] > risk["MAX"],
        cut=steps["ROBUST"] < steps["MAX"],
        mix_cut=steps["ROBUST"] < steps["MIX"],
        interior=lo < 1 and hi > 0,
        equal_worst=lo <= HALF <= hi,
        between=t not in h and t not in b,
    )


def certify(rows):
    """Сводные счетчики по книгам без публикации границ и свидетелей"""
    result = {
        key: dict(active=0, gap=0, cut=0, mix_cut=0, certified=0,
                  interior=0, equal_worst=0, between=0)
        for key in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key, counts in result.items():
            counts["active"] += 1
            checks = _check(row["books"][key])
            counts["certified"] += 1
            for field, yes in checks.items():
                counts[field] += int(yes)
    return result
