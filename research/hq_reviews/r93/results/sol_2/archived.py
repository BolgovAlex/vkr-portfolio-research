"""Проверка сохраненных таблиц R92 без вызова дневного цикла"""

from collections import defaultdict
import csv
from pathlib import Path

from capital_gap import compare_history
from driver import CENT_MICRO, MODELS, PAIRS, START_NAV, calendar_grid, require


YEARS = ("2019", "2021")
ARCHIVE = Path("research/hq_reviews/r92/acceptance/output")
CALENDAR = Path("research/hq_reviews/r82/shared/calendar.csv")


def read_table(path):
    with path.open(newline="", encoding="utf-8") as file:
        yield from csv.DictReader(file)


def calendars(root):
    result = {year: [] for year in YEARS}
    for row in read_table(root / CALENDAR):
        require(row["year"] in result, "calendar/year", "Чужой год")
        result[row["year"]].append(row)
    return result


def group_by(root, name, date_field, by_security):
    result = defaultdict(dict)
    for row in read_table(root / ARCHIVE / f"{name}.csv"):
        year, model, date = (row[key] for key in ("year", "model", date_field))
        book = (year, model)
        del row["model"]
        key = f"{name}/{year}/{model}/{date}"
        require(year in YEARS and model in MODELS, key, "Строка вне разрешенной сетки")
        groups = result[book]
        if by_security:
            day = groups.setdefault(date, {})
            security = row["security_id"]
            require(security and security not in day, key, "Пустой или повторный выпуск")
            day[security] = row
        else:
            require(date not in groups, key, "Повтор даты")
            groups[date] = row
    return result


def number(row, field, key, minimum=None):
    value = row.get(field)
    require(value not in ("", None), f"{key}/{field}", "Неизвестное числовое поле", "UNKNOWN")
    try:
        integer = int(value)
    except ValueError:
        require(False, f"{key}/{field}", "Неверная запись целого")
    require(value == str(integer) and (minimum is None or integer >= minimum),
            f"{key}/{field}", "Недопустимое значение")
    return integer


def position_changes(items, prior, prior_marks, key):
    incoming, next_stock, marks, fills = {}, {}, {}, {}
    net_equity = price_move = gross = fees = 0
    for code, row in items.items():
        sub = f"{key}/{code}"
        q0 = number(row, "opening_qty", sub, 0)
        q1 = number(row, "closing_qty", sub, 0)
        qty = number(row, "filled_qty", sub)
        price = number(row, "close_cents", sub, 1)
        require(q1 == q0 + qty, sub, "Акции на закрытии расходятся с исполнением")
        mark = 0
        if q0:
            incoming[code] = q0
            mark = number(row, "previous_mark_cents", sub, 1)
            require(prior_marks.get(code) == mark, sub, "Предыдущая отметка расходится с архивом")
        if q1:
            next_stock[code] = q1
            marks[code] = number(row, "account_mark_cents", sub, 1)
            require(marks[code] == price, sub, "Отметка счета расходится с Close")
        move = q0 * (price - mark) * CENT_MICRO
        trade = qty * price * CENT_MICRO
        equity = (q1 * price - q0 * mark) * CENT_MICRO
        fee = number(row, "fee_micro", sub, 0)
        require(number(row, "price_move_micro", sub) == move
                and number(row, "trade_at_close_micro", sub) == trade
                and number(row, "equity_change_micro", sub) == equity
                and fee == 3 * abs(qty) * price, sub, "Разложение выпуска расходится")
        if qty:
            fills[code] = qty
        net_equity += q1 * price * CENT_MICRO
        price_move += move
        gross += abs(trade)
        fees += fee
    require(incoming == prior, key, "Входящие количества расходятся с предыдущим закрытием")
    return next_stock, marks, fills, (net_equity, price_move, gross, fees)


