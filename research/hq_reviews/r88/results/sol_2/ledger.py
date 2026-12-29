"""Денежное требование на 100 акций, условное зачисление и касса на открытии"""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction


KEY = ("year", "signal", "date", "security_id")
YEARS = ("2019", "2021")
SHARES = 100
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"
NO_DECISION = "NO_DECISION"


class Refusal(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Ожидается дата ISO")
    try:
        day = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Неверная дата ISO") from error
    need(day.isoformat() == value, key, "Неверная дата ISO")
    return day


def amount(raw, key, *, positive=False, signed=False):
    """Точное десятичное значение. Пустое поле остается неизвестным"""
    if raw == "":
        return None
    need(isinstance(raw, str), key, "Ожидается десятичная запись")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise Refusal("STOP", key, "Неверная десятичная запись") from error
    need(value.is_finite() and (signed or (value > 0 if positive else value >= 0)),
         key, "Величина вне допустимой области")
    return Fraction(value)


def sign(value):
    if value is None:
        return UNKNOWN
    if value == 0:
        return "ZERO"
    return "POSITIVE" if value > 0 else "NEGATIVE"


def subtract(left, right):
    return left - right if left is not None and right is not None else None


def decimal_text(value):
    """Конечные дроби точно, периодические до девяти знаков при выводе"""
    rest = value.denominator
    digits = 0
    for factor in (2, 5):
        count = 0
        while rest % factor == 0:
            rest //= factor
            count += 1
        digits = max(digits, count)
    return format(value, f".{max(6, digits)}f") if rest == 1 else format(value, ".9f")


@dataclass(frozen=True)
class Calendar:
    year: str
    days: tuple[str, ...]
    trading: tuple[str, ...]
    signals: tuple[str, ...]


def dates_for_payment(calendar, event_date, pay, key):
    """Закрытие не ранее срока и первое строго более позднее открытие"""
    if pay in ("", UNKNOWN):
        return UNKNOWN, UNKNOWN
    if pay == OUTSIDE:
        return OUTSIDE, OUTSIDE
    iso(pay, key)
    need(event_date <= pay <= calendar.days[-1], key, "Срок вне фрагмента")
    trading = calendar.trading
    close_index = bisect_left(trading, pay)
    if close_index == len(trading):
        return OUTSIDE, OUTSIDE
    open_index = close_index + 1
    return trading[close_index], trading[open_index] if open_index < len(trading) else OUTSIDE


def project_claim(calendar, event_date, model_rate_usd, pay):
    """Вернуть правовую сумму, остатки на конец дня и кассу на сигналах одного фрагмента"""
    label = f"{calendar.year}/{event_date}"
    need(event_date in calendar.trading[1:], label, "Дата права вне торговой части старта")
    need(model_rate_usd is None or isinstance(model_rate_usd, (int, Fraction))
         and type(model_rate_usd) is not bool and model_rate_usd >= 0,
         label, "Ставка должна быть неотрицательной точной величиной")
    nominal = None if model_rate_usd is None else SHARES * Fraction(model_rate_usd)
    paid_close, available_open = dates_for_payment(calendar, event_date, pay, label)
    timeline, signals = [], []
    trade_days = set(calendar.trading)
    signal_days = set(calendar.signals)
    end_date = f"{calendar.year}-12-31"
    for when in calendar.days[bisect_left(calendar.days, event_date):]:
        if when > end_date:
            break
        trading = when in trade_days
        if nominal is None or paid_close == UNKNOWN:
            plan_right = plan_cash = None
        else:
            settled = paid_close != OUTSIDE and paid_close <= when
            plan_right, plan_cash = (0, nominal) if settled else (nominal, 0)
            need(plan_right + plan_cash == nominal, f"{label}/{when}", "Нарушена сумма права и кассы")
        if not trading or nominal is None:
            available = None
        elif available_open == UNKNOWN:
            available = 0 if when == event_date else None
        else:
            available = nominal if available_open != OUTSIDE and available_open <= when else 0
        hold_cash = None if nominal is None else 0
        row = dict(
            calendar_date=when, trading=int(trading), signal_day=int(when in signal_days),
            plan_right_usd=plan_right, plan_cash_close_usd=plan_cash, plan_cash_open_usd=available,
            hold_right_usd=nominal, hold_cash_close_usd=hold_cash,
            hold_cash_open_usd=hold_cash if trading else None,
            plan_status=UNKNOWN if plan_right is None else "OK",
        )
        timeline.append(row)
        if when in signal_days:
            signals.append(dict(
                decision_date=when, plan_cash_open_usd=available, hold_cash_open_usd=hold_cash,
                cash_difference_usd=subtract(available, hold_cash), immediate_cash_usd=nominal,
                immediate_minus_plan_usd=subtract(nominal, available),
                immediate_minus_hold_usd=subtract(nominal, hold_cash),
                status=UNKNOWN if available is None else "OK",
            ))

    first = signals[0] if signals else None
    event_row = timeline[0]
    plan_rights = [row["plan_right_usd"] for row in timeline]
    known_days = all(value is not None for value in plan_rights)
    return dict(
        right_usd=nominal, paid_close=paid_close, available_open=available_open,
        next_signal=first["decision_date"] if first else NO_DECISION,
        at_next_signal_usd=first["plan_cash_open_usd"] if first else None,
        next_signal_status=first["status"] if first else NO_DECISION,
        hold_at_next_signal_usd=first["hold_cash_open_usd"] if first else None,
        immediate_error_at_next_signal_usd=first["immediate_minus_plan_usd"] if first else None,
        event_cash_open_usd=event_row["plan_cash_open_usd"],
        event_cash_close_usd=event_row["plan_cash_close_usd"],
        immediate_error_on_event_usd=subtract(nominal, event_row["plan_cash_open_usd"]),
        immediate_error_vs_event_close_usd=subtract(nominal, event_row["plan_cash_close_usd"]),
        plan_right_days=sum(value > 0 for value in plan_rights) if known_days else None,
        hold_right_days=sum(nominal > 0 for _ in timeline) if nominal is not None else None,
        plan_usd_days=sum(plan_rights) if known_days else None,
        hold_usd_days=nominal * len(timeline) if nominal is not None else None,
        timeline=timeline, signals=signals,
    )
