"""Дневной счет по сохраненным исполнениям и проводкам."""

from collections import defaultdict
from datetime import date
import re


START = "2019-12-31"
END = "2020-12-30"
START_CASH = 100_000 * 1_000_000
MICRO_PER_CENT = 10_000
MODELS = ("H", "B", "M")
MISSING = (None, "", "UNKNOWN")


def iso_day(value, source):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"{source}: некорректная дата {value!r}")


def integer(value, source, *, signed=False):
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value):
        result = int(value)
    else:
        raise ValueError(f"{source}: ожидалось целое число, получено {value!r}")
    if result < 0 and not signed:
        raise ValueError(f"{source}: недопустимая отрицательная сумма {result}")
    return result


def boolean(value, source):
    if isinstance(value, bool):
        return value
    if value in ("True", "False"):
        return value == "True"
    raise ValueError(f"{source}: некорректный признак {value!r}")


def indexed(rows, fields, source):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as exc:
            raise ValueError(f"{source}: отсутствует поле {exc.args[0]}") from exc
        if key in result:
            raise ValueError(f"{source}: дубликат ключа {key}")
        result[key] = row
    return result


def require_key(model, day, book, days, source):
    if model != book or iso_day(day, source) not in days:
        raise ValueError(f"{source}: строка вне книги или календаря ({model}, {day})")


def group_marks(rows, book, days):
    result = defaultdict(dict)
    for (model, day, issue), row in indexed(rows, ("model", "date", "issue"), "marks").items():
        require_key(model, day, book, days, "marks")
        if not isinstance(issue, str) or not issue:
            raise ValueError(f"marks: некорректный выпуск {issue!r}")
        source = f"marks {model}/{day}/{issue}"
        value = row["close_cents"]
        cents = None if value in MISSING else integer(value, source)
        if cents == 0:
            raise ValueError(f"{source}: отметка должна быть положительной")
        result[day][issue] = cents
    return result


def group_flows(rows, book, days):
    result = {}
    for (model, day), row in indexed(rows, ("model", "date"), "flows").items():
        require_key(model, day, book, days, "flows")
        source = f"flows {model}/{day}"
        result[day] = (
            integer(row["known_earned_micro"], source),
            integer(row["known_paid_micro"], source),
            integer(row["known_rights_micro"], source),
            boolean(row["cash_unknown"], source),
            boolean(row["rights_unknown"], source),
        )
    if set(result) != days:
        raise ValueError(f"flows: пропущены даты книги {book}: {sorted(days - result.keys())}")
    return result


def group_transfers(rows, book, days, end):
    result = defaultdict(dict)
    for (model, day, issue), row in indexed(rows, ("model", "date", "issue"), "transfers").items():
        require_key(model, day, book, days, "transfers")
        source = f"transfers {model}/{day}/{issue}"
        if day == START or not isinstance(issue, str) or not issue:
            raise ValueError(f"{source}: исполнение в начальной точке или отсутствует выпуск")
        filled = integer(row["filled"], source, signed=True)
        buy = integer(row["buy_micro"], source)
        sale = integer(row["sale_micro"], source)
        fee = integer(row["fee_micro"], source)
        release = row["release"]
        if filled > 0:
            if buy <= fee or sale or release != "":
                raise ValueError(f"{source}: противоречивое движение покупки")
        elif filled < 0:
            if buy or not sale:
                raise ValueError(f"{source}: противоречивое движение продажи")
            iso_day(release, source)
            if release <= day or (release <= end and release not in days):
                raise ValueError(f"{source}: расчет должен приходиться на будущее открытие книги")
        elif buy or sale or fee or release != "":
            raise ValueError(f"{source}: отказ не создает денежного движения")
        result[day][issue] = filled, buy, sale, fee, release
    return result


def stock_marks(positions, quote):
    partial = 0
    missing = []
    for issue, qty in sorted(positions.items()):
        cents = quote.get(issue)
        if cents is None:
            missing.append(issue)
        else:
            partial += qty * cents * MICRO_PER_CENT
    return partial, missing


