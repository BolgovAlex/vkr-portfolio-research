"""Окончательное подтверждение покупки на учебном счете R176"""

from collections.abc import Mapping

from r175 import feed as previous_feed
from r175.results.sol_1.api import submit
from r175.results.sol_2.api import book
from r175.results.sol_4.api import execute
from r176 import feed


_REPORT_FIELDS = {"id", "name", "price", "qty"}


def confirm(state, order, size, report, seen):
    """Провести подтвержденную покупку и закрыть заявку одним отчетом"""
    feed.require(isinstance(order, Mapping), "Формат намерения")
    feed.require(isinstance(report, Mapping) and report.keys() == _REPORT_FIELDS, "Поля отчета")
    feed.require(
        isinstance(seen, list) and all(isinstance(item, str) and item.strip() for item in seen),
        "Журнал подтверждений",
    )

    order_id, intended = order.get("id"), order.get("qty")
    price, qty = report["price"], report["qty"]
    feed.require(
        type(intended) is int and intended > 0 and type(size) is int and 0 <= size <= intended,
        "Размер подачи покупки",
    )
    feed.require(
        report["id"] == order_id and report["name"] == order.get("name")
        and type(price) is int and price == order.get("limit"),
        "Связь отчета с заявкой",
    )
    feed.require(type(qty) is int and 0 <= qty <= size, "Подтвержденное количество")
    feed.require(order_id not in seen, "Повтор подтверждения")

    # Отчет задает точный исполненный объем и не передает комиссию
    fill = execute(order, size, {"price": price, "size": qty})
    return book(state, fill), [*seen, order_id]


def study():
    """Перебрать допустимые подтверждения M на закрепленной фикстуре"""
    result = dict(submitted=[], full_sale_from=[], unfilled_at_25=[], excess_fee_at_25=[])
    for bp in feed.BPS:
        state, _, order = feed.before_m(80, True, bp)
        size = submit(state, order)
        sale = previous_feed.order("M", -50, previous_feed.marks(3)["M"])
        sold = []
        fees = []
        for qty in range(size + 1):
            after, _ = confirm(state, order, size, feed.report(order, qty), [])
            sold.append(-submit(after, sale))
            fees.append(after["fees"] - state["fees"])

        result["submitted"].append(size)
        first_full_sale = next((qty for qty, avail in enumerate(sold) if avail == 50), None)
        result["full_sale_from"].append(first_full_sale)
        result["unfilled_at_25"].append(50 - sold[25] if size >= 25 else None)
        result["excess_fee_at_25"].append(fees[size] - fees[25] if size >= 25 else None)
    return result
