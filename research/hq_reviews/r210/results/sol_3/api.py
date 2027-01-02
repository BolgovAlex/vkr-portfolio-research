"""Доступность денег на сохраненных пакетах R67"""

from datetime import date
from fractions import Fraction
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r210 import feed


AMOUNTS = ("cash", "reserve", "slack", "pending", "rights", "buy_debit", "after_buys",
           "sale_net", "paid", "earned", "end_cash", "rights_end")
STRESS = ("buy", "sale", "pending", "remaining", "deficit")
ERRORS = ("premature_sale", "premature_rights")


def _amounts(row, keys, signed=()):
    values = {key: row.get(key) for key in keys}
    feed.require(
        all(value is None or (type(value) is int and (value >= 0 or key in signed))
            for key, value in values.items()),
        "единицы денежного учета",
    )
    return values


def _equal_if_known(total, credits, debits, reason):
    if total is not None and None not in (*credits, *debits):
        feed.require(total == sum(credits) - sum(debits), reason)


def _phase(day):
    return None if day is None else (feed.prev.LATE if day >= feed.FIRST_SCENARIO else feed.prev.EARLY)


def _reconcile(state):
    signal, execution, end, settled = (
        date.fromisoformat(state[key]) if state[key] is not None else None
        for key in ("signal", "execution", "end", "settled")
    )
    if None not in (signal, execution, end):
        feed.require(signal < execution <= end, "границы периода")
    if None not in (execution, settled):
        feed.require(execution <= settled, "зачисление раньше исполнения")
    if state["phase"] is not None and execution is not None:
        feed.require(state["phase"] == _phase(state["execution"]), "фаза исполнения")

    _equal_if_known(state["after_buys"], (state["cash"],), (state["buy_debit"],), "оплата покупок")
    _equal_if_known(state["rights_end"], (state["rights"], state["earned"]),
                    (state["paid"],), "остаток прав")
    if None not in (state["buy_debit"], state["reserve"]):
        feed.require(state["buy_debit"] <= state["reserve"], "оплата выше резерва")

    sale_net = state["sale_net"]
    if sale_net == 0:
        sale_credited = 0
    elif None not in (sale_net, settled, end):
        sale_credited = sale_net if settled <= end else 0
    else:
        sale_credited = None

    sale_payments = pending_end = None
    if None not in (state["end_cash"], state["after_buys"], state["paid"], state["pending"], sale_net):
        sale_payments = state["end_cash"] - state["after_buys"] - state["paid"]
        total_due = state["pending"] + sale_net
        feed.require(0 <= sale_payments <= total_due, "невязка кассы")
        if sale_credited is not None:
            feed.require(sale_credited <= sale_payments <= sale_credited + state["pending"],
                         "невязка кассы на сроке зачисления")
        pending_end = total_due - sale_payments

    return {
        "sale_credited_by_end": sale_credited,
        "sale_payments": sale_payments,
        "pending_end": pending_end,
        "end_phase": _phase(state["end"]),
    }


def _stress(stress, slack):
    first_short = None
    complete_prefix = complete = True
    at_10 = None
    for bp in feed.LEVELS:
        row = _amounts(stress.get(str(bp)) or {}, STRESS, ("remaining",))
        if None not in (slack, row["buy"], row["sale"]):
            remaining = slack - row["buy"] - row["sale"]
            deficit = max(0, -remaining)
            _equal_if_known(row["remaining"], (remaining,), (), "остаток в стрессе")
            _equal_if_known(row["deficit"], (deficit,), (), "дефицит в стрессе")
            row.update(remaining=remaining, deficit=deficit)
        else:
            row.update(remaining=None, deficit=None)
        if row["remaining"] is None:
            complete_prefix = False
        elif complete_prefix and first_short is None and row["remaining"] < 0:
            first_short = bp
        complete = complete and None not in row.values()
        if bp == 10:
            at_10 = row
    return at_10, first_short, complete


def _premature(cash, slack, slack10, amount):
    wrong_slack10 = None if None in (slack10, amount) else slack10 + amount
    return {
        "overstatement": amount,
        "wrong_cash": None if None in (cash, amount) else cash + amount,
        "wrong_slack": None if None in (slack, amount) else slack + amount,
        "wrong_slack10": wrong_slack10,
        "masks_short10": None if wrong_slack10 is None else slack10 < 0 <= wrong_slack10,
    }


def settlement(c):
    """Сверяет резерв, зачисления и стоимость двух ошибок учета"""
    state = _amounts(c, AMOUNTS, ("slack",))
    state.update({key: c.get(key) for key in ("book", "signal", "execution", "phase", "end", "settled")})
    cash, reserve, slack = (state[key] for key in ("cash", "reserve", "slack"))
    _equal_if_known(slack, (cash,), (reserve,), "исходный остаток после резерва")
    if None not in (cash, reserve):
        state["slack"] = slack = cash - reserve

    state.update(_reconcile(state))
    at_10, first_short, stress_complete = _stress(c.get("stress") or {}, slack)
    slack10 = at_10["remaining"]
    complete = (
        all(state[key] is not None for key in (*AMOUNTS, "book", "signal", "execution", "phase", "end",
                                               "sale_credited_by_end", "pending_end"))
        and stress_complete
    )
    return {
        **state,
        "status": "OK" if complete else "UNKNOWN",
        "stress10": at_10,
        "slack10": slack10,
        "first_short_bp": first_short,
        "premature_sale": _premature(cash, slack, slack10, state["sale_net"]),
        "premature_rights": _premature(cash, slack, slack10, state["rights"]),
    }


