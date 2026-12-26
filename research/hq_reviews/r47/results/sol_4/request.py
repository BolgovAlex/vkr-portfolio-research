"""Подготовка перечня выпусков без обращения к рынку"""

from collections import defaultdict
from fractions import Fraction

from .inputs import BOOK_KEY, MODELS, NEXT_LABEL, PREPARATION, PREP_SIGNAL, RIGHTS, TICKETS, Stop, universe_sha256


SIGNAL = PREP_SIGNAL
DATE = NEXT_LABEL
SCOPE = PREPARATION
BOOK_KEYS = BOOK_KEY[2:]
REQUEST_FIELDS = (
    "date", "signal", "security_id", "scope", "need_price", "need_events",
    "price_models", "decision_models", "rights_models", "old_right_count",
    "zero_right_count", "decision_source", "rights_source", "price_status",
    "events_status", "actual_credit", "actual_available", "market_requests", "submission",
)


def _identity(row):
    model, sid = row.get("model"), row.get("security_id")
    key = {"model": model, "security_id": sid}
    if model not in MODELS or not sid or row.get("signal") != SIGNAL:
        raise Stop("Ключ строки за пределами запроса 28.02", key)
    book = tuple(row.get(field) for field in BOOK_KEYS)
    if not all(book):
        raise Stop("Неполный ключ счета", key)
    return model, sid, book


def _models_text(models):
    return "|".join(model for model in MODELS if model in models)


def prepare_request(ticket_rows, right_rows, frame):
    """Собрать по одному запросу на выпуск из решений и всех старых прав"""
    frame_key = {field: frame.get(field) for field in ("signal", "date", "scope")}
    if frame_key != {"signal": SIGNAL, "date": DATE, "scope": SCOPE}:
        raise Stop("Допустима только подготовка запроса от 28.02", frame_key)

    books = {}
    decision_models = defaultdict(set)
    price_models = defaultdict(set)
    for row in ticket_rows:
        model, sid, book = _identity(row)
        key = {"model": model, "security_id": sid}
        if model in decision_models[sid] or row.get("submission") != "STOP":
            raise Stop("Повтор решения или измененный допуск подачи", key)
        if books.setdefault(model, book) != book:
            raise Stop("Ключ счета меняется внутри книги", key)
        try:
            held, change = int(row["held"]), int(row["change"])
        except (KeyError, TypeError, ValueError) as error:
            raise Stop("Нет целого остатка или количества заявки", key) from error
        if held < 0:
            raise Stop("Отрицательный остаток в исходной книге", key)
        decision_models[sid].add(model)
        if held or change:
            price_models[sid].add(model)

    rights_models = defaultdict(set)
    rights_count = defaultdict(int)
    zero_count = defaultdict(int)
    seen_rights = set()
    for row in right_rows:
        model, sid, book = _identity(row)
        origin = row.get("origin")
        key = {"model": model, "security_id": sid, "origin": origin}
        if books.get(model) != book:
            raise Stop("Старое право относится к другому счету", key)
        identity = (model, sid, origin)
        if not origin or identity in seen_rights:
            raise Stop("Пропуск или повтор ключа старого права", key)
        if row.get("actual_credit") != "UNKNOWN" or row.get("actual_available") != "UNKNOWN":
            raise Stop("Статус старого права отличается от закрепленной границы UNKNOWN", key)
        try:
            amount = Fraction(row["amount_usd"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
            raise Stop("Нет точной суммы старого права", key) from error
        if amount < 0:
            raise Stop("Отрицательная сумма старого права", key)
        seen_rights.add(identity)
        rights_models[sid].add(model)
        rights_count[sid] += 1
        zero_count[sid] += amount == 0

    universe = sorted(decision_models.keys() | rights_models.keys())
    if str(len(universe)) != frame.get("universe_count") or universe_sha256(universe) != frame.get("universe_sha256"):
        raise Stop("Состав запроса отличается от закрепленного кадра", frame_key)

    return [dict(
        **frame_key, security_id=sid, need_price="YES" if sid in price_models else "NO", need_events="YES",
        price_models=_models_text(price_models[sid]), decision_models=_models_text(decision_models[sid]),
        rights_models=_models_text(rights_models[sid]), old_right_count=rights_count[sid], zero_right_count=zero_count[sid],
        decision_source=TICKETS if decision_models[sid] else "", rights_source=RIGHTS if rights_models[sid] else "",
        price_status="UNKNOWN", events_status="UNKNOWN", actual_credit="UNKNOWN", actual_available="UNKNOWN",
        market_requests=0, submission="STOP",
    ) for sid in universe]
