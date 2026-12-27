"""Проверка ключей, единиц и исходного номинального журнала R68"""

from collections import Counter
from datetime import date

from stress import FEE_BP, MICRO_PER_CENT, MODELS


MONEY_FIELDS = ("cash_micro", "stock_micro", "pending_micro", "rights_micro")
FLOW_FIELDS = ("price_micro", "earned_micro", "paid_micro", "cost_micro", "turnover_micro")
ORDER_AMOUNTS = ("held", "sent", "filled", "limit_cents", "close_cents", "fee_micro")


def day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Дата вне формата YYYY-MM-DD {value!r}")
    return parsed


def named_model(row):
    model = row["model"]
    if model not in MODELS:
        raise ValueError(f"Неизвестный счет {model!r}")
    return model


def read_accounts(rows):
    accounts = {model: {} for model in MODELS}
    for row in rows:
        model = named_model(row)
        day(row["date"])
        model_rows = accounts[model]
        if row["date"] in model_rows:
            raise ValueError(f"Повтор счета {model} {row['date']}")
        balances = {field: int(row[field]) for field in (*MONEY_FIELDS, "nav_micro")}
        if balances["nav_micro"] != sum(balances[field] for field in MONEY_FIELDS):
            raise ValueError(f"Несогласованный капитал {model} {row['date']}")
        if balances["nav_micro"] <= 0:
            raise ValueError(f"Неположительный капитал {model} {row['date']}")
        flows = {field: None if row[field] == "" else int(row[field]) for field in FLOW_FIELDS}
        model_rows[row["date"]] = {**balances, **flows}

    calendar = sorted(accounts[MODELS[0]])
    if len(calendar) < 2 or any(sorted(items) != calendar for items in accounts.values()):
        raise ValueError("Разные или неполные календари счетов")
    for model, items in accounts.items():
        first = items[calendar[0]]
        if any(first[field] is not None for field in FLOW_FIELDS):
            raise ValueError(f"Начальный снимок содержит потоки {model}")
        for prior, current in zip(calendar, calendar[1:]):
            item = items[current]
            if any(item[field] is None for field in FLOW_FIELDS):
                raise ValueError(f"Пропуск в потоке {model} {current}")
            change = item["nav_micro"] - items[prior]["nav_micro"]
            if change != item["price_micro"] + item["earned_micro"] - item["cost_micro"]:
                raise ValueError(f"Разрыв в исходном капитале {model} {current}")
    return accounts, calendar


def read_batches(rows, calendar):
    previous = {current: prior for prior, current in zip(calendar, calendar[1:])}
    batches = {}
    for row in rows:
        model = named_model(row)
        execution = row["execution"]
        signal = row["signal"]
        key = (model, execution)
        if key in batches or previous.get(execution) != signal:
            raise ValueError(f"Повтор пакета или неверная дата сигнала {key}")
        count = int(row["lines"])
        if count < 0:
            raise ValueError(f"Отрицательное число строк пакета {key}")
        batches[key] = (signal, count)
    return batches


def read_orders(rows, batches):
    orders = []
    order_keys = set()
    close_prices = {}
    order_counts = Counter()
    commissions = Counter()
    turnover = Counter()
    for source in rows:
        row = dict(source)
        model = named_model(row)
        batch_key = (model, row["execution"])
        security = row["security_id"]
        key = (*batch_key, security)
        if not security or "/" in security or key in order_keys:
            raise ValueError(f"Повтор заявки или неверный выпуск {key}")
        if batch_key not in batches or batches[batch_key][0] != row["signal"]:
            raise ValueError(f"Нет пакета для заявки {key}")
        for field in ORDER_AMOUNTS:
            row[field] = int(row[field])
        if row["required_exit"] not in ("True", "False"):
            raise ValueError(f"Неизвестный признак обязательного выхода {key}")
        row["required_exit"] = row["required_exit"] == "True"
        sent = row["sent"]
        fill = row["filled"]
        close = row["close_cents"]
        limit = row["limit_cents"]
        if min(close, limit) <= 0:
            raise ValueError(f"Неположительная цена {key}")
        if sent == 0 or row["held"] < 0 or row["held"] + min(sent, 0) < 0:
            raise ValueError(f"Неверное количество для подачи {key}")
        if sent * fill < 0 or abs(fill) > abs(sent):
            raise ValueError(f"Неверный объем исполнения {key}")
        if (fill > 0 and close > limit) or (fill < 0 and close < limit):
            raise ValueError(f"Исполнение за исходным лимитом {key}")
        price_key = (row["execution"], security)
        if close_prices.setdefault(price_key, close) != close:
            raise ValueError(f"Разные закрытия одного выпуска {price_key}")
        if row["fee_micro"] != FEE_BP * abs(fill) * close:
            raise ValueError(f"Комиссия расходится с 3 б.п. {key}")
        if fill < 0:
            if day(row["release"]) <= day(row["execution"]):
                raise ValueError(f"Неверная дата расчета {key}")
        elif row["release"]:
            raise ValueError(f"Дата расчета без продажи {key}")
        order_keys.add(key)
        orders.append(row)
        order_counts[batch_key] += 1
        commissions[batch_key] += row["fee_micro"]
        turnover[batch_key] += abs(fill) * close * MICRO_PER_CENT

    for key, (_, count) in batches.items():
        if order_counts[key] != count:
            raise ValueError(f"Число заявок расходится с пакетом {key}")
    return orders, commissions, turnover


def prepare(order_rows, account_rows, batch_rows):
    """Сверяет сохраненный журнал без моделирования новых проводок"""
    accounts, calendar = read_accounts(account_rows)
    batches = read_batches(batch_rows, calendar)
    orders, commissions, turnover = read_orders(order_rows, batches)
    for model, items in accounts.items():
        for current in calendar[1:]:
            key = (model, current)
            if (items[current]["cost_micro"], items[current]["turnover_micro"]) != (
                commissions[key], turnover[key]
            ):
                raise ValueError(f"Комиссия или оборот расходятся со снимком {key}")
    return {
        "orders": orders,
        "account_rows": len(calendar) * len(MODELS),
        "batch_rows": len(batches),
        "start": calendar[0],
        "end": calendar[-1],
        "initial_nav": {model: accounts[model][calendar[0]]["nav_micro"] for model in MODELS},
        "end_nav": {model: accounts[model][calendar[-1]]["nav_micro"] for model in MODELS},
    }
