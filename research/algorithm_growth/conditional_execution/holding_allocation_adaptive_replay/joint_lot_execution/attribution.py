"""Точное денежное разложение исполненных корзин."""

from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F

from .selection import FEE

NAV_FIELDS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


def cohort(book, prices, execution):
    """Отнести оценки и права к купленным лотам по датированным проводкам."""
    end = book["daily"][-1]
    bought, sales = {}, []
    gross = fees = F(0)
    for day, name, size, price, fee in book["fills"]:
        if day != execution:
            continue
        size, price, fee = F(size), F(price), F(fee)
        if fee != abs(size) * price * F(FEE):
            raise ValueError(f"Комиссия {day} {name} отличается от 3 б.п.")
        if size < 0:
            sales.append((name, size, price, fee))
        else:
            if size == 0 or name in bought:
                raise ValueError("Повтор исполнения или нулевой размер покупки")
            bought[name] = size
            gross += size * price
            fees += fee

    lots = dict(bought)
    common_rights = {}
    paid = unsettled = F(0)
    for row in book["dated_rights"]:
        if row["date"] <= execution:
            continue
        name = row["security_id"]
        opening = lots.get(name, F(0))
        total_open = F(row["opening_lots"])
        if not 0 <= opening <= total_open:
            raise ValueError(f"Права не сходятся с купленными лотами {name}")
        ratio = F(row["split_ratio"])
        per_share = F(row["cash_per_share_usd"])
        if ratio <= 0 or per_share < 0 or (ratio != 1 and per_share):
            raise ValueError(f"Неизвестный тип смены количества или выплаты {name}")
        if opening:
            lots[name] = opening * ratio
        if per_share:
            raw_date = row["payable_on"]
            payable = (
                date.fromisoformat(raw_date) if isinstance(raw_date, str) else raw_date
            )
            amount = opening * per_share
            if payable <= end["date"]:
                paid += amount
            else:
                unsettled += amount
            common = (total_open - opening) * per_share
            key = row["date"], name, payable
            if key in common_rights:
                raise ValueError(f"Повтор начисления {name}")
            if common:
                common_rights[key] = common

    held = {name: F(q) for name, q in end["positions"].items()}
    common_positions = {
        name: quantity - lots.get(name, F(0))
        for name, quantity in held.items()
        if quantity != lots.get(name, F(0))
    }
    if any(quantity > held.get(name, F(0)) for name, quantity in lots.items()):
        raise ValueError("Конечные позиции не покрывают восстановленные купленные лоты")
    value = sum((q * F(prices[name]) for name, q in lots.items()), F(0))
    return {
        "executed_lots": bought,
        "terminal_lots": lots,
        "gross_buys_usd": gross,
        "buy_fees_usd": fees,
        "marked_bought_lots_usd": value,
        "payments_on_bought_lots_usd": paid,
        "receivables_on_bought_lots_usd": unsettled,
        "purchase_payoff_usd": value + paid + unsettled - gross - fees,
        "common_positions": common_positions,
        "common_rights": common_rights,
        "sales": sorted(sales),
    }


def compare(left, right, left_cohort, right_cohort, signal_nav):
    """Сверить разность NAV с разностью чистой стоимости двух корзин."""
    if any(
        left_cohort[key] != right_cohort[key]
        for key in ("sales", "common_positions", "common_rights")
    ):
        raise ValueError("Продажи, удерживаемые остатки или общие права расходятся")
    components = {key: F(left[key]) - F(right[key]) for key in NAV_FIELDS}
    nav_gap = F(left["nav_usd"]) - F(right["nav_usd"])
    v1, v2 = (item["purchase_payoff_usd"] for item in (left_cohort, right_cohort))
    if sum(components.values(), F(0)) != nav_gap or nav_gap != v1 - v2:
        raise ValueError(
            "Разность NAV расходится с изменением четырех частей или payoff корзин"
        )
    b1, b2 = (item["gross_buys_usd"] for item in (left_cohort, right_cohort))
    composition = min(b1, b2) * (v1 / b1 - v2 / b2) if b1 and b2 else None
    with localcontext() as context:
        context.prec = 50
        left_growth = (D(left["nav_usd"]) / D(signal_nav)).ln()
        right_growth = (D(right["nav_usd"]) / D(signal_nav)).ln()
        growth = left_growth - right_growth
    return {
        "nav_delta_usd": nav_gap,
        "nav_components_delta_usd": components,
        "log_growth_delta": growth,
        "left_net_log_growth": left_growth,
        "right_net_log_growth": right_growth,
        "composition_usd": composition,
        "volume_usd": nav_gap - composition if composition is not None else None,
        "different_execution": left_cohort["executed_lots"]
        != right_cohort["executed_lots"],
    }
