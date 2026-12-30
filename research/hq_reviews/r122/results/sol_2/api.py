"""Денежное состояние одной книги из наблюдений R70 и исполнений."""

from collections import defaultdict
from datetime import date
from fractions import Fraction
import re


START_CASH = Fraction(100_000)
MODELS = ("H", "B", "M")
YEARS = ("2019", "2020", "2021")
FIELDS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")
MISSING = (None, "", "UNKNOWN")


def iso_day(value, source):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError(f"{source}: некорректная дата {value!r}")


def exact(value, source) -> Fraction | None:
    if value in MISSING:
        return None
    if type(value) not in (str, int, Fraction):
        raise ValueError(f"{source}: недопустимое число {value!r}")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{source}: недопустимое число {value!r}") from exc


def quantity(value, source) -> int | None:
    if value in MISSING:
        return None
    if type(value) is int or (isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value)):
        result = int(value)
        if result:
            return result
    raise ValueError(f"{source}: исполнение требует ненулевого целого количества")


def required(row, field, source):
    try:
        return row[field]
    except KeyError as exc:
        raise ValueError(f"{source}: отсутствует поле {field}") from exc


def indexed(rows, fields, source):
    result = {}
    for row in rows:
        key = tuple(required(row, field, source) for field in fields)
        if key in result:
            raise ValueError(f"{source}: дубликат ключа {key}")
        result[key] = row
    return result


def same_book(key, year, model, dates, source):
    y, m, d = key[:3]
    if y != year or m != model or iso_day(d, source) not in dates:
        raise ValueError(f"{source}: строка вне книги или календаря {key}")


def total(*values: Fraction | None) -> Fraction | None:
    result = Fraction(0)
    for value in values:
        if value is None:
            return None
        result += value
    return result


def difference(now, before):
    return now - before if now is not None and before is not None else None


def cash_observations(accounts, year, model, dates):
    out = {}
    for key, row in indexed(accounts, ("year", "model", "date"), "accounts").items():
        same_book(key, year, model, dates, "accounts")
        out[key[2]] = tuple(exact(required(row, field, "accounts"), f"accounts {key}/{field}") for field in FIELDS)
    return out


def stock_values(valuations, year, model, dates):
    out = {}
    for key, row in indexed(valuations, ("year", "model", "date"), "valuations").items():
        same_book(key, year, model, dates, "valuations")
        amount = exact(required(row, "stocks", "valuations"), f"valuations {key}/stocks")
        if amount is not None and amount < 0:
            raise ValueError(f"valuations: отрицательная стоимость акций {key}")
        out[key[2]] = amount
    return out


def fills_by_session(fills, year, model, dates, seed):
    out = defaultdict(list)
    for key, row in indexed(fills, ("year", "model", "date", "issue"), "fills").items():
        same_book(key, year, model, dates, "fills")
        if not isinstance(key[3], str) or not key[3] or key[2] == seed:
            raise ValueError(f"fills: недопустимый выпуск или исполнение в начальной точке {key}")
        source = f"fills {key}"
        qty = quantity(required(row, "qty", source), source)
        price = exact(required(row, "price", source), source)
        fee = exact(required(row, "fee", source), source)
        if (price is not None and price <= 0) or (fee is not None and fee < 0):
            raise ValueError(f"{source}: цена должна быть положительной, комиссия неотрицательной")
        out[key[2]].append((qty, price, fee))
    return out


def trade_summary(lines):
    buy = sale = fee = Fraction(0)
    buy_missing = sale_missing = fee_missing = False
    purchases = sales = 0
    for qty, price, cost in lines:
        if cost is None:
            fee_missing = True
        else:
            fee += cost
        if qty is None:
            buy_missing = sale_missing = True
        elif qty > 0:
            purchases += 1
            if price is None:
                buy_missing = True
            else:
                buy += qty * price
        else:
            sales += 1
            if price is None:
                sale_missing = True
            else:
                sale += -qty * price
    buy_gross = None if buy_missing else buy
    sale_gross = None if sale_missing else sale
    fees = None if fee_missing else fee
    net = sale - buy - fee if not (buy_missing or sale_missing or fee_missing) else None
    return dict(trade_net=net, buy_gross=buy_gross, sale_gross=sale_gross,
                fees=fees, fill_count=len(lines), buy_count=purchases, sale_count=sales)


