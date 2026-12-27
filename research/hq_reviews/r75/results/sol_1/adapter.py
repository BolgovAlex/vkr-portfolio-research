"""Подготовить собственный срез к проверке отметок сигнала"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation


CENT_MICRO = 10_000
ORDINALS = frozenset(str(n) for n in range(1, 17))
SYNTHETIC_ID = re.compile(r"SYNTHETIC_(?:0[1-9]|[1-9][0-9]+)")


class InputIssue(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.status = status


def require(condition, reason):
    if not condition:
        raise InputIssue(reason)


def integer(value: object, minimum: int, key: str) -> int:
    if type(value) is not int or value < minimum:
        raise InputIssue(f"Неверное целое значение {key}")
    return value


def issue_id(value: object) -> str:
    if not isinstance(value, str) or not SYNTHETIC_ID.fullmatch(value):
        raise InputIssue("Ожидается вымышленный код выпуска")
    return value


def quote_cents(value: object) -> int:
    if not isinstance(value, str):
        raise InputIssue("Номинальная цена должна быть строкой USD")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise InputIssue("Неверная номинальная цена USD") from error
    require(amount.is_finite() and amount > 0, "Номинальная цена должна быть положительной")
    numerator, denominator = amount.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    require(remainder == 0, "Номинальная цена содержит долю цента")
    return cents


def open_amount(raw, key):
    require(isinstance(raw, list), f"Ожидается список {key}")
    total = 0
    for row in raw:
        require(isinstance(row, dict), f"Неверная строка {key}")
        total += integer(row.get("amount_micro"), 0, f"{key}/amount_micro")
    return total


def account_values(account, model, signal):
    require(isinstance(account, dict), "Ожидается счет R58")
    require(account.get("model") == model and account.get("date") == signal, "Счет другой книги или даты")
    stock, prior = account.get("stock"), account.get("marks_cents")
    require(isinstance(stock, dict) and isinstance(prior, dict) and stock.keys() == prior.keys(),
            "Разные ключи позиций и отметок счета")
    equity = 0
    for key, quantity in stock.items():
        sid = issue_id(key)
        equity += integer(quantity, 1, f"{sid}/stock") * integer(prior[sid], 1, f"{sid}/marks_cents") * CENT_MICRO
    money = {
        "cash_micro": integer(account.get("cash_micro"), 0, "cash_micro"),
        "pending_micro": open_amount(account.get("unsettled"), "unsettled"),
        "rights_micro": open_amount(account.get("rights"), "rights"),
    }
    nav = integer(account.get("nav_micro"), 1, "nav_micro")
    require(nav == sum(money.values()) + equity, "NAV расходится с кассой, требованиями и акциями счета")
    return stock, prior, dict(money, nav_micro=nav)


def projected_cents(row, value, sid):
    admission = row.get("nominal_mark_admitted"), row.get("admission")
    if value is None:
        reason = row.get("mark_status")
        require(admission == ("0", "UNKNOWN") and row.get("mark_usd") == ""
                and isinstance(reason, str) and bool(reason), f"Пропуск проекции без исходного недопуска {sid}")
        return None
    require(isinstance(value, dict), f"Неверная проекция {sid}")
    require(admission == ("1", "CONDITIONAL") and row.get("mark_status") == "conditional_nominal_close",
            f"Проекция цены без исходного допуска {sid}")
    nominal = integer(value.get("nominal_cents"), 1, f"{sid}/nominal_cents")
    require(nominal == quote_cents(row.get("mark_usd")), f"Расхождение номинальной цены {sid}")
    return integer(value.get("cents"), 1, f"{sid}/cents")


def prepare_handoff(request):
    if not isinstance(request, dict) or request.get("op", "handoff") != "handoff":
        raise InputIssue("Ожидается запрос handoff")
    model, signal = request.get("model"), request.get("signal")
    if model not in ("H", "B", "M") or not isinstance(signal, str):
        raise InputIssue("Неверная книга или дата сигнала")
    try:
        parsed_date = date.fromisoformat(signal)
    except ValueError as error:
        raise InputIssue("Неверная дата сигнала") from error
    require(parsed_date.isoformat() == signal, "Дата сигнала вне формата YYYY-MM-DD")
    stock, prior, money = account_values(request.get("account"), model, signal)

    marks, projected = request.get("marks"), request.get("projected")
    if not isinstance(marks, list) or not isinstance(projected, dict):
        raise InputIssue("Ожидаются строки отметок и словарь проекций")
    working, checks, ordinals, seen, missing = [], [], set(), set(), []
    for row in marks:
        require(isinstance(row, dict) and row.get("signal") == signal, "Строка отметки другой даты")
        if "signal_at_utc" in row:
            require(row["signal_at_utc"] == signal + "T23:00:00+00:00", "Время отметки расходится со временем сигнала")
        sid = issue_id(row.get("security_id"))
        require(sid not in seen and sid in projected, f"Повтор ключа или отсутствует ключ проекции {sid}")
        seen.add(sid)
        flag, ordinal = row.get("active"), row.get("ordinal")
        require(flag in ("0", "1") and isinstance(ordinal, str), f"Неверная активность или ordinal {sid}")
        active = flag == "1"
        if active:
            require(ordinal in ORDINALS and ordinal not in ordinals, f"Неверный или повторный ordinal {sid}")
            ordinals.add(ordinal)
        else:
            require(ordinal == "", f"Ordinal у неактивного выпуска {sid}")

        quantity, prior_cents = stock.get(sid, 0), prior.get(sid)
        cents = projected_cents(row, projected[sid], sid)
        working_row = dict(row)
        if cents is None:
            if active or quantity:
                missing.append(sid)
        else:
            require(prior_cents is None or prior_cents == cents, f"Отметка того же закрытия расходится со счетом {sid}")
            working_row["mark_usd"] = f"{cents // 100}.{cents % 100:02d}"
        working.append(working_row)
        checks.append(dict(security_id=sid, active=active, held=quantity, mark_cents=cents, prior_cents=prior_cents))

    require(seen == projected.keys(), "Набор проекций расходится с набором отметок")
    require(ordinals == ORDINALS, "Ожидаются 16 активных выпусков")
    missing.extend(sorted(stock.keys() - seen))
    if missing:
        raise InputIssue("Недоступна обязательная отметка " + ", ".join(missing), "UNKNOWN")
    check_request = dict(op="decision_marks", model=model, signal=signal, rows=checks, **money)
    return {"status": "OK", "working_marks": working, "check_request": check_request}


def process(request: dict) -> dict:
    """Вернуть копию отметок и чистый запрос проверки при успешной сверке"""
    try:
        return prepare_handoff(request)
    except InputIssue as error:
        return {"status": error.status, "reason": str(error)}
