"""Локальная сверка четырех архивных продаж EXPD без повтора книги."""

from datetime import date
from decimal import Decimal


COMMISSION_RATE = Decimal("0.0003")
EXPD = "CUSIP.302130109"
CASH_FIELDS = ("nav_usd", "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _one(rows, message):
    matches = list(rows)
    _require(len(matches) == 1, message)
    return matches[0]


def _cash_terms(signed_qty, price):
    _require(signed_qty <= 0 and price.is_finite() and price > 0, "Количество или цена продажи")
    gross = -signed_qty * price
    fee = gross * COMMISSION_RATE
    return gross, fee, gross - fee


def sale_available(trade, settlement, first_open, as_of, net):
    """Вклад выручки в кассу на открытие указанной даты в модели S04."""
    trade_day, settlement_day, release_day, as_of_day = map(
        date.fromisoformat, (trade, settlement, first_open, as_of)
    )
    _require(trade_day < settlement_day < release_day, "Выручка доступна только после расчета")
    _require(net.is_finite() and net >= 0, "Отрицательная или неизвестная выручка")
    return net if as_of_day >= release_day else Decimal(0)


def _state_and_timing(book, case, releases):
    signal, trade = case["signal"], case["execution"]
    daily = {row["date"]: row for row in book["daily"]}
    _require(len(daily) == len(book["daily"]), "Повтор даты в архивных состояниях")
    days = sorted(daily)
    trade_index = days.index(trade)
    _require(trade_index > 0 and days[trade_index - 1] == signal,
             "Отсутствует состояние сигнала непосредственно перед исполнением")
    snapshot = book["signals"][signal]
    previous = daily[signal]
    amounts = {name: Decimal(snapshot[name]) for name in CASH_FIELDS}
    _require(all(amounts[name] == Decimal(previous[name]) for name in CASH_FIELDS),
             "Состояние сигнала расходится с последней дневной отметкой")
    _require(
        amounts["nav_usd"] == Decimal(previous["marked_positions_usd"])
        + sum(amounts[name] for name in CASH_FIELDS[1:]),
        "Невязка NAV в архивном состоянии",
    )
    held = Decimal(snapshot["positions"][EXPD])
    _require(held > 0 and held == held.to_integral_value(), "Невалидная исходная позиция EXPD")
    _require(previous["position_count"] == len(snapshot["positions"]),
             "Число позиций не совпало с архивной отметкой")

    release = _one((row for row in releases if row["trade_date"] == trade),
                   "Нет единственной строки календаря расчетов")
    settlement = release["candidate_settlement_date"]
    first_open = release["candidate_first_open_with_proceeds"]
    # Здесь расчетный календарь совпадает с календарем сессий на всем интервале T+2
    _require(release["standard_lag"] == "2" and not release["calendar_difference_days"],
             "Для продажи не подтвержден сопоставимый расчетный лаг")
    _require(days[trade_index + 2:trade_index + 4] == [settlement, first_open],
             "Нарушена дата расчета или первого открытия с выручкой")
    return snapshot, daily, held, amounts, settlement, first_open


def _sale_row(book, case, releases):
    signal, trade = case["signal"], case["execution"]
    _require(case["symbol"] == "EXPD" and case["security_id"] == EXPD,
             "Подмена архивного выпуска EXPD")
    _require(book["order_policy"] == "standard", "Подмена типа книги")
    _require(case["lag"] < signal < trade <= "2020-12-31", "Хронология локальной сверки")
    signed_order = int(case["signed_order"])
    _require(signed_order < 0, "В локальной сверке ожидается продажа")

    snapshot, daily, held, state, settlement, first_open = _state_and_timing(book, case, releases)
    _require(-signed_order <= held, "В архивном состоянии недостаточно акций для продажи")
    batch = _one((x[2] for x in book["submitted"] if x[0] == signal),
                 "Нет единственной архивной подачи")
    order = _one((x for x in batch if x[0] == EXPD), "EXPD отсутствует или повторяется в подаче")
    local = _one((x for x in snapshot["full_local_orders"] if x[0] == EXPD),
                 "EXPD отсутствует или повторяется в решении")
    _require(order == local and Decimal(order[1]) == signed_order, "Поданная продажа расходится с решением")
    sell_limit = Decimal(order[2])

    trade_fills = [x for x in book["fills"] if x[0] == trade]
    archived = _one((x for x in trade_fills if x[1] == EXPD), "Нет единственного исполнения EXPD")
    _, _, fill_qty, fill_price, fill_fee = archived
    price = Decimal(fill_price)
    gross, fee, net = _cash_terms(signed_order, price)
    _require(Decimal(fill_qty) == signed_order and 0 < sell_limit <= price,
             "Архивное исполнение не подтверждает полную продажу по лимиту")
    _require(Decimal(fill_fee) == fee, "Архивная комиссия расходится со ставкой 3 б.п.")

    before = trade_fills[:trade_fills.index(archived)]
    _require(state["unsettled_sales_usd"] == 0 and all(Decimal(x[2]) < 0 for x in before),
             "Для префикса продаж требуется отдельная сверка прежних требований или покупок")
    pending_before = sum((-Decimal(x[2]) * Decimal(x[3]) - Decimal(x[4]) for x in before), Decimal(0))
    sale_nets = sum((-Decimal(x[2]) * Decimal(x[3]) - Decimal(x[4])
                     for x in trade_fills if Decimal(x[2]) < 0), Decimal(0))
    _require(Decimal(daily[trade]["unsettled_sales_usd"]) == sale_nets
             and Decimal(daily[settlement]["unsettled_sales_usd"]) == sale_nets
             and Decimal(daily[first_open]["unsettled_sales_usd"]) == 0,
             "Сохраненные остатки требований не подтверждают отсрочку выручки")

    out = {
        **case,
        "archive_last_mark_date": signal,
        "archive_expd_units": int(held),
        **{f"archive_signal_{name}": value for name, value in state.items()},
        "archive_preceding_same_day_sales": len(before),
        "archive_pending_before_expd_usd": pending_before,
        "archive_settled_before_expd_usd": state["settled_cash_usd"],
        "archive_sell_limit_usd": sell_limit,
        "archive_fill_price_usd": price,
        "archive_signed_fill": signed_order,
        "archive_gross_usd": gross,
        "archive_fee_usd": fee,
        "archive_net_usd": net,
        "settlement_date": settlement,
        "first_spendable_open": first_open,
        "archive_available_on_trade_usd": sale_available(trade, settlement, first_open, trade, net),
        "archive_available_on_settlement_usd": sale_available(trade, settlement, first_open, settlement, net),
        "archive_available_from_first_open_usd": sale_available(trade, settlement, first_open, first_open, net),
        "counterfactual_status": "conditional_at_archived_fill_price",
        "actual_execution_status": "UNKNOWN",
        "actual_spendable_status": "UNKNOWN",
    }
    for prefix, case_prefix in (("lag", "lag"), ("execution", "ex")):
        cap = int(case[f"{case_prefix}_cap"])
        _require(cap >= 0, "Отрицательный потолок")
        qty = -min(-signed_order, cap)
        _require(qty - signed_order == int(case[f"{case_prefix}_cut"]),
                 "Потолок и сокращение не совпали")
        limited_gross, limited_fee, limited_net = _cash_terms(qty, price)
        out.update({
            f"{prefix}_signed_fill": qty,
            f"{prefix}_gross_usd": limited_gross,
            f"{prefix}_fee_usd": limited_fee,
            f"{prefix}_net_usd": limited_net,
            f"{prefix}_shares_sold_delta_vs_archive": signed_order - qty,
            f"{prefix}_fee_delta_vs_archive_usd": limited_fee - fee,
            f"{prefix}_net_delta_vs_archive_usd": limited_net - net,
            f"{prefix}_shares_remaining": int(held) + qty,
            f"{prefix}_pending_after_expd_usd": pending_before + limited_net,
            f"{prefix}_available_on_trade_usd": sale_available(trade, settlement, first_open, trade, limited_net),
            f"{prefix}_available_on_settlement_usd": sale_available(
                trade, settlement, first_open, settlement, limited_net
            ),
            f"{prefix}_available_from_first_open_usd": sale_available(
                trade, settlement, first_open, first_open, limited_net
            ),
        })
    out["execution_minus_lag_shares_sold"] = out["lag_signed_fill"] - out["execution_signed_fill"]
    out["execution_minus_lag_fee_usd"] = out["execution_fee_usd"] - out["lag_fee_usd"]
    out["execution_minus_lag_net_usd"] = out["execution_net_usd"] - out["lag_net_usd"]
    return {key: format(value, "f") if isinstance(value, Decimal) else value for key, value in out.items()}


def build_sales(books, cases, release_rows):
    """Сверить каждую продажу отдельно с ее книгой и сохраненным календарем."""
    keys = {(x["series"], x["signal"], x["security_id"]) for x in cases}
    _require(len(cases) == len(keys) == 4, "Ожидаются четыре разные продажи EXPD")
    return [_sale_row(books[case["series"]], case, release_rows) for case in cases]
