"""Денежные сверки и оборот партий по сохраненным оценкам"""

from collections import defaultdict
from datetime import date
from fractions import Fraction as F
from typing import Any


BOOKS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
BALANCES = ("cash_micro", "pending_micro", "rights_micro", "stock_micro", "nav_micro")
FLOWS = ("price_micro", "earned_micro", "paid_micro", "cost_micro", "turnover_micro")
CLASSES = ("entry", "increase", "reduce", "full_exit", "required_exit")
CENT_MICRO = 10_000
FEE_BP = 3


class Defect(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}
        self.status = status


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Defect(status, key, reason)


def integer(value: str | int | None, key: str, minimum: int | None = 0) -> int:
    if value is None or value in ("", "UNKNOWN"):
        raise Defect("UNKNOWN", key, "нет необходимого значения")
    try:
        result = int(value)
    except (ValueError, TypeError):
        raise Defect("STOP", key, "ожидается целое число") from None
    need(minimum is None or result >= minimum, key, "значение ниже допустимой границы")
    return result


def iso_day(value, key):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise Defect("STOP", key, "ожидается дата YYYY-MM-DD")


def index(rows, columns, name):
    result = {}
    for row in rows:
        key = tuple(row.get(field) for field in columns)
        label = f"{name}/" + "/".join(str(part) for part in key)
        need(all(isinstance(part, str) and part for part in key) and key not in result, label, "пустой или повторный ключ")
        result[key] = row
    return result


def read_accounts(rows):
    result = index(rows, ("model", "date"), "accounts")
    dates_by_model = {model: set() for model in BOOKS}
    for model, today in result:
        key = f"accounts/{model}/{today}"
        need(model in BOOKS, key, "неизвестная книга")
        dates_by_model[model].add(iso_day(today, key))
    dates = sorted(dates_by_model[BOOKS[0]])
    need(len(dates) > 1, "accounts", "нет переходов", "UNKNOWN")
    need(all(days == set(dates) for days in dates_by_model.values()), "accounts", "разные даты закрытий", "UNKNOWN")
    return result, dates


def account(row, key, initial):
    balances = {field: integer(row.get(field), f"{key}/{field}", 1 if field == "nav_micro" else 0) for field in BALANCES}
    need(sum(balances[field] for field in BALANCES[:-1]) == balances["nav_micro"], key, "компоненты не восстанавливают NAV")
    if initial:
        need(balances["cash_micro"] == balances["nav_micro"] and all(row.get(field) in ("", "0") for field in FLOWS),
             key, "начальный снимок должен содержать только деньги")
        return balances
    return {**balances, **{field: integer(row.get(field), f"{key}/{field}", None if field == "price_micro" else 0) for field in FLOWS}}


def lots_by_day(rows, valid):
    result = defaultdict(dict)
    for (model, today, sid), row in index(rows, ("model", "date", "security_id"), "lots").items():
        key = f"lots/{model}/{today}/{sid}"
        need((model, today) in valid, key, "позиция вне общего календаря счетов")
        prior, current = (integer(row.get(field), f"{key}/{field}") for field in ("prior", "current"))
        need(prior > 0 or current > 0, key, "пустая строка позиции")
        previous_mark = integer(row.get("prior_cents"), f"{key}/prior_cents", 1) if prior else None
        close = integer(row.get("close_cents"), f"{key}/close_cents", 1)
        result[model, today][sid] = dict(prior=prior, current=current, prior_cents=previous_mark, close_cents=close)
    return result


def dividends_by_day(rows, valid):
    result = defaultdict(lambda: {"earned": 0, "paid": 0})
    indexed = index(rows, ("model", "date", "kind", "security_id", "origin"), "dividends")
    for (model, today, kind, sid, origin), row in indexed.items():
        key = f"dividends/{model}/{today}/{kind}/{sid}/{origin}"
        need((model, today) in valid and kind in ("earned", "paid"), key, "событие вне журнала или другого вида")
        need(iso_day(origin, key) <= today and (kind != "earned" or origin == today), key, "неверная дата права")
        result[model, today][kind] += integer(row.get("amount_micro"), key)
    return result


