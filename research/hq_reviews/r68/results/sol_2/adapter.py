import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


START = 100_000_000_000
CENT = 10_000
BP = 10_000
BOOKS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
RATES = (0, 3, 5, 10, 25, 50)
BALANCES = ("cash_micro", "stock_micro", "pending_micro", "rights_micro", "nav_micro")
FLOWS = ("price_micro", "earned_micro", "paid_micro", "cost_micro", "turnover_micro")
PHASE = {"OPEN": 0, "CLOSE_CASH": 1, "CLOSE_PENDING": 2, "SIGNAL_RESERVE": 3}


class EvidenceError(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason, "status": status}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise EvidenceError(key, reason, status)


def indexed(path, keys, fields=()):
    records = {}
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            header = reader.fieldnames or ()
            need(len(set(header)) == len(header) and set((*keys, *fields)) <= set(header),
                 path.name, "Заголовок не соответствует схеме")
            for row in reader:
                need(None not in row and all(v is not None for v in row.values()),
                     f"{path.name}/{reader.line_num}", "Число полей строки не совпало со схемой")
                index = tuple(row[k] for k in keys)
                key = "/".join((path.name, *index))
                need(all(index) and index not in records, key, "Пустой или повторный ключ")
                records[index] = row
    except FileNotFoundError as error:
        raise EvidenceError(path.name, "Отсутствует закрепленная таблица", "UNKNOWN") from error
    return records


def integer(row, field, key, minimum=None):
    raw = row.get(field)
    if raw in (None, "", "UNKNOWN"):
        raise EvidenceError(key + "/" + field, "Нет обязательного числового значения", "UNKNOWN")
    try:
        value = int(raw)
    except (ValueError, TypeError) as error:
        raise EvidenceError(key + "/" + field, "Ожидается целое число") from error
    need(minimum is None or value >= minimum, key + "/" + field, "Значение вне допустимого диапазона")
    return value


def day(value, key):
    try:
        normalized = date.fromisoformat(value).isoformat()
    except (ValueError, TypeError) as error:
        raise EvidenceError(key, "Ожидается дата ISO") from error
    need(value == normalized, key, "Ожидается дата ISO")
    return value


@dataclass(frozen=True)
class Affine:
    zero_micro: int
    per_bp_micro: int

    def at(self, rate):
        return self.zero_micro + self.per_bp_micro * rate


@dataclass(frozen=True)
class Constraint:
    model: str
    date: str
    phase: str
    available: Affine
    required: Affine

    def margin(self, rate):
        return self.available.at(rate) - self.required.at(rate)

    @property
    def when(self):
        return self.date, PHASE[self.phase]

    @property
    def limit(self):
        slack = self.margin(0)
        cost = self.required.per_bp_micro - self.available.per_bp_micro
        need(slack >= 0 and cost >= 0, self.key, "Неверная область неотрицательной ставки")
        return Fraction(slack, cost) if cost else None

    @property
    def key(self):
        return f"{self.model}/{self.date}/{self.phase}"


ZERO = Affine(0, 0)


