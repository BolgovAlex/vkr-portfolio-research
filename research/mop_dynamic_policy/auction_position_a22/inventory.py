"""Проверка количества доступных бумаг в одной цепочке сохраненных заявок"""

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Optional


ZERO = Fraction(0)
EMPTY = (ZERO, ZERO)


def _add(left, right):
    return tuple(
        a + b if a is not None and b is not None else None
        for a, b in zip(left, right)
    )


def _scale(bounds, ratio):
    return tuple(value * ratio if value is not None else None for value in bounds)


def _minimum(left, right):
    if left is None:
        return right
    return left if right is None else min(left, right)


def _whole(value, unbounded):
    if value is None:
        return unbounded
    return max(0, value // 1)


def conditional_quantity(order, fill, volume, bp):
    """Подписанный лот по потолку с учетом архивного исполнения"""
    if bp not in (1, 10):
        raise ValueError(f"Недопустимый потолок {bp}")
    if type(order) is not int or not order or type(fill) is not int:
        raise ValueError("Заявка и исполнение должны быть целыми, заявка ненулевая")
    if abs(fill) > abs(order) or order * fill < 0:
        raise ValueError("Архивное исполнение не согласуется с исходной заявкой")
    if volume is not None and (type(volume) is not int or volume < 0):
        raise ValueError("Объем должен быть неотрицательным целым числом или UNKNOWN")
    if volume is None:
        return min(ZERO, Fraction(fill)), max(ZERO, Fraction(fill))
    magnitude = min(abs(fill), volume * bp // 10000)
    shares = Fraction(-magnitude if fill < 0 else magnitude)
    return shares, shares


def _sale_sizes(quantity):
    return max(ZERO, -quantity[1]), max(ZERO, -quantity[0])


def _shortfall(available, sale):
    lo, hi = sale
    return (
        max(ZERO, lo - _whole(available[1], hi)),
        max(ZERO, hi - _whole(available[0], ZERO)),
    )


def _deficit(balance):
    lo, hi = balance
    return (
        ZERO if hi is None else max(ZERO, -hi),
        None if lo is None else max(ZERO, -lo),
    )


def _limit_sale(available, sale, integral):
    lo, hi = available
    sell_lo, sell_hi = sale
    filled_lo = min(sell_lo, _whole(lo, ZERO))
    filled_hi = min(sell_hi, _whole(hi, sell_hi))
    remaining_lo = max(ZERO, lo - sell_hi)
    if lo == hi:
        return (-filled_hi, -filled_lo), (lo - filled_hi, hi - filled_lo)
    if hi is None:
        remaining_hi = None
    elif integral or sell_lo == 0 or lo >= sell_lo:
        remaining_hi = max(ZERO, hi - sell_lo)
    else:
        # При дробном остатке у целого порога может остаться почти одна акция
        remaining_hi = min(hi, max(Fraction(1), hi - sell_lo))
    return (-filled_hi, -filled_lo), (remaining_lo, remaining_hi)


@dataclass
class _Ledger:
    mechanical: tuple
    controlled: tuple
    integral: bool
    pending: dict = field(default_factory=dict)
    uncertain_delivery: Fraction = ZERO
    next_session_uncertain: Fraction = ZERO
    first_gap_date: str = ""
    first_gap_reason: str = ""
    exact_prefix_min: Optional[Fraction] = None
    basis_changes: list = field(default_factory=list)

    def first_gap(self, day, reason):
        if not self.first_gap_reason:
            self.first_gap_date = day
            self.first_gap_reason = reason

    def begin(self, day, basis):
        ratio, reason = basis
        exposure = (
            self.mechanical != EMPTY or self.controlled != EMPTY
            or self.pending or self.uncertain_delivery or self.next_session_uncertain
        )
        if exposure and ratio is None:
            self.first_gap(day, reason or "unproven_basis")
            self.mechanical = None, None
            self.controlled = ZERO, None
            self.integral = False
            self.pending.clear()
            self.uncertain_delivery = self.next_session_uncertain = ZERO
        elif ratio is not None:
            if not isinstance(ratio, (Fraction, int)) or ratio <= 0:
                raise ValueError(f"Не подтвержден множитель основы на {day}")
            if exposure and ratio != 1:
                self.mechanical = _scale(self.mechanical, ratio)
                self.controlled = _scale(self.controlled, ratio)
                self.pending = {when: _scale(shares, ratio) for when, shares in self.pending.items()}
                self.uncertain_delivery *= ratio
                self.next_session_uncertain *= ratio
                self.integral = self.integral and Fraction(ratio).denominator == 1
                self.basis_changes.append((day, Fraction(ratio)))
        delivered = self.pending.pop(day, EMPTY)
        self.mechanical = _add(self.mechanical, delivered)
        self.controlled = _add(self.controlled, delivered)
        self.uncertain_delivery += self.next_session_uncertain
        self.next_session_uncertain = ZERO
        self.observe_minimum()

    def observe_minimum(self):
        if not self.first_gap_reason:
            lower, upper = self.mechanical
            if lower is None or lower != upper or self.uncertain_delivery:
                raise ValueError("Для точного префикса требуется известный остаток")
            self.exact_prefix_min = _minimum(self.exact_prefix_min, lower)

    def available(self):
        uncertain = ZERO, self.uncertain_delivery
        return _add(self.mechanical, uncertain), _add(self.controlled, uncertain)

    def buy(self, quantity, day, delivery, days):
        if delivery is None:
            self.first_gap(day, "unknown_delivery")
            self.next_session_uncertain += quantity[1]
        else:
            if delivery <= day or delivery <= days[-1] and delivery not in days:
                raise ValueError(f"Некорректная сессия поставки {delivery} для {day}")
            self.pending[delivery] = _add(self.pending.get(delivery, EMPTY), quantity)

    def sell(self, quantity, stock):
        self.mechanical = _add(self.mechanical, quantity)
        execution, after = _limit_sale(stock, _sale_sizes(quantity), self.integral)
        if self.uncertain_delivery:
            # Остаток от покупок без даты может поступить в следующий день
            lo, hi = self.controlled
            self.controlled = max(ZERO, lo + quantity[0]), _minimum(hi, after[1])
        else:
            self.controlled = after
        return execution, after


def run_chain(rows, days, basis, opening, timing, bp):
    """Пройти зафиксированные заявки одного выпуска и одной книги по сессиям

    В интервале None означает бесконечную сторону. После пробела выводятся
    границы количества. Точность префикса после пробела не восстанавливается
    """
    if timing not in ("lag", "execution") or bp not in (1, 10):
        raise ValueError(f"Неподдерживаемый режим {timing} {bp}")
    days = list(days)
    if not days or days != sorted(set(days)):
        raise ValueError("Требуются уникальные даты сессий в календарном порядке")
    day_set = set(days)
    openings = (ZERO, None) if opening is None else (Fraction(opening), Fraction(opening))
    if openings[0] < 0:
        raise ValueError("Начальный доступный остаток должен быть неотрицательным")
    ledger = _Ledger(openings, openings, opening is not None and openings[0].denominator == 1)
    if opening is None:
        ledger.first_gap(days[0], "unknown_opening")
    ledger.observe_minimum()

    by_day = {}
    identity = None
    for row in rows:
        day = row["execution"]
        key = row["year"], row["book"], row["security_id"]
        if identity is None:
            identity = key
        if key != identity or day in by_day or day not in day_set or row["signal"] >= day:
            raise ValueError(f"Некорректный ключ заявки {key} {day}")
        by_day[day] = row

    output = []
    for day in days:
        ledger.begin(day, basis.get(day, (None, "missing_daily_basis")))
        row = by_day.get(day)
        if row is None:
            continue
        volume = row[f"{timing}_volume"]
        quantity = conditional_quantity(row["signed_order"], row["archived_fill"], volume, bp)
        before, control_before = ledger.available()
        if volume is None and row["archived_fill"]:
            ledger.first_gap(day, f"unknown_{timing}_volume")
        shortfall = EMPTY
        limit_fill, control_after = quantity, control_before
        if quantity[1] > 0:
            ledger.buy(quantity, day, row["delivery"], days)
        elif quantity[0] < 0:
            shortfall = _shortfall(before, _sale_sizes(quantity))
            limit_fill, control_after = ledger.sell(quantity, control_before)
        after, _ = ledger.available()
        ledger.observe_minimum()
        output.append({
            **row, "timing": timing, "bp": bp,
            "conditional_quantity": quantity,
            "mechanical_before": before, "mechanical_after": after,
            "control_before": control_before, "control_after": control_after,
            "control_fill": limit_fill,
            "mechanical_deficit": _deficit(after), "sale_shortfall": shortfall,
            "violation_status": ("guaranteed" if shortfall[0] else
                                 "possible" if shortfall[1] else "none"),
            "exact": not ledger.first_gap_reason,
            "gap_date": ledger.first_gap_date, "gap_reason": ledger.first_gap_reason,
            "exact_prefix_min": ledger.exact_prefix_min,
            "basis_changes": tuple(ledger.basis_changes),
        })
        ledger.basis_changes.clear()
    return output
