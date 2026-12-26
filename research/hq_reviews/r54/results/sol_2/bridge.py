from csv import DictReader
from pathlib import Path


def _cash_input(folder, model):
    if model not in ("H", "B", "M"):
        raise ValueError(f"Неизвестная книга {model}")
    try:
        with (folder / "cash.csv").open(encoding="utf-8", newline="") as source:
            rows = [r for r in DictReader(source) if r["model"] == model]
        if len(rows) != 1 or rows[0]["scope"] != "SYNTHETIC_ONLY":
            raise ValueError(f"Ожидается одна строка кассы SYNTHETIC_ONLY для {model}")
        cash = int(rows[0]["cash_micro"])
        reserve = int(rows[0]["reserve_micro"])
    except (OSError, KeyError, TypeError) as error:
        raise ValueError(f"Нет корректной входной кассы или резерва {model}") from error
    if cash < 0 or reserve < 0:
        raise ValueError(f"Отрицательная входная касса или резерв {model}")
    return cash, reserve


def _money(values, field):
    try:
        value = values[field]
    except (KeyError, TypeError) as error:
        raise ValueError(f"Нет денежного поля {field}") from error
    if type(value) is not int or value < 0:
        raise ValueError(f"Поле {field} должно быть неотрицательным целым числом")
    return value


def account(folder: Path, model: str, position: dict, rights: dict) -> dict:
    """Сводит счет одной сессии из входящей кассы, исполнений и прав"""
    initial_cash, reserve = _cash_input(folder, model)
    buys = _money(position, "buy_micro")
    if buys > reserve:
        raise ValueError(f"Покупки {model} превышают резерв")
    if buys > initial_cash:
        raise ValueError(f"Покупки {model} превышают входную кассу")

    pending = _money(position, "sales_micro")
    equity = _money(position, "equity_micro")
    old = _money(rights, "old_micro")
    earned = _money(rights, "earned_micro")
    paid = _money(rights, "paid_micro")
    open_rights = _money(rights, "open_micro")
    if paid > old or open_rights != old + earned - paid:
        raise ValueError(f"Нарушен баланс старых и новых прав {model}")

    cash = initial_cash - buys + paid
    return {
        "cash_micro": cash, "pending_micro": pending, "open_micro": open_rights,
        "equity_micro": equity, "nav_micro": cash + pending + open_rights + equity,
        "unused_reserve_micro": reserve - buys,
    }
