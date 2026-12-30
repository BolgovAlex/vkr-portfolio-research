"""Исходный состав H, B или M на закрытии без расчета нового решения"""

from datetime import date
from fractions import Fraction


def _require(row, fields, source):
    if not isinstance(row, dict):
        raise ValueError(f"{source}: нужен словарь")
    for field in fields:
        if field not in row:
            raise ValueError(f"{source}: нет поля {field}")


def _day(value, source):
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{source}: неверная дата") from exc


def _number(value, source, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{source}: требуется целое число от {minimum}")
    return value


def _issue(value, source):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{source}: неверный issue")


def _prices(marks, model, day):
    if not isinstance(marks, list):
        raise ValueError("marks: нужен список на одну дату")
    prices = {}
    for mark in marks:
        _require(mark, ("model", "date", "issue", "close_cents"), "marks")
        if (mark["model"], mark["date"]) != (model, day):
            raise ValueError("marks: другая книга или дата")
        issue, raw = mark["issue"], mark["close_cents"]
        _issue(issue, "marks")
        if issue in prices:
            raise ValueError(f"marks: повтор выпуска {issue}")
        if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or int(raw) <= 0:
            raise ValueError(f"marks: неверный close_cents для {issue}")
        prices[issue] = int(raw)*10_000
    return prices


def _pending(state):
    # В контрольных строках задана лишь сумма, состояние дневного счета дает и разбивку
    if "pending_by_date" not in state:
        return
    releases = state["pending_by_date"]
    if not isinstance(releases, dict):
        raise ValueError("state.pending_by_date: нужен словарь")
    for day, amount in releases.items():
        _day(day, "state.pending_by_date")
        if day <= state["date"]:
            raise ValueError("state.pending_by_date: наступивший срок")
        _number(amount, "state.pending_by_date")
    if sum(releases.values()) != state["pending_micro"]:
        raise ValueError("state.pending_by_date: не сходится pending_micro")


def basis(state, marks):
    """Доли текущих лотов относительно полного капитала одной книги"""
    _require(state, ("model", "date", "positions", "known_cash_micro", "pending_micro",
                     "known_rights_micro", "stock_micro", "cash_unknown", "rights_unknown",
                     "nav_micro"), "state")
    model, day = state["model"], state["date"]
    if model not in ("H", "B", "M"):
        raise ValueError("state.model: неизвестная книга")
    _day(day, "state.date")
    positions = state["positions"]
    if not isinstance(positions, dict):
        raise ValueError("state.positions: нужен словарь")
    prices = _prices(marks, model, day)
    holdings = {}
    for issue, quantity in positions.items():
        _issue(issue, "state.positions")
        _number(quantity, f"state.positions[{issue}]", 1)
        if issue not in prices:
            raise ValueError(f"marks: нет цены выпуска {issue}")
        holdings[issue] = quantity * prices[issue]

    stock = _number(state["stock_micro"], "state.stock_micro")
    if sum(holdings.values()) != stock:
        raise ValueError("state.stock_micro: расходится с оценкой по marks")
    cash = _number(state["known_cash_micro"], "state.known_cash_micro")
    pending = _number(state["pending_micro"], "state.pending_micro")
    rights = _number(state["known_rights_micro"], "state.known_rights_micro")
    _pending(state)
    for field in ("cash_unknown", "rights_unknown"):
        if type(state[field]) is not bool:
            raise ValueError(f"state.{field}: нужен bool")
    nav = state["nav_micro"]
    if state["cash_unknown"] or state["rights_unknown"]:
        if nav is not None:
            raise ValueError("state.nav_micro: полный итог при неизвестной компоненте")
    elif _number(nav, "state.nav_micro") != stock + cash + pending + rights:
        raise ValueError("state.nav_micro: не сходится сумма компонент")

    common = dict(model=model, date=day, nav_micro=nav, holdings_micro=holdings)
    if not nav:
        return dict(**common, status="UNKNOWN", weights=dict.fromkeys(holdings),
                    stock_weight=None, cash_weight=None, pending_weight=None, rights_weight=None)

    weights = {key: Fraction(value, nav) for key, value in holdings.items()}
    money = dict(cash_weight=Fraction(cash, nav), pending_weight=Fraction(pending, nav),
                 rights_weight=Fraction(rights, nav))
    if sum(weights.values()) + sum(money.values()) != 1:
        raise ValueError("state: сумма долей не равна единице")
    return dict(**common, status="READY", weights=weights, stock_weight=Fraction(stock, nav), **money)