def price_change(positions, previous_mark, closing_mark):
    amount = 0
    for issue, qty in positions.items():
        prev, today = previous_mark.get(issue), closing_mark.get(issue)
        if prev is None or today is None:
            return None
        amount += qty * (today - prev) * MICRO_PER_CENT
    return amount


def _account(calendar, transfers, marks, flows):
    dates = indexed(calendar, ("model", "date"), "calendar")
    books = {model for model, _ in dates}
    if len(books) != 1 or next(iter(books)) not in MODELS:
        raise ValueError("calendar: нужна одна книга H, B или M")
    book = next(iter(books))
    days = sorted(iso_day(day, "calendar") for _, day in dates)
    if days[0] != START or days[-1] > END:
        raise ValueError(f"calendar: срез должен начинаться {START} и заканчиваться не позже {END}")
    live_days = set(days)
    quotes = group_marks(marks, book, live_days)
    available_flows = group_flows(flows, book, live_days)
    movements = group_transfers(transfers, book, live_days, days[-1])

    positions = {}
    pending = defaultdict(int)
    previous_mark = {}
    cash = START_CASH
    cash_unknown = False
    output = []
    for day in days:
        prior_positions = dict(positions)
        opening_unknown = cash_unknown
        released = pending.pop(day, 0)
        opening_cash = cash + released
        buy_debit = new_receivable = cost = turnover = 0
        for issue, (filled, buy, sale, fee, release) in sorted(movements[day].items()):
            current = positions.get(issue, 0) + filled
            if current < 0:
                raise ValueError(f"transfers {book}/{day}/{issue}: исполнение выше остатка")
            if current:
                positions[issue] = current
            else:
                positions.pop(issue, None)
            if filled < 0:
                pending[release] += sale
            buy_debit += buy
            new_receivable += sale
            cost += fee
            turnover += buy - fee if filled > 0 else sale + fee

        earned, paid, rights, income_cash_unknown, rights_unknown = available_flows[day]
        cash_unknown |= income_cash_unknown
        cash = opening_cash - buy_debit + paid
        pending_total = sum(pending.values())
        close = quotes[day]
        known_stock, missing = stock_marks(positions, close)
        stock = None if missing else known_stock
        nav = None if cash_unknown or rights_unknown or stock is None else cash + pending_total + rights + stock
        output.append(dict(
            model=book, date=day, positions=dict(sorted(positions.items())), known_cash_micro=cash,
            pending_micro=pending_total, known_rights_micro=rights, stock_micro=stock,
            cash_unknown=cash_unknown, rights_unknown=rights_unknown, nav_micro=nav,
            pending_by_date=dict(sorted(pending.items())), prior_positions=prior_positions,
            known_stock_micro=known_stock, unknown_mark_issues=missing,
            opening_known_cash_micro=opening_cash, opening_cash_unknown=opening_unknown,
            released_micro=released, buy_debit_micro=buy_debit, new_receivable_micro=new_receivable,
            known_paid_micro=paid, known_earned_micro=earned, price_micro=price_change(prior_positions, previous_mark, close),
            cost_micro=cost, turnover_micro=turnover, status="READY" if nav is not None else "UNKNOWN",
        ))
        previous_mark = close
    return output


def account(calendar, transfers, marks, flows):
    """Состояние на закрытии каждой даты физического среза одной книги."""
    try:
        return _account(calendar, transfers, marks, flows)
    except KeyError as exc:
        # В группах входов имя поля устанавливается на границе разбора
        field = exc.args[0]
        if field in ("filled", "buy_micro", "sale_micro", "fee_micro", "release"):
            source = "transfers"
        elif field == "close_cents":
            source = "marks"
        else:
            source = "flows"
        raise ValueError(f"{source}: отсутствует обязательное поле {field}") from exc
