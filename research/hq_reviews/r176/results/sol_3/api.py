"""Денежные этапы продолжения учебного счета R176"""

from r175.results.sol_3.api import _copy_state, post
from r176 import feed

SALES = ("sale_A", "sale_B", "sale_C")
FIRST_DUE = feed.old.before_buys(0, False)["due"]
A_DUE = {"div_A": FIRST_DUE["div_A"]}
I_EX = feed.old.dividends("I", 100)


def settle(state, stage, early):
    """Перенести зачисления и открытые права по текущему этапу календаря"""
    feed.require(
        type(stage) is str and stage in ("before", "after", "third") and type(early) is bool,
        "SETTLE_ARGUMENTS",
    )
    current = _copy_state(state)
    due, paid = current["due"], tuple(current["paid"])

    if stage == "third":
        i_amount = current["qty"]["I"] * I_EX["cents"] * feed.CENT
        feed.require(
            paid == (*SALES, "div_A") and due == {"div_I": i_amount},
            "SETTLE_THIRD_RIGHTS",
        )
        return post(current, feed.old.pay("div_I"))

    if stage == "after" and early:
        feed.require(paid == SALES and due == A_DUE, "SETTLE_EARLY_RIGHTS")
    else:
        feed.require(not paid and due == FIRST_DUE, "SETTLE_FIRST_RIGHTS")
        if early or stage == "after":
            for claim in SALES:
                current = post(current, feed.old.pay(claim))

    if stage == "before":
        return current

    current = post(current, feed.old.pay("div_A"))
    return post(current, I_EX)


def study():
    """Проверить ошибочную подачу M при зачислении A до покупки"""
    snapshot = feed.first(0)["state"]
    early = settle(snapshot, "before", True)
    late = settle(snapshot, "before", False)
    counts = []
    for bp in feed.BPS:
        increased = 0
        for k in range(81):
            state, _, order = feed.before_m(k, False, bp)
            premature = post(state, feed.old.pay("div_A"))
            increased += feed.submit(premature, order) > feed.submit(state, order)
        counts.append(increased)

    i_claims = []
    for k, early_mode, bp in feed.PRIMARY:
        # Покупки J-M сохраняют количество I к его отсечке
        state, _, _ = feed.before_m(k, early_mode, bp)
        i_claims.append(settle(state, "after", early_mode)["due"]["div_I"])

    return dict(
        early_late_cash_gap=early["cash"] - late["cash"],
        unpaid_A=late["due"]["div_A"],
        wrong_purchase_counts=counts,
        primary_I_claim=i_claims,
    )