def read_batches(batches, orders, valid):
    result, pairs = {}, defaultdict(list)
    for (model, signal), row in index(batches, ("model", "signal"), "batches").items():
        key = f"batches/{model}/{signal}"
        execution = iso_day(row.get("execution"), f"{key}/execution")
        need((model, signal) in valid and (model, execution) in valid and signal < execution,
             key, "сигнал или исполнение вне календаря")
        need((model, execution) not in result, key, "две партии на одном закрытии")
        result[model, execution] = row
        pairs[model].append((signal, execution))
    canonical = sorted(pairs[BOOKS[0]])
    need(bool(canonical), "batches.csv", "нет сохраненных партий", "UNKNOWN")
    need(all(sorted(pairs[model]) == canonical for model in BOOKS), "batches.csv", "разная сетка партий", "UNKNOWN")

    by_batch = defaultdict(dict)
    for (model, signal, sid), row in index(orders, ("model", "signal", "security_id"), "orders").items():
        day = row.get("execution")
        key = f"orders/{model}/{signal}/{sid}"
        need((model, day) in result and result[model, day]["signal"] == signal, key, "подача вне закрепленной партии")
        by_batch[model, day][sid] = row
    return result, by_batch


def classify_order(held, filled, required):
    if filled == 0:
        return "refused"
    if filled > 0:
        return "entry" if held == 0 else "increase"
    if required:
        return "required_exit"
    return "full_exit" if held + filled == 0 else "reduce"


def order_rows(raw, lots, model, batch):
    signal, execution = batch["signal"], batch["execution"]
    result = []
    for sid, source in sorted(raw.items()):
        key = f"orders/{model}/{signal}/{sid}"
        held = integer(source.get("held"), f"{key}/held")
        sent, filled = (integer(source.get(field), f"{key}/{field}", None) for field in ("sent", "filled"))
        limit = integer(source.get("limit_cents"), f"{key}/limit_cents", 1)
        fee = integer(source.get("fee_micro"), f"{key}/fee_micro")
        flag = source.get("required_exit")
        need(flag in ("True", "False"), key, "неверный признак обязательного выхода")
        required = flag == "True"
        need(sent != 0 and sent >= -held and filled * sent >= 0 and abs(filled) <= abs(sent), key,
             "подача или исполнение выходят за допустимое количество")
        need(not required or held > 0 and sent == -held, key, "пакет не выводит обязательный остаток")
        lot = lots.get(sid, {"prior": 0, "current": 0})
        need(lot["prior"] == held and lot["current"] == held + filled, key, "подача и исполнение не согласуются с остатками")
        close = integer(source.get("close_cents"), f"{key}/close_cents", 1) if filled else None
        if close is not None:
            need(close == lot["close_cents"] and (close - limit) * sent <= 0, key, "цена расходится с отметкой или лимитом")
        nominal = abs(filled) * close * CENT_MICRO if close is not None else 0
        need(fee * 10_000 == nominal * FEE_BP, f"{key}/fee_micro", "комиссия расходится с 3 б.п. номинала")
        result.append(dict(
            model=model, signal=signal, execution=execution, security_id=sid, held=held, sent=sent, filled=filled,
            required_exit=required, category=classify_order(held, filled, required), gross_micro=nominal,
            fee_micro=fee, reserve_micro=max(sent, 0) * limit * (CENT_MICRO + FEE_BP),
        ))
    quantities = {row["security_id"]: row["filled"] for row in result}
    need(all(item["current"] - item["prior"] == quantities.get(sid, 0) for sid, item in lots.items()),
         f"orders/{model}/{signal}", "изменение количества без сохраненного исполнения")
    return result


def value_lots(lots, previous, key):
    incoming = {sid: (item["prior"], item["prior_cents"]) for sid, item in lots.items() if item["prior"]}
    need(incoming == previous, key, "входящие количества или цены расходятся с предыдущим закрытием")
    values = {sid: item["current"] * item["close_cents"] * CENT_MICRO for sid, item in lots.items() if item["current"]}
    old_mark = sum(item["prior"] * item["close_cents"] * CENT_MICRO for item in lots.values())
    past_value = sum(shares * cents * CENT_MICRO for shares, cents in previous.values())
    return values, old_mark, old_mark - past_value


def cashlike(account):
    return sum(account[field] for field in BALANCES[:3])


