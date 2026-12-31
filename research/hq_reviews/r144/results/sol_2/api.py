"""Разложение одного перехода из сохраненного состояния M"""

from dataclasses import dataclass
from math import fsum, isfinite, log, log1p


CONTROLS = ("by_H", "H", "B", "M")
POLICIES = ("mix", *CONTROLS)
FIELDS = ("cost", "exposure", "composition", "total", "downside")
TOL = 1e-10


@dataclass(frozen=True)
class Leg:
    capital: float
    share: float
    stock_return: float
    factor: float

    @property
    def downside(self):
        return max(0.0, 1 - self.factor)


def _leg(point, returns, factor):
    x, capital = point["x"], point["A"]
    if not isfinite(capital) or not 0 < capital <= 1:
        raise ValueError("Капитал после затрат")
    if any(not isfinite(amount) or amount < 0 for amount in x):
        raise ValueError("Стоимость позиции")
    equity = fsum(x)
    if equity > capital + TOL:
        raise ValueError("Отрицательная касса")
    changes = []
    for amount, rate in zip(x, returns, strict=True):
        if amount == 0:
            continue
        if rate is None or not isfinite(rate) or rate < -1:
            raise ValueError("Исход удерживаемой бумаги")
        changes.append(amount * rate)
    if not isfinite(factor) or factor <= 0 or abs(fsum((capital, *changes)) - factor) > TOL:
        raise ValueError("Сверка множителя")
    return Leg(capital, equity / capital, fsum(changes) / equity if equity else 0.0, factor)


def _legs(row):
    return {arm: _leg(row["points"][arm], row["r"], row["g"][arm]) for arm in ("H", "B", "M")}


def _actions(row):
    mix, by_h = row["choice"]["mix"], row["choice"]["H"]
    if mix not in ("H", "B") or by_h not in ("H", "B"):
        raise ValueError("Выбор до исхода")
    return dict(mix=mix, by_H=by_h, H="H", B="B", M="M")


def _effects(left, right):
    ql, qr = left.share, right.share
    # Какой бы порядок ни был выбран, пустой корзине не приписывается эффект состава
    rl = left.stock_return if ql else right.stock_return
    rr = right.stock_return if qr else left.stock_return
    old, share_first = log1p(qr * rr), log1p(ql * rr)
    stocks_first, new = log1p(qr * rl), log1p(ql * rl)
    exposure = fsum((share_first - old, new - stocks_first)) / 2
    composition = fsum((stocks_first - old, new - share_first)) / 2
    cost = log(left.capital) - log(right.capital)
    total = log(left.factor) - log(right.factor)
    if abs(fsum((cost, exposure, composition)) - total) > TOL:
        raise ValueError("Декомпозиция не сходится")
    return dict(cost=cost, exposure=exposure, composition=composition,
                total=total, downside=left.downside - right.downside)


def _average(effects):
    size = len(effects)
    if not size:
        raise ValueError("Нет общих месяцев")
    means = {k: fsum(item[k] for item in effects) / size for k in FIELDS}
    if abs(fsum(means[k] for k in FIELDS[:3]) - means["total"]) > TOL:
        raise ValueError("Декомпозиция средних не сходится")
    return means


def attribution(rows, control):
    """Средние компоненты mix минус control в долях и натуральных логарифмах"""
    if control not in CONTROLS:
        raise ValueError("Контроль")
    effects = []
    for row in rows:
        actions = _actions(row)
        legs = _legs(row)
        effects.append(_effects(legs[actions["mix"]], legs[actions[control]]))
    return _average(effects)
