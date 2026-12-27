"""Выборка сохраненных остатков, поручений и исполнений М04"""

from dataclasses import dataclass
from fractions import Fraction


MODELS = ("H", "B", "M")
REGIMES = ("0", "1", "2")
CENT_MICRO = 10_000
START_MICRO = 100_000_000_000


class EvidenceError(ValueError):
    pass


def check(condition, reason):
    if not condition:
        raise EvidenceError(reason)


def index_by_id(rows, key):
    indexed = {row["security_id"]: row for row in rows}
    check(len(indexed) == len(rows), f"Повтор выпуска в {key}")
    return indexed


def notional(fill):
    if not fill or fill["filled"] == 0:
        return 0
    price = fill["price_cents"]
    check(type(price) is int and price > 0, f"Отсутствует цена исполнения {fill['security_id']}")
    return abs(fill["filled"]) * price * CENT_MICRO


@dataclass(frozen=True)
class Window:
    signal: str
    date: str
    before: dict
    after: dict
    active: frozenset[str]
    quotes: dict
    holdings: dict
    targets: dict
    marks: dict
    orders: dict
    fills: dict
    signal_prices: list
    execution_prices: list
    gross_before: int
    turnover: int
    continuation: str
    unfilled: tuple[str, ...]


@dataclass(frozen=True)
class Path:
    regime: str
    model: str
    last: str
    transitions: int
    last_nav: int
    terminal: int | None
    reason: str | None
    windows: dict[str, Window]


def verify_moves(before, after, fills, key):
    start, finish = before["stock"], after["stock"]
    for sid in start.keys() | finish.keys() | fills.keys():
        filled = fills[sid]["filled"] if sid in fills else 0
        check(finish.get(sid, 0) - start.get(sid, 0) == filled,
              f"Изменение остатка расходится с исполнением {key}/{sid}")


def verify_orders(before, orders, fills, key):
    check(orders.keys() == fills.keys(), f"Расходятся наборы заявок и строк исполнения {key}")
    for sid, order in orders.items():
        fill = fills[sid]
        change, filled = order["change"], fill["filled"]
        check(order["held"] == before["stock"].get(sid, 0) and change != 0,
              f"Неверный исходный остаток или размер заявки {key}/{sid}")
        check(fill["change"] == change and fill["required_exit"] == order["required_exit"]
              and type(order["required_exit"]) is bool and type(filled) is int
              and abs(filled) <= abs(change) and filled * change >= 0,
              f"Строка исполнения расходится с заявкой {key}/{sid}")


def read_path(regime, model, record, row, calendar) -> Path:
    key = f"{regime}/{model}"
    observations = record["observations"]
    expected = calendar[:int(row["sessions"])]
    check([(o["signal"], o["date"]) for o in observations] == expected and bool(expected),
          f"Закрытия выходят за проверенную границу {key}")
    first = {}
    for signal, day in expected:
        first.setdefault(signal, day)
    signals = record["signals"]
    check([s["signal"] for s in signals] == list(first) and len(signals) == int(row["signals"]),
          f"Решения расходятся с календарем {key}")
    decisions = {s["signal"]: s for s in signals}
    before = record["initial"]
    check(before["model"] == model and before["date"] == calendar[0][0]
          and before["nav_micro"] == START_MICRO and before["stock"] == {},
          f"Неверный начальный счет {key}")

    windows = {}
    gross = 0
    for observation in observations:
        signal, day = observation["signal"], observation["date"]
        payload = observation["record"]["payload"]
        advance = payload["advance"]
        after = advance["account"]
        check(after["date"] == day and after["model"] == model and after["nav_micro"] > 0,
              f"Счет закрытия не соответствует ключу {key}/{day}")
        fills = index_by_id(payload["market"]["fills"], f"{key}/{day}/fills")
        verify_moves(before, after, fills, f"{key}/{day}")
        turnover = sum(notional(fill) for fill in fills.values())
        check(turnover == advance["turnover_micro"], f"Оборот расходится с исполнениями {key}/{day}")
        if day == first[signal]:
            saved = decisions[signal]
            decision = saved["decision_row"]["payload"]
            stage, packet = decision["stage"], decision["packet"]
            check(decision["account"] == before and before["date"] == signal,
                  f"Предсигнальный счет не совпал с собственным закрытием {key}/{signal}")
            check(packet["targets"] == decision["verification"]["targets"] and packet["orders"] == payload["orders"],
                  f"Расходятся сохраненные цели или поручения {key}/{signal}")
            orders = index_by_id(packet["orders"], f"{key}/{signal}/orders")
            verify_orders(before, orders, fills, f"{key}/{day}")
            quotes = index_by_id(stage["quotes"], f"{key}/{signal}/quotes")
            active = frozenset(sid for sid, quote in quotes.items() if quote["active"] == "1")
            forecast_ids = stage["forecast"]["ids"]
            check(len(active) == len(forecast_ids) == 16 and active == set(forecast_ids)
                  and all(quote["active"] in ("0", "1") for quote in quotes.values()),
                  f"Активный список расходится с прогнозным {key}/{signal}")
            windows[day] = Window(
                signal, day, before, after, active, quotes,
                index_by_id(stage["holdings"], f"{key}/{signal}/holdings"), packet["targets"], packet["marks_cents"],
                orders, fills, saved["prices"]["records"], observation["prices"]["records"],
                gross, turnover, advance["continuation"]["status"], tuple(advance["unfilled_exits"]),
            )
        else:
            check(not fills and not payload["orders"], f"Исполнение вне первой сессии {key}/{day}")
        gross += turnover
        before = after

    last = before["date"]
    check(last == row["last_verified"] and before["nav_micro"] == int(row["last_nav_micro"])
          and gross == int(row["gross_micro"]), f"Последнее закрытие или оборот расходятся со сводкой {key}")
    terminal = int(row["terminal_micro"]) if row["terminal_micro"] else None
    local = record.get("local")
    if terminal is None:
        window = windows.get(last)
        check(window is not None and window.continuation == "STOP" and bool(window.unfilled)
              and local is not None and local["status"] == "UNKNOWN" and local["reason"] == row["status"] == "REQUIRED_EXIT"
              and local["last_verified"] == local["blocked_at"] == last and local["terminal_micro"] is None
              and local["completed"] == len(observations) and set(local["evidence"]) == set(window.unfilled),
              f"Локальная остановка расходится с журналом {key}")
    else:
        end = record["end"]
        check(local is None and row["status"] == "COMPLETE" and len(observations) == len(calendar)
              and end["completed"] == len(calendar) and end["account"] == before and terminal == before["nav_micro"],
              f"Полный путь расходится со сводкой {key}")
    return Path(regime, model, last, len(observations), before["nav_micro"], terminal,
                local["reason"] if local is not None else None, windows)


