"""Датированная условная цена и признаки потребности в данных R86"""

from datetime import date
from decimal import Decimal, InvalidOperation


YEARS = ("2019", "2021")
PHASES = ("CLOSE", "MARK")
KEY = ("year", "signal", "date", "security_id")
PRICE_FIELDS = (*KEY, "phase", "original_cents", "valuation_cents", "recovery",
                "original_status", "original_reason", "valuation_available",
                "signal_available", "execution_available")


class Refusal(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Нужна дата ISO")
    try:
        resolved = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Нужна дата ISO") from error
    need(resolved.isoformat() == value, key, "Нужна дата ISO")
    return resolved


def row_key(row, kind):
    """Фаза или вид входят в ключ, в том числе при совпадении даты и выпуска"""
    need(isinstance(row, dict), kind, "Ожидается строка проекции")
    year, signal, code = (row.get(name, "") for name in ("year", "signal", "security_id"))
    when = row.get("date", signal if kind == "MARK" else "")
    values = year, signal, when, code
    need(all(isinstance(value, str) and value for value in values),
         kind, "Неполный ключ проекции", "UNKNOWN")
    key = "/".join((*values, kind))
    need(year in YEARS and code.strip() == code, key, "Неверный год или код выпуска")
    end = iso(when, key)
    start = iso(signal, key)
    need(f"{int(year)-1}-12-31" <= signal and start <= end and
         (when[:4] == year or when == signal == f"{int(year)-1}-12-31"),
         key, "Дата вне старта")
    need((when == signal if kind == "MARK" else when > signal), key, "Дата не соответствует фазе")
    return (*values, kind)


def number(raw, key, *, zero=False):
    minimum = 0 if zero else 1
    need(isinstance(raw, str) and raw.isascii() and raw.isdecimal()
         and int(raw) >= minimum, key, "Недопустимое целое значение")
    return int(raw)


def decimal(raw, key):
    need(isinstance(raw, str) and bool(raw), key, "Нет числового значения", "UNKNOWN")
    try:
        result = Decimal(raw)
    except InvalidOperation as error:
        raise Refusal("STOP", key, "Неверное десятичное значение") from error
    need(result.is_finite(), key, "Число должно быть конечным")
    return result


def events_for_close(original, event_rows, key):
    label = "/".join(key)
    need(isinstance(event_rows, (list, tuple)), label, "Ожидается список строк событий")
    counts = {}
    for event in event_rows:
        need(isinstance(event, dict), label, "Неверная строка события")
        kind = event.get("kind")
        need(kind in ("dividends", "splits") and row_key(event, kind)[:4] == key[:4],
             label, "Событие другого ключа")
        need(kind not in counts, label, "Повтор вида события")
        counts[kind] = number(event.get("rows"), label)
    expected = number(original.get("event_rows"), label, zero=True)
    found = sum(counts.values())
    need(found <= expected, label, "Лишние строки событий")
    need(found == expected, label, "Нет всех строк событий", "UNKNOWN")
    return counts


def cash_only_cents(original, quote, evidence, events, key):
    """Проверить допуск цены по той же строке и отдельному основанию выплаты"""
    label = "/".join(key)
    need(key[-1] == "CLOSE" and quote["reason"] == "BASIS"
         and quote.get("source_status") == "conditional_nominal_vendor_close"
         and quote.get("cash_failure") == "1" and quote.get("basis_failure") == "0",
         label, "Цена не проходит условия CASH_ONLY")
    need(decimal(quote.get("factor"), f"{label}/factor") == 1, label, "Множитель отличается от единицы")
    candidate = number(quote.get("candidate_cents"), f"{label}/candidate_cents")
    recovered = number(quote.get("conditional_cents"), f"{label}/conditional_cents")
    need(candidate == recovered, label, "Допущенная цена отличается от исходного кандидата")
    counts = events_for_close(original, events, key)
    need(counts == {"dividends": 1}, label, "Для CASH_ONLY требуется единственный дивиденд")
    need(evidence is not None, label, "Нет проекции денежного основания", "UNKNOWN")
    need(isinstance(evidence, dict), label, "Неверная строка денежного основания")
    need(row_key(evidence, evidence.get("kind", "")) == (*key[:4], "dividends"),
         label, "Денежное основание другого ключа")
    need(evidence.get("source_status") == "payment_outside_development"
         and evidence.get("cash_failure") == quote["cash_failure"]
         and evidence.get("basis_failure") == quote["basis_failure"]
         and evidence.get("scheduled") == "" and evidence.get("result") == "UNKNOWN"
         and decimal(evidence.get("rate_usd"), f"{label}/rate_usd") > 0,
         label, "Денежное основание не подтверждает CASH_ONLY")
    need(events[0].get("status") == "STOP" and events[0].get("scheduled") == "",
         label, "Денежное основание расходится с исходным событием")
    return recovered


def apply_row(cursor, phase, original, recovery=None, events=(), event_evidence=None):
    """Применить одну строку без доступа к другим датам или изменения входов"""
    try:
        need(phase in PHASES, "phase", "Неизвестная фаза")
        key = row_key(original, phase)
        label = "/".join(key)
        if cursor is not None:
            need(isinstance(cursor, (tuple, list)) and len(cursor) == 5
                 and all(isinstance(part, str) for part in cursor), "cursor", "Неверный ключ префикса")
            need(tuple(cursor) < key, label, "Повтор ключа или нарушение порядка префикса")
        if phase == "MARK":
            need(not events and event_evidence is None, label, "Дневное событие передано в MARK")

        raw, status, reason = (original.get(field) for field in ("cents", "status", "reason"))
        need(status in ("CONDITIONAL", "UNKNOWN"), label, "Неверный статус исходной цены")
        old, close = None, None
        if status == "CONDITIONAL":
            need(reason == "OK" and recovery is None, label, "Конфликт исходной цены и проекции")
            old = number(raw, f"{label}/cents")
            close = old if phase == "CLOSE" else None
            origin = "ORIGINAL"
        else:
            need(raw == "" and reason in ("ABSENT", "BASIS"), label, "Конфликт пустой исходной цены")
            need(recovery is not None, label, "Нет строки ценовой очереди", "UNKNOWN")
            need(row_key(recovery, recovery.get("kind", "")) == key and recovery.get("reason") == reason,
                 label, "Строка очереди расходится с ключом, фазой или причиной")
            origin = recovery.get("result", "")
            need(origin in ("CASH_ONLY", "UNKNOWN"), label, "Неподдержанный источник цены")
            if origin == "CASH_ONLY":
                close = cash_only_cents(original, recovery, event_evidence, events, key)
            else:
                need(recovery.get("conditional_cents") == "", label, "Диагностическая цена выдана за допустимую")

        output = dict(zip(KEY, key[:4], strict=True))
        output.update(phase=phase, original_cents=old, valuation_cents=close, recovery=origin,
                      original_status=status, original_reason=reason,
                      valuation_available=int(close is not None),
                      signal_available=int(phase == "MARK" and old is not None),
                      execution_available=int(phase == "CLOSE" and old is not None))
        return dict(status="OK", cursor=list(key), row=output, issues=[])
    except Refusal as error:
        return dict(status=error.status, cursor=cursor, row=None, issues=[error.issue])


def needs_for_case(scope, before, after):
    """Структурные следствия знаков входящего остатка и остатка после фазы"""
    phase, group = scope["phase"], scope["group"]
    first = scope["first"] == "1"
    if before and scope["incoming_possible"] == "0":
        return None, "Входящий положительный остаток исключен составом"
    if phase == "MARK":
        if before != after:
            return None, "На сигнале остаток от сделки не меняется"
        return dict(valuation_needed=0, signal_needed=int(before or group in ("NEW", "KEEP")),
                    execution_need="NONE", new_accrual_needed=0), "NO_TRADE_AT_MARK"
    if after and scope["price_possible"] == "0":
        return None, "Положительный остаток на закрытии исключен составом"
    if before != after:
        if not first or scope["order_possible"] == "0":
            return None, "Смена знака требует сделки в первой сессии окна"
        if after and group not in ("NEW", "KEEP"):
            return None, "Покупка выпуска вне текущего состава запрещена"
        execution = "REQUIRED"
    elif first and group == "EXIT" and before:
        execution = "REQUIRED"
    elif first and group in ("NEW", "KEEP"):
        execution = "POSSIBLE"
    else:
        execution = "NONE"
    return dict(valuation_needed=int(after), signal_needed=0, execution_need=execution,
                new_accrual_needed=int(before)), "FIRST_CLOSE" if first else "NO_NEW_TRADE_IN_WINDOW"