def account(calendar, accounts, fills, valuations):
    """Отчетная касса, требования, NAV и остаток денежного перехода по датам."""
    keys = indexed(calendar, ("year", "model", "date"), "calendar")
    books = {(year, model) for year, model, _ in keys}
    if len(books) != 1:
        raise ValueError("calendar: нужна одна пара год и книга")
    year, model = next(iter(books))
    if year not in YEARS or model not in MODELS:
        raise ValueError(f"calendar: неизвестная пара {(year, model)}")
    days = sorted(iso_day(day, "calendar") for _, _, day in keys)
    seed = f"{int(year) - 1}-12-31"
    if days[0] != seed or days[-1] > f"{year}-12-31":
        raise ValueError(f"calendar: срез книги должен начинаться {seed} и заканчиваться в {year}")
    dates = set(days)
    cash_rows = cash_observations(accounts, year, model, dates)
    stock_rows = stock_values(valuations, year, model, dates)
    trades = fills_by_session(fills, year, model, dates, seed)
    start = (START_CASH, Fraction(0), Fraction(0))
    observed_start = cash_rows.get(seed, (None, None, None))
    if any(v is not None and v != declared for v, declared in zip(observed_start, start)):
        raise ValueError("accounts: денежные поля начальной даты противоречат пустому счету на 100000 USD")
    if stock_rows.get(seed) not in (None, Fraction(0)):
        raise ValueError("valuations: начальный пустой портфель имеет ненулевую стоимость")

    output = []
    previous_cash, previous_pending, previous_rights = start
    cumulative_trade = cumulative_other = Fraction(0)
    previous_date = ""
    for day in days:
        initial = day == seed
        cash, pending, rights = start if initial else cash_rows.get(day, (None, None, None))
        stocks = Fraction(0) if initial else stock_rows.get(day)
        movement = trade_summary(trades[day])
        dc = difference(cash, previous_cash)
        dp = difference(pending, previous_pending)
        dr = difference(rights, previous_rights)
        money_change = total(dc, dp, dr)
        other = difference(money_change, movement["trade_net"])
        cumulative_trade = total(cumulative_trade, movement["trade_net"])
        cumulative_other = total(cumulative_other, other)
        money_total = total(cash, pending, rights)
        tracked_money = total(START_CASH, cumulative_trade, cumulative_other)
        nav = total(stocks, cash, pending, rights)
        output.append(dict(
            year=year, model=model, date=day, cash=cash, pending=pending, rights=rights,
            stocks=stocks, nav=nav, other=other, **movement,
            money_total=money_total, delta_cash=dc, delta_pending=dp, delta_rights=dr,
            money_change=money_change, cash_overstatement=total(pending, rights),
            cumulative_trade_net=cumulative_trade, cumulative_other=cumulative_other,
            tracked_money=tracked_money, bridge_error=difference(money_total, tracked_money),
            previous_date=previous_date,
            cash_source="INITIAL_TERMS" if initial else "R70_ACCOUNTS" if cash is not None else "UNKNOWN",
            pending_source="INITIAL_TERMS" if initial else "R70_ACCOUNTS" if pending is not None else "UNKNOWN",
            rights_source="INITIAL_TERMS" if initial else "R70_ACCOUNTS" if rights is not None else "UNKNOWN",
            stocks_source="INITIAL_TERMS" if initial else "VALUATIONS" if stocks is not None else "UNKNOWN",
            nav_status="READY" if nav is not None else "UNKNOWN",
        ))
        previous_cash, previous_pending, previous_rights = cash, pending, rights
        previous_date = day
    return output
