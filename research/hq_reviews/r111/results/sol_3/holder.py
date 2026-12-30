"""Классификация записи S04 с отдельной проверкой строк событий."""

from datetime import date
import re

PATH_FIELDS = (
    "t", "key", "entry", "end", "quote_status", "entry_event_status",
    "path_status", "unpriced_days", "blocked_events", "label_quarantine",
)
EVENT_FIELDS = (
    "t", "key", "date", "event_type", "event_status", "payable_on", "cash_failure", "basis_failure",
)
SOURCE_COMPLETE = "complete_conditional_holder_path"
SOURCE_CENSORED = "censored_at_development_end"
SOURCE_EVENT_INCOMPLETE = "holder_event_incomplete"
SOURCE_PRICE_INCOMPLETE = "daily_price_path_incomplete"
PATH_STATUSES = (SOURCE_COMPLETE, SOURCE_CENSORED, SOURCE_EVENT_INCOMPLETE, SOURCE_PRICE_INCOMPLETE)
STATUSES = ("COMPLETE", "INCOMPLETE", "CENSORED", "NO_LAYER")
NOMINAL_QUOTE = "conditional_nominal_vendor_close"
UNRESOLVED_QUOTE = "unresolved_price_basis"
UNRESOLVED_BASIS = "unresolved_basis_distribution_or_multiple_actions"
CASH_SUPPORTED = "cash_amount_and_payable_supported"
CASH_BLOCKS = ("unresolved_cash_amount_or_payment", "payment_outside_development")


def identity(row: dict[str, str]) -> tuple[int, str]:
    t, key = row.get("t"), row.get("key")
    if type(t) is not str or re.fullmatch(r"[0-9]+", t) is None:
        raise ValueError("t должен быть текстом неотрицательного целого")
    if type(key) is not str or not key or key.strip() != key:
        raise ValueError("key должен быть непустым текстом")
    return int(t), key


def iso_date(value: str, field: str, *, optional: bool = False) -> date | None:
    if optional and value == "":
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} должен содержать дату ISO") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{field} должен содержать дату ISO")
    return parsed


def whole_count(value: str, field: str) -> int:
    if re.fullmatch(r"[0-9]+(?:\.0+)?", value) is None:
        raise ValueError(f"{field} должен содержать неотрицательное целое")
    return int(value.partition(".")[0])


def flag(value: str, field: str) -> bool:
    if value not in ("0", "1"):
        raise ValueError(f"{field} должен быть текстом 0 или 1")
    return value == "1"


def check_fields(row: dict, fields: tuple[str, ...], source: str) -> None:
    if type(row) is not dict or set(row) != set(fields):
        raise ValueError(f"{source} - неверный набор полей")
    if any(type(row[field]) is not str for field in fields):
        raise ValueError(f"{source} - поля должны быть текстовыми")


def path_problems(path: dict[str, str]) -> tuple[bool, bool]:
    """Признаки проблемы с событием и с оценкой в самой записи пути."""
    event_problem = (
        whole_count(path["blocked_events"], "blocked_events") > 0
        or path["entry_event_status"] == UNRESOLVED_BASIS
        or path["path_status"] == SOURCE_EVENT_INCOMPLETE
    )
    price_problem = (
        whole_count(path["unpriced_days"], "unpriced_days") > 0
        or path["quote_status"] == UNRESOLVED_QUOTE
        or path["path_status"] == SOURCE_PRICE_INCOMPLETE
    )
    return event_problem, price_problem


def check_path(path: dict[str, str]) -> tuple[int, str]:
    check_fields(path, PATH_FIELDS, "paths.csv")
    key = identity(path)
    entry = iso_date(path["entry"], "entry")
    end = iso_date(path["end"], "end", optional=True)
    source_status = path["path_status"]
    if source_status not in PATH_STATUSES:
        raise ValueError("неизвестный path_status")
    if path["quote_status"] not in (NOMINAL_QUOTE, UNRESOLVED_QUOTE):
        raise ValueError("неизвестный quote_status")
    if path["entry_event_status"] not in ("no_recorded_event", CASH_SUPPORTED, UNRESOLVED_BASIS):
        raise ValueError("неизвестный entry_event_status")
    if (end is None) != (source_status == SOURCE_CENSORED):
        raise ValueError("end противоречит признаку правого цензурирования")
    if end is not None and end < entry:
        raise ValueError("конец пути раньше входа")
    flag(path["label_quarantine"], "label_quarantine")
    event_problem, price_problem = path_problems(path)
    if source_status == SOURCE_COMPLETE and (event_problem or price_problem):
        raise ValueError("полный путь содержит блокировку события или оценки")
    return key


def check_event(event: dict[str, str]) -> tuple[int, str]:
    check_fields(event, EVENT_FIELDS, "events.csv")
    key = identity(event)
    iso_date(event["date"], "date")
    payable = iso_date(event["payable_on"], "payable_on", optional=True)
    event_type, event_status = event["event_type"], event["event_status"]
    if not event_type.strip() or not event_status.strip():
        raise ValueError("пустой тип или статус события")
    cash_failure = flag(event["cash_failure"], "cash_failure")
    basis_failure = flag(event["basis_failure"], "basis_failure")
    if event_status == CASH_SUPPORTED and (cash_failure or basis_failure or payable is None):
        raise ValueError("подтвержденному сроку и сумме противоречат флаги или пустая дата")
    if event_status in CASH_BLOCKS and not cash_failure:
        raise ValueError("проблема суммы или срока без cash_failure")
    if event_status == UNRESOLVED_BASIS and not basis_failure:
        raise ValueError("проблема основания без basis_failure")
    return key


def classify(path: dict[str, str] | None, events: list[dict[str, str]]) -> str:
    """Возвращает только состояние условного пути, проверяя ключи обоих слоев."""
    if type(events) is not list:
        raise ValueError("events должен быть списком строк")
    key = check_path(path) if path is not None else None
    for event in events:
        event_key = check_event(event)
        if key is not None and event_key != key:
            raise ValueError("несовпадающие t или key в строках пути и событий")
        key = event_key
    if path is None:
        return "NO_LAYER"
    if path["path_status"] == SOURCE_CENSORED:
        return "CENSORED"
    if path["path_status"] == SOURCE_COMPLETE and path["label_quarantine"] == "0":
        return "COMPLETE"
    return "INCOMPLETE"