def snapshot(account, security):
    shares = account["stock"].get(security, 0)
    mark = account["marks_cents"].get(security)
    check(type(shares) is int and shares >= 0
          and ((shares > 0 and type(mark) is int and mark > 0) or (shares == 0 and mark is None)),
          f"Некорректная собственная отметка {account['model']}/{account['date']}/{security}")
    value = shares * mark * CENT_MICRO if mark is not None else 0
    return {"shares": shares, "mark_cents": mark, "value_micro": value, "nav_micro": account["nav_micro"],
            "weight_bp": str(Fraction(value * 10_000, account["nav_micro"]))}


def position(window: Window, security: str) -> dict:
    before, after = snapshot(window.before, security), snapshot(window.after, security)
    target, order, fill = (index.get(security) for index in (window.targets, window.orders, window.fills))
    quote, holding = window.quotes.get(security), window.holdings.get(security)
    if holding is not None:
        check(int(holding["held_shares"]) == before["shares"], f"Состав stage расходится со счетом {window.signal}/{security}")
    active = security in window.active
    status = "NO_ORDER" if fill is None else "REFUSED" if fill["filled"] == 0 else "FILLED"
    return {
        "signal": window.signal, "date": window.date,
        "before": before, "after": after, "active_set_member": active,
        "quote_active_flag": quote["active"] if quote is not None else None,
        "target_shares": target["shares"] if target is not None else None,
        "target_rule": target["rule"] if target is not None else None,
        "order_held": order["held"] if order is not None else None,
        "ordered_change": order["change"] if order is not None else None,
        "required_exit": order["required_exit"] if order is not None else None,
        "limit_cents": order["limit_cents"] if order is not None else None,
        "filled": fill["filled"] if fill is not None else None,
        "fill_price_cents": fill["price_cents"] if fill is not None else None,
        "fee_micro": fill["fee_micro"] if fill is not None else None,
        "row_status": status, "continuation": window.continuation,
        "issue_turnover_micro": notional(fill),
        "book_turnover_day_micro": window.turnover, "book_turnover_before_day_micro": window.gross_before,
    }


def history(path: Path, security: str, until: str) -> list[dict]:
    check(until in path.windows, f"Непроверенная дата {path.regime}/{path.model}/{until}")
    return [position(window, security) for day, window in path.windows.items() if day <= until]


def price_at(rows, phase, sid, key):
    matching = [row for row in rows if row.get("phase") == phase and row.get("security_id") == sid]
    check(len(matching) == 1, f"Неоднозначная запись цены {phase}/{key}/{sid}")
    value = matching[0].get("cents")
    check(type(value) is int and value > 0, f"Цена недоступна {phase}/{key}/{sid}")
    return value