def funding_requirement(nominal):
    return Affine(nominal, nominal // BP)


def money_available(gross, charged_nominal):
    return Affine(gross, -(charged_nominal // BP))


def read_orders(table, batches, daily):
    prepared = []
    for (model, signal, security), row in table.items():
        key = f"orders.csv/{model}/{signal}/{security}"
        need((model, signal) in batches, key, "Заявка вне сохраненного пакета")
        execution = row["execution"]
        need(execution == batches[model, signal]["execution"] and (model, execution) in daily,
             key, "Заявка привязана к другой дате исполнения")
        held = integer(row, "held", key, 0)
        sent = integer(row, "sent", key)
        filled = integer(row, "filled", key)
        limit = integer(row, "limit_cents", key, 1)
        close = integer(row, "close_cents", key, 1)
        recorded_fee = integer(row, "fee_micro", key, 0)
        need(sent != 0 and min(0, sent) <= filled <= max(0, sent) and held + sent >= 0,
             key, "Количество вне сохраненной заявки или остатка")
        need(not filled or (close - limit) * filled <= 0, key, "Сохраненное исполнение вышло за лимит")
        per_bp = abs(filled) * close
        need(recorded_fee == 3 * per_bp, key + "/fee_micro", "Сумма комиссии не совпала со ставкой 3 б.п.")
        raw = row["release"]
        if filled < 0:
            need(raw not in ("", "UNKNOWN"), key + "/release", "Нет даты освобождения выручки", "UNKNOWN")
            day(raw, key + "/release")
            need(raw > execution, key + "/release", "Продажа финансирует сумму до расчетов")
        else:
            need(not raw, key + "/release", "Дата расчетов без исполненной продажи")
        prepared.append({
            "model": model, "signal": signal, "execution": execution, "security_id": security,
            "side": "BUY" if sent > 0 else "SELL", "sent": sent, "filled": filled,
            "limit_cents": limit, "close_cents": close, "release": raw or "NOT_APPLICABLE",
            "limit_buy_micro": max(0, sent) * limit * CENT,
            "nominal_micro": per_bp * CENT, "fee_per_bp_micro": per_bp, "recorded_fee_micro": recorded_fee,
        })
    return prepared


def calendar(daily):
    need({m for m, _ in daily} == set(BOOKS), "accounts.csv/model", "Ожидаются три независимых счета")
    dates = sorted({d for _, d in daily})
    for d in dates:
        day(d, "accounts.csv/" + d)
    need(len(dates) > 1, "accounts.csv/dates", "Нет переходов между оценками", "UNKNOWN")
    for m in BOOKS:
        for d in dates:
            need((m, d) in daily, f"accounts.csv/{m}/{d}", "Нет сохраненной оценки", "UNKNOWN")
    return dates


def records(daily, model, dates, orders):
    buy, sell, release = defaultdict(int), defaultdict(int), defaultdict(int)
    initial = daily[model, dates[0]]
    for name in BALANCES:
        expected = START if name in ("cash_micro", "nav_micro") else 0
        need(integer(initial, name, f"accounts.csv/{model}/{dates[0]}", 0) == expected,
             f"accounts.csv/{model}/{dates[0]}/{name}", "Начальный баланс расходится с 100 000 USD в кассе")
    for order in orders:
        gross, d = order["nominal_micro"], order["execution"]
        if order["filled"] > 0:
            buy[d] += gross
        elif order["filled"] < 0:
            sell[d] += gross
            due = order["release"]
            need(due in dates or due > dates[-1], f"orders.csv/{model}/{d}/{order['security_id']}/release",
                 "Внутри окна освобождение должно приходиться на сохраненную сессию")
            release[due] += gross
    paid = bought = sold = released = 0
    previous_nav, previous_rights = START, 0
    rows = [{"model": model, "date": dates[0], "cash": money_available(START, 0), "opening": None,
             "pending": ZERO, "paid_micro": 0, "buy_micro": 0, "sell_micro": 0, "release_micro": 0,
             "cum_buy_micro": 0, "cum_released_sell_micro": 0, "cum_paid_micro": 0, "recorded_cash_micro": START,
             "recorded_pending_micro": 0, "nav_micro": START, "rights_micro": 0, "price_micro": 0, "earned_micro": 0,
             "recorded_fee_micro": 0}]
    for d in dates[1:]:
        r = daily[model, d]
        key = f"accounts.csv/{model}/{d}"
        cash_obs, equity, pending_obs, rights, nav = (integer(r, k, key, 0) for k in BALANCES)
        move, earned, receipts, cost, turnover = (integer(r, k, key, None if k == "price_micro" else 0) for k in FLOWS)
        released += release[d]
        opening = money_available(START + paid + released - bought, bought + released)
        bought += buy[d]
        sold += sell[d]
        paid += receipts
        cash = money_available(START + paid + released - bought, bought + released)
        pending = money_available(sold - released, sold - released)
        need(opening.at(3) >= funding_requirement(buy[d]).at(3), key + "/open", "Покупка при 3 б.п. не обеспечена")
        need(cash.at(3) == cash_obs, key + "/cash_micro", "Касса при 3 б.п. не совпала")
        need(pending.at(3) == pending_obs, key + "/pending_micro", "Выручка к расчету при 3 б.п. не совпала")
        need(cost == 3 * (buy[d] + sell[d]) // BP and turnover == buy[d] + sell[d],
             key + "/cost_turnover", "Комиссия или номинал не совпали с исполнениями")
        need(rights == previous_rights + earned - receipts, key + "/rights_micro", "Не замкнулась очередь прав")
        need(nav == cash_obs + equity + pending_obs + rights == previous_nav + move + earned - cost,
             key + "/nav_micro", "Не замкнулась исходная оценка")
        rows.append({"model": model, "date": d, "cash": cash, "opening": opening, "pending": pending,
                     "paid_micro": receipts, "buy_micro": buy[d], "sell_micro": sell[d], "release_micro": release[d],
                     "cum_buy_micro": bought, "cum_released_sell_micro": released, "cum_paid_micro": paid,
                     "recorded_cash_micro": cash_obs, "recorded_pending_micro": pending_obs, "nav_micro": nav,
                     "rights_micro": rights, "price_micro": move, "earned_micro": earned, "recorded_fee_micro": cost})
        previous_nav, previous_rights = nav, rights
    return rows


def binding(constraints):
    finite = [(limit, c.when, c.model, c) for c in constraints if (limit := c.limit) is not None]
    return min(finite, key=lambda x: x[:3])[-1] if finite else None


def failure(constraints, rate):
    return next((c for c in constraints if c.margin(rate) < 0), None)


def constraints_for(model, batches, orders, rows):
    by_day = {row["date"]: row for row in rows}
    holdings_dates = list(by_day)
    upcoming = dict(zip(holdings_dates, holdings_dates[1:]))
    collected = defaultdict(list)
    for row in orders:
        collected[row["signal"]].append(row)
    requirements = []
    for r in rows[1:]:
        d = r["date"]
        requirements.extend((Constraint(model, d, "OPEN", r["opening"], funding_requirement(r["buy_micro"])),
                             Constraint(model, d, "CLOSE_CASH", r["cash"], ZERO),
                             Constraint(model, d, "CLOSE_PENDING", r["pending"], ZERO)))
    reserves = {}
    for (book, signal), batch in sorted(batches.items()):
        if book != model:
            continue
        key = f"batches.csv/{model}/{signal}"
        execution = batch["execution"]
        need(upcoming.get(signal) == execution, key + "/execution", "Исполнение не в следующую сессию")
        used = collected[signal]
        need(integer(batch, "lines", key, 0) == len(used), key + "/lines", "Число заявок в пакете не совпало")
        required = funding_requirement(sum(r["limit_buy_micro"] for r in used))
        need(required.at(3) == integer(batch, "reserve_micro", key, 0),
             key + "/reserve_micro", "Резерв покупок при 3 б.п. не совпал")
        c = Constraint(model, signal, "SIGNAL_RESERVE", by_day[signal]["cash"], required)
        need(c.margin(3) >= 0, key + "/reserve_micro", "Исходный пакет не покрыт кассой")
        reserves[signal] = c
        requirements.append(c)
    return sorted(requirements, key=lambda x: x.when), reserves


def analyze(folder):
    """Статическая свертка опубликованной выборки без новых заявок и оценок NAV"""
    try:
        daily = indexed(folder / "accounts.csv", ("model", "date"), (*BALANCES, *FLOWS))
        batches = indexed(folder / "batches.csv", ("model", "signal"), ("execution", "reserve_micro", "lines"))
        raw = indexed(folder / "orders.csv", ("model", "signal", "security_id"),
                      ("execution", "held", "sent", "filled", "limit_cents", "close_cents", "fee_micro", "release"))
        dates = calendar(daily)
        for model, signal in batches:
            need((model, signal) in daily, f"batches.csv/{model}/{signal}", "Сигнал вне окна счета")
        orders = read_orders(raw, batches, daily)
        accounts, requirements, reserves, totals = {}, {}, {}, {}
        for m in BOOKS:
            one = [r for r in orders if r["model"] == m]
            rows = records(daily, m, dates, one)
            accounts[m] = rows
            requirements[m], reserves[m] = constraints_for(m, batches, one, rows)
            totals[m] = {"submitted": len(one), "filled": sum(bool(r["filled"]) for r in one),
                         "buy_micro": sum(r["buy_micro"] for r in rows), "sell_micro": sum(r["sell_micro"] for r in rows),
                         "price_micro": sum(r["price_micro"] for r in rows), "earned_micro": sum(r["earned_micro"] for r in rows),
                         "end_nav_micro": rows[-1]["nav_micro"], "commission_micro": sum(r["recorded_fee_micro"] for r in rows)}
        return {"status": "OK", "dates": dates, "orders": orders, "batches": batches, "accounts": accounts,
                "requirements": requirements, "reserves": reserves, "totals": totals}
    except EvidenceError as error:
        return {"status": error.issue["status"], "issues": [error.issue]}