def summarize_batch(model, batch, orders, before, now, old_mark, earned, start_nav, signal_balance):
    signal, execution = batch["signal"], batch["execution"]
    key = f"batches/{model}/{signal}"
    reserved = integer(batch.get("reserve_micro"), f"{key}/reserve_micro")
    need(integer(batch.get("lines"), f"{key}/lines") == len(orders), key, "число сохраненных подач расходится с описью")
    need(sum(row["reserve_micro"] for row in orders) == reserved <= signal_balance["cash_micro"],
         key, "лимитный резерв расходится с заявками или кассой сигнала")
    buys = sum(row["gross_micro"] for row in orders if row["filled"] > 0)
    sells = sum(row["gross_micro"] for row in orders if row["filled"] < 0)
    turnover = buys + sells
    fees = sum(row["fee_micro"] for row in orders)
    need(turnover == now["turnover_micro"] and fees == now["cost_micro"], key, "сделки не восстанавливают оборот или расходы дня")
    from_after = now["nav_micro"] + fees
    from_incoming = cashlike(before) + earned + old_mark
    need(from_after == from_incoming and from_after > 0, key, "не совпадают две оценки капитала до исполнения")
    need(cashlike(now) == cashlike(before) + earned + sells - buys - fees, key,
         "деньги и требования не согласуются с нетто денежных потоков")
    filled = sum(row["filled"] != 0 for row in orders)
    classes = {f"{kind}_micro": sum(row["gross_micro"] for row in orders if row["category"] == kind) for kind in CLASSES}
    need(sum(classes.values()) == turnover, key, "разложение оборота не восстанавливает номинал")
    return dict(
        model=model, signal=signal, execution=execution, orders=len(orders), filled=filled, refused=len(orders) - filled,
        buy_micro=buys, sell_micro=sells, turnover_micro=turnover, fee_micro=fees, reserve_micro=reserved,
        nav_after_micro=now["nav_micro"], nav_before_from_after_micro=from_after,
        nav_before_from_incoming_micro=from_incoming, incoming_stock_mark_micro=old_mark,
        incoming_cash_micro=before["cash_micro"], incoming_pending_micro=before["pending_micro"],
        incoming_rights_micro=before["rights_micro"], earned_before_trade_micro=earned,
        nav_signal_micro=signal_balance["nav_micro"], nav_initial_micro=start_nav,
        turnover_s01=F(turnover, from_after), turnover_from_signal=F(turnover, signal_balance["nav_micro"]),
        turnover_from_initial=F(turnover, start_nav), **classes,
    )


def audit(data) -> dict[str, Any]:
    """Проверить сохраненные строки и измерить оборот и доли без движения счета"""
    try:
        accounts, dates = read_accounts(data["accounts"])
        valid = accounts.keys()
        batches, orders = read_batches(data["batches"], data["orders"], valid)
        holdings = lots_by_day(data["lots"], valid)
        dividends = dividends_by_day(data["dividends"], valid)
        parsed = {key: account(row, "/".join(("accounts", *key)), key[1] == dates[0]) for key, row in accounts.items()}
        need(len({parsed[model, dates[0]]["nav_micro"] for model in BOOKS}) == 1, "accounts/start", "разный начальный капитал")
        snapshots, results, executions = [], [], []
        for model in BOOKS:
            previous_positions = {}
            previous = parsed[model, dates[0]]
            for sequence, today in enumerate(dates):
                key = model, today
                label = f"accounts/{model}/{today}"
                now = parsed[key]
                lots = holdings[key]
                values, old_mark, price_change = value_lots(lots, previous_positions, label)
                need(sum(values.values()) == now["stock_micro"], label, "позиции не восстанавливают стоимость акций")
                batch = batches.get(key)
                earned, paid = dividends[key]["earned"], dividends[key]["paid"]
                if sequence == 0:
                    need(not batch and not lots and not earned and not paid, label, "потоки на начальной оценке")
                else:
                    need((now["earned_micro"], now["paid_micro"], now["price_micro"]) == (earned, paid, price_change),
                         label, "переоценка, начисления или выплаты не согласуются с исходными строками")
                    need(now["nav_micro"] - previous["nav_micro"] == price_change + earned - now["cost_micro"],
                         label, "потоки не восстанавливают изменение NAV")
                    if batch is None:
                        need(all(item["prior"] == item["current"] for item in lots.values())
                             and now["cost_micro"] == now["turnover_micro"] == 0
                             and cashlike(now) - cashlike(previous) == earned, label, "сделка или денежный разрыв вне партии")
                    else:
                        fills = order_rows(orders[key], lots, model, batch)
                        results.append(summarize_batch(model, batch, fills, previous, now, old_mark, earned,
                                                       parsed[model, dates[0]]["nav_micro"], parsed[model, batch["signal"]]))
                        executions.extend(fills)
                snapshots.append(dict(
                    model=model, date=today, phase="INITIAL" if sequence == 0 else "EXECUTION" if batch else "BETWEEN",
                    nav_micro=now["nav_micro"], stock_micro=now["stock_micro"], stock_share=F(now["stock_micro"], now["nav_micro"]),
                    issue_shares={sid: F(value, now["nav_micro"]) for sid, value in values.items()},
                ))
                previous_positions = {sid: (item["current"], item["close_cents"]) for sid, item in lots.items() if item["current"]}
                previous = now
    except Defect as error:
        return dict(status=error.status, issues=[error.issue], batches=[], executions=[], snapshots=[])
    return dict(status="OK", issues=[], dates=dates, batches=results, executions=executions, snapshots=snapshots)
