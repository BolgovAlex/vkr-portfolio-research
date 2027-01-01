"""Доступная касса, резерв и требования на известных этапах TEST"""

from decimal import Decimal, localcontext

from r184.feed import FEE_BP
from r184.results.sol_3.api import events
from r184.results.sol_4.api import fill
from r185 import feed


def _document(value, label):
    feed.require(value is not None, label, "UNKNOWN")
    feed.require(type(value) is dict, label)
    return value


def _reserve(package):
    orders = _document(package.get("buys"), "нет заявок на покупку")
    total = 0
    for order in orders.values():
        feed.require(order is not None, "нет заявки", "UNKNOWN")
        feed.require(type(order) is list and len(order) == 2, "заявка на покупку")
        qty, limit = (feed.integer(value, 1) for value in order)
        total += qty * limit * (feed.CENT + FEE_BP)
    reserve = feed.integer(package.get("reserve"))
    feed.require(reserve == total, "резерв по покупкам")
    return reserve


def _confirmed(orders, records, buy):
    lines = _document(records, "нет проведенных строк")
    reports = {}
    for key, row in lines.items():
        feed.exact(row, ("qty", "price", "fee", "net"))
        feed.integer(row["fee"])
        net = row["net"]
        feed.require(net is not None, "нет денежного потока", "UNKNOWN")
        feed.require(type(net) is int and (net <= 0 if buy else net >= 0), "знак денежного потока")
        reports[key] = [row["qty"], row["price"]]
    feed.require(fill(orders, reports) == lines, "суммы проведенных строк")
    return lines


def _open_row(claim, amount):
    return dict(amount=amount, kind=claim.split("/")[1], status="PENDING")


def wallet(s):
    """Показать денежное состояние на текущем подтвержденном этапе"""
    _document(s, "нет состояния")
    stage = feed.stage(s)
    ctx = feed.snapshot(s.get("book"))
    model = s.get("model")
    feed.require(model is not None, "нет метода", "UNKNOWN")
    feed.require(model in feed.MODELS, "метод")
    choices = _document(s.get("choices"), "нет планов")
    choice = _document(choices.get(model), "нет плана метода")
    ticket = _document(choice.get("ticket"), "нет пакета")

    available = ctx["cash"]
    old_pending = sum(ctx["claims"].values())
    rows = {claim: _open_row(claim, amount) for claim, amount in ctx["claims"].items()}
    sale_pending = dividend_pending = None
    credited = 0

    if stage == "plan":
        reserved = _reserve(ticket)
    else:
        sale_stage = _document(s.get("sales"), "нет этапа продаж")
        sales = _confirmed(ticket.get("sells"), sale_stage.get("sales"), buy=False)
        new_sales = {
            f'{ctx["step"]}/S/{name}': line["net"] for name, line in sales.items() if line["net"]
        }
        sale_pending = sum(new_sales.values())
        rows.update({claim: _open_row(claim, amount) for claim, amount in new_sales.items()})
        guard = _document(sale_stage.get("guard"), "нет разрешения покупок")
        reserved = _reserve(guard)

        if stage in ("buys", "close"):
            buy_stage = _document(s.get("buys"), "нет этапа покупок")
            buys = _confirmed(guard["buys"], buy_stage.get("buys"), buy=True)
            debit = -sum(line["net"] for line in buys.values())
            feed.require(debit <= reserved <= available, "касса и резерв покупок")
            available -= debit
            reserved = 0

        if stage == "close":
            close = _document(s.get("close"), "нет закрытия")
            reply = _document(close.get("reply"), "нет ответа закрытия")
            data = _document(reply.get("data"), "нет фактов закрытия")
            feed.require(feed.integer(data.get("step")) == ctx["step"], "шаг закрытия")
            credits = data.get("credits")
            payments = events(ctx, sales, credits, data.get("dividends"))
            recorded = close.get("payments")
            feed.exact(recorded, ("claims", "credited", "earned", "sales_net"))
            for key in ("credited", "earned", "sales_net"):
                feed.integer(recorded[key])
            for amount in _document(recorded["claims"], "нет переноса требований").values():
                feed.integer(amount, 1)
            feed.require(recorded == payments, "проводки закрытия")

            credited = payments["credited"]
            dividend_pending = payments["earned"]
            available += credited
            old_pending -= credited
            rows.update({claim: _open_row(claim, amount) for claim, amount in payments["claims"].items()})
            for claim, paid in credits.items():
                if paid:
                    rows[claim]["status"] = "PAID"

            result = _document(close.get("result"), "нет следующего счета")
            next_ctx = feed.snapshot(result.get("book"))
            feed.require(
                next_ctx["step"] == ctx["step"] + 1 and next_ctx["cash"] == available
                and next_ctx["claims"] == payments["claims"],
                "перенос денег и требований",
            )

    feed.require(0 <= reserved <= available, "резерв выше доступной кассы")
    return dict(
        available=available, reserved=reserved, free=available - reserved,
        old_pending=old_pending, sale_pending=sale_pending, dividend_pending=dividend_pending,
        credited=credited, rows=rows,
    )


def _bp(amount, nav):
    if not nav:
        return None
    with localcontext() as context:
        context.prec = 60
        return f"{Decimal(10_000 * amount) / nav:.6f}"


def study():
    """Проверить независимые денежные ошибки на девяти сохраненных переходах"""
    cases = []
    for model in feed.MODELS:
        plan = feed.plan(model)
        planned = wallet(plan)
        nav = feed.snapshot(plan["book"])["nav"]
        for mode in feed.MODES:
            sold = wallet(feed.sold(model, mode))
            bought = wallet(feed.traded(model, mode))
            closed = wallet(feed.closed(model, mode))
            sale, old_credit = sold["sale_pending"], closed["credited"]
            cases.append(dict(
                model=model, mode=mode, start_nav=nav,
                stages=dict(plan=planned, sales=sold, buys=bought, close=closed),
                reserve_released_after_sales=planned["reserved"] - sold["reserved"],
                reserve_unused_after_buys=sold["reserved"] - (sold["available"] - bought["available"]),
                premature_sale=dict(
                    overstatement=sale, bp=_bp(sale, nav),
                    hypothetical_available=sold["available"] + sale,
                ),
                repeated_credit=dict(
                    overstatement=old_credit, bp=_bp(old_credit, nav),
                    hypothetical_available=closed["available"] + old_credit,
                ),
                without_confirmation=dict(
                    withheld=old_credit, bp=_bp(old_credit, nav),
                    cash_excluding_credit=closed["available"] - old_credit,
                    status="UNKNOWN",
                ),
            ))
    return dict(
        cases=cases,
        max_premature_sale=max(row["premature_sale"]["overstatement"] for row in cases),
        max_repeated_credit=max(row["repeated_credit"]["overstatement"] for row in cases),
    )