def lot_evidence(rows, prior, expected_fills, key):
    require(rows, key, "Нет подтвержденной таблицы лотов на сигнал", "UNKNOWN")
    require(prior.keys() <= rows.keys(), key, "В лотах нет входящей позиции", "UNKNOWN")
    targets, orders, filled = {}, {}, {}
    for code, row in rows.items():
        sub = f"{key}/{code}"
        held = number(row, "held", sub, 0)
        targets[code] = number(row, "target", sub, 0)
        desired = number(row, "desired", sub)
        submitted = number(row, "submitted", sub)
        done = number(row, "filled", sub)
        require(held == prior.get(code, 0) and targets[code] - held == desired
                and (submitted == desired if desired < 0 else 0 <= submitted <= desired)
                and done in (0, submitted), sub, "Лот, подача или исполнение расходятся")
        if submitted:
            orders[code] = submitted
        if done:
            filled[code] = done
    require(filled == expected_fills, key, "Исполнение по лотам расходится с остатками")
    return targets, orders


def one_archive(year, model, calendar, daily, positions, lots):
    trading, schedule = calendar_grid(calendar, year)
    require(set(daily) == set(trading[1:]), f"{year}/{model}/daily", "Архив закрытий не совпадает с сеткой")
    require(positions.keys() <= daily.keys(), f"{year}/{model}/positions", "Чужая дата позиций")
    require(lots.keys() == schedule.keys(), f"{year}/{model}/lots", "Нет полного набора сигналов", "UNKNOWN")
    openings = {first: signal for signal, (first, _) in schedule.items()}
    stock, marks, last_nav = {}, {}, START_NAV
    signal = trading[0]
    result = []
    for when in trading[1:]:
        key = f"{year}/{model}/{when}"
        row = daily[when]
        new_stock, new_marks, fills, observed = position_changes(positions.get(when, {}), stock, marks, key)
        totals = tuple(number(row, key_name, key) for key_name in
                       ("stocks_micro", "price_move_micro", "gross_micro", "fees_micro"))
        require(observed == totals, key, "Дневные суммы не сходятся с выпусками")
        equity, move, _, fee = totals
        cash, receivable, unpaid_sales, nav, earned, paid = (
            number(row, name, key, 0) for name in
            ("cash_micro", "rights_micro", "sales_micro", "nav_micro", "earned_micro", "paid_micro")
        )
        require(nav > 0 and cash >= paid and nav == cash + equity + receivable + unpaid_sales
                and nav - last_nav == move + earned - fee, key, "Не сходится баланс или изменение NAV")
        targets, orders = None, {}
        if when in openings:
            signal = openings[when]
            targets, orders = lot_evidence(lots[signal], stock, fills, f"{year}/{model}/{signal}/lots")
        else:
            require(not fills and not fee, key, "Исполнение вне первой сессии")
        result.append(dict(date=when, signal=signal, stock=new_stock, targets=targets, orders=orders,
                           rights=(receivable, earned, paid), free_cash_micro=cash - paid,
                           nav_micro=nav, price_move_micro=move, earned_micro=earned, negative_fees_micro=-fee))
        stock, marks, last_nav = new_stock, new_marks, nav
    return result


def archive_histories(root, dates):
    daily = group_by(root, "daily", "date", False)
    positions = group_by(root, "positions", "date", True)
    lots = group_by(root, "lots", "signal", True)
    reports = []
    for year in YEARS:
        trading, schedule = calendar_grid(dates[year], year)
        books = {}
        for model in MODELS:
            key = year, model
            books[model] = one_archive(year, model, dates[year], daily[key], positions[key], lots[key])
        for name, table in (("daily", daily), ("positions", positions), ("lots", lots)):
            require(table[year, "H"] == table[year, "M"], f"{year}/H-M/{name}",
                    "Равные истории R92 различаются в исходных строках")
        for a, b in PAIRS:
            name = f"{a}-{b}"
            report = compare_history(year, name, books[a], books[b], initial_date=trading[0], first_close=trading[1],
                                     second_signal=list(schedule)[1], rights_scope="PUBLISHED_TOTALS")
            differences = report["counts"]
            if name == "H-M":
                require(not any(differences[f"{item}_differences"] for item in
                                ("targets", "orders", "quantities", "rights", "free_cash", "nav")),
                        f"{year}/{name}", "Равные истории R92 расходятся в публикации")
            else:
                require(all(differences[f"{item}_differences"] for item in ("targets", "orders", "quantities", "nav")),
                        f"{year}/{name}", "В опубликованных историях нет ожидаемого различия")
            reports.append(report)
    return reports
