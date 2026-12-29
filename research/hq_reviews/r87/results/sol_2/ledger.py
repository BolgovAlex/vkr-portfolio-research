"""Точная арифметика фрагмента на 100 акций и календарь открытого права"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction


KEY = ("year", "signal", "date", "security_id")
YEARS = ("2019", "2021")
SHARES = 100
CENT = 100
METHODS = {
    "CANDIDATE": "candidate_cents",
    "MEAN5": "mean5_cents",
    "MED5": "med5_cents",
    "PEERS": "peers_cents",
    "PREV": "prev_cents",
}


class Refusal(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Требуется дата ISO")
    try:
        day = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Требуется дата ISO") from error
    need(day.isoformat() == value, key, "Требуется дата ISO")
    return day


def amount(raw, key, *, price=False):
    """Пустое поле неизвестно, нулевая ставка допустима"""
    if raw == "":
        return None
    need(isinstance(raw, str), key, "Ожидается десятичная запись")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise Refusal("STOP", key, "Неверная десятичная запись") from error
    need(value.is_finite() and (value > 0 if price else value >= 0),
         key, "Величина вне допустимой области")
    return Fraction(value)


def sign(value):
    if value is None:
        return "UNKNOWN"
    if value == 0:
        return "ZERO"
    return "POSITIVE" if value > 0 else "NEGATIVE"


def fragment(previous_cents, closing_cents, rate_usd):
    """Доступность каждого слагаемого определяется отдельно"""
    opening = None if previous_cents is None else Fraction(SHARES, CENT) * previous_cents
    stock = None if closing_cents is None else Fraction(SHARES, CENT) * closing_cents
    right = None if rate_usd is None else Fraction(SHARES) * rate_usd
    total = stock + right if stock is not None and right is not None else None
    change = total - opening if total is not None and opening is not None else None
    gaps = [name for name, value in (("PREV_UNKNOWN", opening), ("CLOSE_UNKNOWN", stock),
                                    ("RATE_UNKNOWN", right)) if value is None]
    return dict(opening_usd=opening, stock_usd=stock, right_usd=right, total_usd=total,
                change_usd=change, status="UNKNOWN" if gaps else "OK",
                reason="|".join(gaps) if gaps else "OK")


def minimum_rate(previous_cents, price_cents):
    """Точное условие на неотрицательную ставку в USD на акцию"""
    cutoff = Fraction(previous_cents - price_cents, CENT)
    minimum = max(Fraction(0), cutoff)
    return dict(break_even_usd=minimum, signed_threshold_usd=cutoff,
                equality_rate_usd=cutoff if cutoff >= 0 else None,
                strict_gain_relation="GT_THRESHOLD" if cutoff >= 0 else "ALL_NONNEGATIVE",
                zero_rate_sign=sign(-cutoff), sign_at_break_even=sign(minimum - cutoff))


def right_calendar(key, right_usd, payment_scope, dates, last_close):
    """Зафиксировать номинал права по известному календарю внутри года"""
    label = "/".join(key)
    if right_usd is None or payment_scope != "OUTSIDE":
        return dict(status="UNKNOWN", reason="RATE_UNKNOWN" if right_usd is None else "PAYMENT_SCOPE_UNKNOWN",
                    rows=[])
    event_date = key[2]
    selected = [row for row in dates if event_date <= row["date"] <= last_close]
    need(selected and selected[0]["date"] == event_date and selected[-1]["date"] == last_close,
         label, "Неполный календарь права", "UNKNOWN")
    need(selected[0]["trading"] == selected[-1]["trading"] == "1"
         and all(row["year"] == key[0] for row in selected), label, "Дата вне своего календаря")
    for previous, current in zip(selected, selected[1:]):
        old, new = iso(previous["date"], label), iso(current["date"], label)
        need(new - old == timedelta(days=1), label, "Пропуск даты права", "UNKNOWN")

    common = dict(zip(KEY, key, strict=True))
    return dict(status="OK", reason="OUTSIDE", rows=[
        dict(common, calendar_date=row["date"], trading=row["trading"], settlement=row["settlement"],
             signal_day=row["signal"], starts_right=int(row["date"] == event_date),
             right_status="OPEN_CONDITIONAL", open_right_usd=right_usd, payment_scope="OUTSIDE",
             scheduled_payment_date="", due_in_period_by_plan=0,
             actual_credit_status="UNKNOWN", cash_availability="UNKNOWN")
        for row in selected
    ])


def decimal_text(value):
    """Сохранить конечные десятичные дроби без округления и с минимумом шесть знаков"""
    denominator = value.denominator
    digits = 0
    for factor in (2, 5):
        count = 0
        while denominator % factor == 0:
            denominator //= factor
            count += 1
        digits = max(digits, count)
    need(denominator == 1, "decimal", "Ожидается конечная десятичная дробь")
    return format(value, f".{max(6, digits)}f")