def _attribution(row):
    buy, sale = (row["stress10"][key] for key in ("buy", "sale"))
    deficit = row["stress10"]["deficit"]
    opening_deficit = max(0, -row["slack"])
    stressed_deficit = deficit - opening_deficit
    return {
        "opening_deficit": opening_deficit,
        "buy_min": stressed_deficit - min(sale, stressed_deficit),
        "buy_max": min(buy, stressed_deficit),
        "sale_min": stressed_deficit - min(buy, stressed_deficit),
        "sale_max": min(sale, stressed_deficit),
    }


def _errors(rows, kind):
    known = [row for row in rows if row[kind]["overstatement"] is not None]
    largest = max(known, key=lambda row: row[kind]["overstatement"], default=None)
    return {
        "known": len(known),
        "max_overstatement": largest[kind]["overstatement"] if largest else None,
        "signal": largest["signal"] if largest else None,
        "masked_signals10": [row["signal"] for row in rows if row[kind]["masks_short10"]],
    }


def _book_summary(rows):
    known = [row for row in rows if row["slack10"] is not None]
    critical = min(known, key=lambda row: row["slack10"]) if len(known) == len(rows) else None
    needed = critical["stress10"]["deficit"] if critical else None
    return {
        "signals": len(rows),
        "known10": len(known),
        "short_signals10": [row["signal"] for row in known if row["slack10"] < 0],
        "min_slack10": critical["slack10"] if critical else None,
        "critical_signal10": critical["signal"] if critical else None,
        "critical_extra10": critical["stress10"] if critical else None,
        "critical_original_slack": critical["slack"] if critical else None,
        "buffer10": needed,
        "buffer10_bp_initial": str(Fraction(needed * 10000, feed.START)) if needed is not None else None,
        "buffer_attribution10": _attribution(critical) if critical else None,
        "errors": {kind: _errors(rows, kind) for kind in ERRORS},
    }


def _usd(value):
    return "UNKNOWN" if value is None else format(Fraction(value, feed.USD), ".2f").replace(".", ",")


def _date(value):
    return "UNKNOWN" if value is None else date.fromisoformat(value).strftime("%d.%m.%Y")


def _panel(rows, summary):
    book = summary["B"]
    selected = [row for row in rows if row["slack10"] is not None and row["slack10"] < 0]
    if len(selected) < 2:
        selected += [row for row in rows if row not in selected][:2 - len(selected)]
    if book["buffer10"] is None:
        answer = "Общий запас для B при 10 б.п. за 2020 год остается UNKNOWN"
    else:
        bp = format(Fraction(book["buffer10_bp_initial"]), ".2f").replace(".", ",")
        answer = (f"При 10 б.п. от цен сделок B нужен запас до {_usd(book['buffer10'])} USD "
                  f"({bp} б.п. начального капитала) за 2020 год")
    return {
        "title": "Сколько денег нужно B под следующий пакет",
        "answer": answer,
        "columns": ["Сигнал B", "Зачисление продаж пакета", "Остаток без стресса, USD",
                    "Расход покупок, USD", "Потеря выручки, USD", "Нужный запас, USD"],
        "rows": [
            [_date(row["signal"]), "Продаж нет" if row["sale_net"] == 0 else _date(row["settled"]),
             _usd(row["slack"]), _usd(row["stress10"]["buy"]), _usd(row["stress10"]["sale"]),
             _usd(row["stress10"]["deficit"])]
            for row in selected
        ],
        "note": ("Расходы накоплены по прошлым сделкам до сигнала. Потеря выручки входит с даты ее "
                 "доступности, дата в таблице относится к продажам текущего пакета. Основа денежного "
                 "запаса - начальные 100 000 USD. С 12.06.2020 учет частично сценарный, фактическое "
                 "зачисление неизвестно"),
    }


def study():
    records = feed.packets()
    cases = {c["id"]: settlement(c) for c in records}
    feed.require(len(cases) == len(records), "повтор идентификатора пакета")
    by_book = {
        book: sorted(
            (row for row in cases.values() if row["book"] == book),
            key=lambda row: (row["signal"] is None, row["signal"] or ""),
        )
        for book in feed.BOOKS
    }
    feed.require(len(cases) == 36 and all(len(rows) == 12 for rows in by_book.values()), "число сигналов")
    book_summary = {book: _book_summary(rows) for book, rows in by_book.items()}
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(row["status"] == "OK" for row in cases.values()) else "UNKNOWN",
            "signals": len(cases),
            "initial_capital": feed.START,
            "by_book": book_summary,
        },
        "panel": _panel(by_book["B"], book_summary),
    }
