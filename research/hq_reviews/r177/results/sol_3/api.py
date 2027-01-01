"""Денежный порог покупки и погашение требований на счете R177"""

from r176.results.sol_3.api import SALES
from r177 import feed


def payments(state, early):
    """Провести зачисления после покупок и до переоценки третьего месяца"""
    second = feed.settle(state, "after", early)
    sales_credit = 0 if early else sum(state["due"][key] for key in SALES)
    dividend_a = state["due"]["div_A"]
    dividend_i = state["qty"]["I"] * feed.UNIT
    feed.require(
        sum(state["due"].values()) == sales_credit + dividend_a
        and second["cash"] == state["cash"] + sales_credit + dividend_a
        and second["due"] == {"div_I": dividend_i},
        "PAYMENTS_SECOND",
    )

    paid = feed.settle(second, "third", early)
    feed.require(
        paid["cash"] == second["cash"] + dividend_i and not paid["due"],
        "PAYMENTS_THIRD",
    )
    return dict(
        second=second,
        paid=paid,
        sales_credit=sales_credit,
        dividend_A=dividend_a,
        dividend_I=dividend_i,
    )


def shortfall(ctx, qty):
    """Дефицит кассы для указанного вектора целых покупок"""
    count = sum(feed.grouped(qty))
    feed.require(
        isinstance(ctx, feed.Context)
        and type(ctx.cash) is int and ctx.cash >= 0
        and type(ctx.debit) is int and ctx.debit > 0,
        "FUNDING_CONTEXT",
    )
    return max(0, count * ctx.debit - ctx.cash)


def study():
    """Сколько из трех продаж нужно для восстановления раннего предела"""
    result = dict(early_capacity=[], late_capacity=[], gap_micro=[], indivisible_sales=[])
    for k in (40, 80):
        snapshot = feed.prev.first(k)
        early, prices = feed.opening(snapshot, True)
        late, late_prices = feed.opening(snapshot, False)
        proceeds = [late["due"][key] for key in SALES]
        one_sale = proceeds[0]
        feed.require(
            one_sale > 0
            and all(amount == one_sale for amount in proceeds)
            and early["cash"] - late["cash"] == sum(proceeds),
            "FUNDING_SALES",
        )
        for bp in (0, 100):
            early_ctx = feed.context(early, prices, bp, "near")
            late_ctx = feed.context(late, late_prices, bp, "near")
            feed.require(early_ctx.nav == late_ctx.nav, "FUNDING_NAV")
            gap = shortfall(late_ctx, feed.control(early_ctx))
            feed.require(gap <= sum(proceeds), "FUNDING_GAP")
            result["early_capacity"].append(early_ctx.max_count)
            result["late_capacity"].append(late_ctx.max_count)
            result["gap_micro"].append(gap)
            result["indivisible_sales"].append((gap + one_sale - 1) // one_sale)
    return result
