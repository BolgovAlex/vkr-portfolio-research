"""Ценовые условия для фиксированных заявок в целых центах"""

from dataclasses import dataclass


def require_positive_cents(value):
    if type(value) is not int or value <= 0:
        raise ValueError('price must be a positive integer number of cents')


def limit_cents(side, mark):
    require_positive_cents(mark)
    if side == 'BUY':
        return 105 * mark // 100
    if side == 'SELL':
        return (95 * mark + 99) // 100
    raise ValueError('trade side must be BUY or SELL')


@dataclass(frozen=True)
class PriceBand:
    lower: int | None
    upper: int | None

    @property
    def empty(self):
        return self.lower is not None and self.upper is not None and self.lower > self.upper

    def evaluate(self, price_cents):
        """Проверить только переданную условную цену без доступа к источнику"""
        if price_cents is None:
            return 'UNKNOWN'
        require_positive_cents(price_cents)
        inside = (self.lower is None or price_cents >= self.lower) and (self.upper is None or price_cents <= self.upper)
        return 'PASS' if inside else 'FAIL'


def common_band(terms):
    """Пересечь ограничения книг на одну цену одного выпуска"""
    lower = upper = None
    for side, limit in terms:
        require_positive_cents(limit)
        if side == 'BUY':
            upper = limit if upper is None else min(upper, limit)
        elif side == 'SELL':
            lower = limit if lower is None else max(lower, limit)
        else:
            raise ValueError('trade side must be BUY or SELL')
    if lower is None and upper is None:
        raise ValueError('at least one price condition is required')
    return PriceBand(lower, upper)


def usd(cents):
    dollars, part = divmod(cents, 100)
    return f'{dollars}.{part:02d}'
