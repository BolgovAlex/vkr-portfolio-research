"""Статическая сверка партий и точное разложение оборота"""

from collections import defaultdict
from fractions import Fraction
from itertools import accumulate
from typing import Any


BOOKS = ("B", "H", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
PARTS = ("net_move", "mandatory_add", "exchange", "gross")
CASH_FIELDS = ("cash_micro", "pending_micro", "rights_micro")
FEE_BP = 3
CENT_MICRO = 10_000
START = "2019-12-31"
END = "2020-12-30"


class InputIssue(ValueError):
    def __init__(self, status: str, key: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key: str, reason: str, status: str = "STOP") -> None:
    if not condition:
        raise InputIssue(status, key, reason)


def integer(row, field: str, key: str, minimum: int | None = 0) -> int:
    value = row.get(field)
    if value is None or value in ("", "UNKNOWN", "STOP"):
        raise InputIssue("STOP" if value == "STOP" else "UNKNOWN", f"{key}/{field}", "нет числового значения")
    try:
        result = int(value)
    except (ValueError, TypeError):
        raise InputIssue("STOP", f"{key}/{field}", "ожидается целое число") from None
    require(minimum is None or result >= minimum, f"{key}/{field}", "значение ниже границы")
    return result


def keyed(rows, columns, name: str):
    result = {}
    for row in rows:
        key = tuple(row.get(field) for field in columns)
        label = f"{name}/" + "/".join(str(part) for part in key)
        require(all(key) and key not in result, label, "пустой или повторный ключ")
        result[key] = row
    return result


def split_turnover(purchases: int, sales: int, mandatory: int) -> dict[str, int]:
    """Минимум при фиксированных G и F и остаток сверх минимума"""
    if purchases < 0 or not 0 <= mandatory <= sales:
        raise ValueError("требуются P >= 0 и 0 <= F <= S")
    net = purchases - sales
    sales_floor = max(mandatory, -net)
    minimum = net + 2 * sales_floor
    gross = purchases + sales
    return dict(
        purchases_micro=purchases, sales_micro=sales, mandatory_sales_micro=mandatory, net_micro=net,
        net_move_micro=abs(net), mandatory_add_micro=minimum - abs(net), exchange_micro=gross - minimum,
        minimum_micro=minimum, gross_micro=gross,
    )


def lot_positions(rows, execution_keys):
    by_day = defaultdict(dict)
    selected = (row for row in rows if (row["model"], row["date"]) in execution_keys)
    for (model, day, sid), row in keyed(selected, ("model", "date", "security_id"), "lots").items():
        key = f"lots/{model}/{day}/{sid}"
        old = integer(row, "prior", key)
        new = integer(row, "current", key)
        require(old > 0 or new > 0, key, "пустой остаток")
        by_day[model, day][sid] = old, new, integer(row, "close_cents", key, 1)
    return by_day


def read_orders(orders, lots, label: str):
    purchases = sales = mandatory = fees = 0
    filled = refused = mandatory_filled = mandatory_refused = mandatory_partial = 0
    for sid, row in orders.items():
        key = f"{label}/{sid}"
        held = integer(row, "held", key)
        sent = integer(row, "sent", key, None)
        count = integer(row, "filled", key, None)
        flag = row.get("required_exit")
        require(flag in ("True", "False"), key, "нет однозначного признака обязательного выхода")
        required = flag == "True"
        require(sent != 0 and sent >= -held and sent * count >= 0 and abs(count) <= abs(sent),
                key, "не согласуются объемы подачи, позиции и исполнения")
        require(not required or held > 0 and sent == -held, key, "обязательный выход подан не на весь остаток")
        old, new, close = lots.get(sid, (0, 0, None))
        require((old, new) == (held, held + count), key, "сделка расходится с двумя остатками")
        fee = integer(row, "fee_micro", key)
        if count == 0:
            require(fee == 0, key, "комиссия за отказ")
            refused += 1
            mandatory_refused += required
            continue
        price = integer(row, "close_cents", key, 1)
        require(price == close, key, "ценовая отметка расходится с ценой сохраненного исполнения")
        notional = abs(count) * price * CENT_MICRO
        require(fee * 10_000 == notional * FEE_BP, key, "комиссия расходится с 3 б.п. номинала")
        fees += fee
        filled += 1
        if count > 0:
            purchases += notional
        else:
            sales += notional
            if required:
                mandatory += notional
                mandatory_filled += 1
                mandatory_partial += count != sent
    unsubmitted = [(old, new) for sid, (old, new, _) in lots.items() if sid not in orders]
    require(all(old == new for old, new in unsubmitted), label, "изменение остатка без поданной строки")
    return {
        **split_turnover(purchases, sales, mandatory), "fee_micro": fees,
        "submitted_orders": len(orders), "filled_orders": filled, "refused_orders": refused,
        "mandatory_filled_orders": mandatory_filled, "mandatory_partial_orders": mandatory_partial,
        "mandatory_refused_orders": mandatory_refused, "unsubmitted_held_positions": len(unsubmitted),
    }


def summarize_batch(model, signal, execution, batch, orders, lots, previous, current):
    key = f"batches/{model}/{signal}"
    require(len(orders) == integer(batch, "lines", key), key, "неполный набор подач", "UNKNOWN")
    totals = read_orders(orders, lots, f"orders/{model}/{signal}")
    close_key = f"accounts/{model}/{execution}"
    require(totals["fee_micro"] == integer(current, "cost_micro", close_key)
            and totals["gross_micro"] == integer(current, "turnover_micro", close_key),
            key, "номинал или комиссия расходятся с сохраненным счетом")
    nav_after = integer(current, "nav_micro", close_key, 1)
    nav_before = nav_after + totals["fee_micro"]
    stock_after = CENT_MICRO * sum(new * cents for _, new, cents in lots.values())
    stock_before = CENT_MICRO * sum(old * cents for old, _, cents in lots.values())
    prior_key = f"accounts/{model}/{previous['date']}"
    cash_like_open = sum(integer(previous, field, prior_key) for field in CASH_FIELDS)
    nav_incoming = cash_like_open + stock_before + integer(current, "earned_micro", close_key)
    require(stock_after == integer(current, "stock_micro", close_key) and nav_before == nav_incoming,
            key, "не сходятся остаток акций и две оценки капитала")
    ratios = {f"{part}_ratio": Fraction(totals[f"{part}_micro"], nav_before) for part in (*PARTS, "minimum")}
    return dict(model=model, signal=signal, execution=execution,
                nav_before_micro=nav_before, nav_incoming_micro=nav_incoming, nav_after_micro=nav_after,
                **totals, **ratios)


def audit_rows(data):
    accounts = keyed(data["accounts"], ("model", "date"), "accounts")
    dates = sorted(day for model, day in accounts if model == "M")
    require(len(dates) == 253 and (dates[0], dates[-1]) == (START, END), "accounts", "неполный календарь", "UNKNOWN")
    require(set(accounts) == {(model, day) for model in BOOKS for day in dates}, "accounts", "разные даты закрытий", "UNKNOWN")
    prev_day = dict(zip(dates[1:], dates))
    month_ends = {day[:7]: day for day in dates[1:]}
    batches = keyed(data["batches"], ("model", "signal"), "batches")
    schedule = {(model, row["execution"]) for (model, _), row in batches.items()}
    require(len(schedule) == len(batches), "batches", "повторное закрытие с партией")
    grid = sorted((signal, row["execution"]) for (model, signal), row in batches.items() if model == "M")
    require([execution[:7] for _, execution in grid] == list(month_ends),
            "batches/M", "в календарном месяце ожидается одна партия", "UNKNOWN")
    require(set(batches) == {(m, sig) for m in BOOKS for sig, _ in grid}, "batches", "неполная общая сетка", "UNKNOWN")
    for model in BOOKS:
        for signal, execution in grid:
            require(signal in dates and execution in prev_day and signal < execution
                    and batches[model, signal]["execution"] == execution,
                    f"batches/{model}/{signal}", "партия вне общей сетки")
    positions = lot_positions(data["lots"], schedule)
    grouped = defaultdict(dict)
    for (m, sig, sid), row in keyed(data["orders"], ("model", "signal", "security_id"), "orders").items():
        key = f"orders/{m}/{sig}/{sid}"
        require((m, sig) in batches and row["execution"] == batches[m, sig]["execution"], key, "подача вне партии")
        grouped[m, sig][sid] = row
    rows = []
    for (model, signal), row in sorted(batches.items()):
        day = row["execution"]
        rows.append(summarize_batch(model, signal, day, row, grouped[model, signal], positions[model, day],
                                    accounts[model, prev_day[day]], accounts[model, day]))
    return rows, month_ends


def year_totals(batches):
    result = {}
    fields = (*PARTS, "minimum")
    for model in BOOKS:
        own = [row for row in batches if row["model"] == model]
        result[model] = dict(
            model=model, batches=len(own),
            **{name: sum(row[name] for row in own) for name in (
                "purchases_micro", "sales_micro", "mandatory_sales_micro", "net_micro", "fee_micro",
                "submitted_orders", "filled_orders", "refused_orders", "mandatory_filled_orders",
                "mandatory_refused_orders", "mandatory_partial_orders", "unsubmitted_held_positions",
            )},
            **{f"{part}_{unit}": sum(row[f"{part}_{unit}"] for row in own)
               for part in fields for unit in ("micro", "ratio")},
        )
    return result


def calendar_differences(batches, month_ends):
    by_book = {m: [r for r in batches if r["model"] == m] for m in BOOKS}
    periods, ranked = [], []
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        running_ratio = dict.fromkeys(PARTS, Fraction(0))
        running_micro = dict.fromkeys(PARTS, 0)
        per_pair = []
        for a, b in zip(by_book[left], by_book[right], strict=True):
            month = a["execution"][:7]
            row: dict[str, Any] = dict(pair=pair, month=month, execution=a["execution"], calendar_close=month_ends[month])
            for name in PARTS:
                diff_ratio = a[f"{name}_ratio"] - b[f"{name}_ratio"]
                diff_micro = a[f"{name}_micro"] - b[f"{name}_micro"]
                running_ratio[name] += diff_ratio
                running_micro[name] += diff_micro
                row.update({f"{name}_pp": 100 * diff_ratio, f"{name}_ytd_pp": 100 * running_ratio[name],
                            f"{name}_micro": diff_micro, f"{name}_ytd_micro": running_micro[name]})
            per_pair.append(row)
        periods.extend(per_pair)
        for name in PARTS:
            field = f"{name}_pp"
            for label, direction in (("POSITIVE", 1), ("NEGATIVE", -1)):
                ordered = sorted((row for row in per_pair if direction * row[field] > 0),
                                 key=lambda row: (-direction * row[field], row["execution"]))
                ranked.extend(
                    dict(pair=pair, part=name, sign=label, rank=rank, month=row["month"], execution=row["execution"],
                         gap_pp=row[field], gap_micro=row[f"{name}_micro"])
                    for rank, row in enumerate(ordered[:3], start=1)
                )
    return periods, ranked


def reduction_frontier(batches, target: Fraction):
    """Строгая граница по числу партий и свидетель в денежных суммах"""
    ordered = sorted(batches, key=lambda row: (-row["exchange_ratio"], row["execution"]))
    capacity = list(accumulate((row["exchange_ratio"] for row in ordered), initial=Fraction(0)))
    actual = sum(row["gross_ratio"] for row in ordered)
    total_exchange = capacity[-1]
    floor = actual - total_exchange
    required = max(Fraction(0), actual - target)
    minimum_count = next((k for k, available in enumerate(capacity) if available >= required), None)
    possible = minimum_count is not None
    proportion = required / total_exchange if total_exchange else None
    if not required:
        proportion = Fraction(0)
    witness = []
    remaining = required
    for rank, (row, prefix) in enumerate(zip(ordered, capacity[1:], strict=True), start=1):
        available = row["exchange_ratio"]
        removed = min(remaining, available) if possible else Fraction(0)
        remaining -= removed
        witness.append(dict(
            model=row["model"], rank=rank, signal=row["signal"], execution=row["execution"],
            nav_before_micro=row["nav_before_micro"], exchange_capacity_ratio=available,
            top_k_capacity_ratio=prefix, witness_removed_ratio=removed,
            witness_removed_micro=removed * row["nav_before_micro"],
        ))
    require(not remaining or not possible, "reduction", "свидетель не снимает требуемый оборот")
    summary = dict(
        actual_ratio=actual, target_ratio=target, floor_ratio=floor, floor_headroom_ratio=target - floor,
        actual_headroom_ratio=target - actual, exchange_ratio=total_exchange, required_reduction_ratio=required,
        exchange_fraction_to_remove=proportion,
        minimum_changed_batches=minimum_count,
        capacity_before_minimum_ratio=capacity[minimum_count - 1] if minimum_count else None,
        capacity_at_minimum_ratio=capacity[minimum_count] if minimum_count is not None else None,
        witness_remaining_turnover_ratio=actual - required if possible else None,
        relaxation_status="FEASIBLE" if possible else "INFEASIBLE",
        observed_turnover_status="PASS" if actual <= target else "FAIL",
        trading_feasibility="UNKNOWN",
    )
    return summary, witness
