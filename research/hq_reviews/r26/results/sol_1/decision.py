"""Подготовить вход одного решения по подтвержденному состоянию на сигнале"""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from fractions import Fraction


MODELS = ("H", "B", "M")
STATE = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
ISSUE_KEY = ("model", "signal", "security_id")
HOLDINGS = (*ISSUE_KEY, "held_shares", "mark_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        self.status = status
        self.key = key
        super().__init__(reason)


@dataclass(frozen=True)
class DecisionInput:
    state: dict
    holdings: tuple[dict, ...]
    marks: tuple[dict, ...]


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def exact(value, key, field):
    require(value is not None and value != "", key, f"неизвестно {field}", "UNKNOWN")
    require(isinstance(value, (str, int, Decimal, Fraction)) and not isinstance(value, bool),
            key, f"{field} требует точной записи")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError, OverflowError):
        raise Refusal("STOP", key, f"{field} требует конечного точного числа") from None


def day(value, key, field):
    try:
        result = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise Refusal("STOP", key, f"неверная дата {field}") from None
    require(result.isoformat() == value, key, f"нужна дата ISO в {field}")
    return result


def utc(value, key, field):
    require(value is not None and value != "", key, f"неизвестно {field}", "UNKNOWN")
    try:
        stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        raise Refusal("STOP", key, f"неверное время {field}") from None
    require(isinstance(stamp, datetime) and stamp.utcoffset() == timezone.utc.utcoffset(None),
            key, f"{field} должно быть в UTC")
    return stamp


def issue_index(rows, model, signal, source):
    result = {}
    for row in rows:
        sid = row.get("security_id")
        key = model, signal, sid
        require(isinstance(sid, str) and sid and sid == sid.strip(), key, f"неверный security_id в {source}")
        require(row.get("signal") == signal, key, f"другая дата в {source}")
        if source == "остатки":
            require(row.get("model") == model, key, "остаток другой книги")
        require(sid not in result, key, f"повтор ключа в {source}")
        result[sid] = row
    return result


def active_ids(universe, key):
    active = {}
    for sid, row in universe.items():
        flag, ordinal = row.get("active"), row.get("ordinal")
        require(flag in ("0", "1") and bool(ordinal) == (flag == "1"), (*key, sid),
                "несогласованные active и ordinal")
        if flag == "1":
            number = exact(ordinal, (*key, sid), "ordinal")
            require(number.denominator == 1 and number not in active, (*key, sid), "неверный ordinal")
            active[number] = sid
    require(set(active) == set(range(1, 17)), key, "нужны 16 активных выпусков с ordinal от 1 до 16")
    return [active[i] for i in range(1, 17)]


def confirmed_mark(row, key, cutoff, execution, grid):
    require(row is not None, key, "нет сигнальной отметки", "UNKNOWN")
    admission, universe = row.get("admission"), row.get("universe_status")
    require(universe == "PASS", key, "состав сигнала не подтвержден", "STOP" if universe == "STOP" else "UNKNOWN")
    require(admission == "CONDITIONAL", key, f"отметка не допущена: {row.get('mark_status') or 'статус неизвестен'}",
            "STOP" if admission == "STOP" else "UNKNOWN")
    require(row.get("nominal_mark_admitted") == "1" and row.get("mark_status") == "conditional_nominal_close",
            key, "допуск не согласуется с исходными признаками")
    require(row.get("active") == grid["active"] and row.get("ordinal") == grid["ordinal"],
            key, "отметка не согласуется с составом и порядком")
    require(utc(row.get("signal_at_utc"), key, "signal_at_utc") == cutoff, key, "отметка на другом времени")
    published = utc(row.get("latest_anchor_published_at_utc"), key, "публикация якоря")
    require(published <= cutoff, key, "публикация якоря позже времени решения")
    require(row.get("next_session") == execution, key, "отметка привязана к другой следующей сессии")
    price = exact(row.get("mark_usd"), key, "mark_usd")
    require(price > 0, key, "сигнальная цена должна быть положительной")
    return price


def prepare(state, positions, *, inventory_complete, inventory_as_of_utc, window, universe, marks):
    """Вернуть три таблицы одной книги или Refusal с ключом, статусом и причиной"""
    model, signal = state.get("model"), state.get("signal")
    key = model, signal
    require(model in MODELS and signal == window.get("signal"), key, "другая книга или дата окна")
    start = day(signal, key, "signal")
    execution = day(window.get("execution"), key, "execution")
    end = day(window.get("end"), key, "end")
    require(date(2019, 12, 31) <= start <= date(2020, 11, 30) and start < execution <= end <= date(2020, 12, 30),
            key, "окно за пределами допуска США")
    cutoff = datetime.combine(start, time(23), tzinfo=timezone.utc)
    stamp = utc(inventory_as_of_utc, key, "время описи остатков")
    require(stamp.date() == start and stamp <= cutoff, key, "опись остатков недоступна на этот сигнал")
    require(inventory_complete is True, key, "полнота описи остатков не подтверждена", "UNKNOWN")

    grid = issue_index(universe, model, signal, "сетка")
    admitted = issue_index(marks, model, signal, "отметки")
    book = issue_index(positions, model, signal, "остатки")
    outsiders = (book.keys() | admitted.keys()) - grid.keys()
    if outsiders:
        raise Refusal("STOP", (*key, min(outsiders)), "выпуск вне сетки сигнала")
    active = active_ids(grid, key)
    held = {}
    for sid, row in book.items():
        qty = exact(row.get("held_shares"), (*key, sid), "held_shares")
        require(qty >= 0 and qty.denominator == 1, (*key, sid), "остаток должен быть целым неотрицательным")
        held[sid] = qty.numerator
    exits = sorted(sid for sid, qty in held.items() if qty > 0 and grid[sid]["active"] == "0")

    out_marks, out_holdings = [], []
    equity = Fraction()
    for sid in (*active, *exits):
        source = admitted.get(sid)
        price = confirmed_mark(source, (*key, sid), cutoff, execution.isoformat(), grid[sid])
        quantity = held.get(sid, 0)
        equity += quantity * price
        out_marks.append({field: source[field] for field in MARKS})
        out_holdings.append(dict(model=model, signal=signal, security_id=sid, held_shares=str(quantity),
                                 mark_usd=source["mark_usd"]))

    nav = exact(state.get("nav_usd"), key, "nav_usd")
    amounts = [exact(state.get(field), key, field) for field in STATE[3:]]
    require(nav > 0 and min(amounts) >= 0, key, "нужны положительный NAV и неотрицательные суммы")
    calculated = sum(amounts) + equity
    require(nav == calculated, key, f"NAV {nav} отличается от {calculated}")
    return DecisionInput({field: state[field] for field in STATE}, tuple(out_holdings), tuple(out_marks))
