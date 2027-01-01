"""Денежное разложение двух фиксированных пакетов R169"""

from dataclasses import dataclass
from fractions import Fraction as Q

from r169 import feed

MODES = ("MAX", "ROBUST")


@dataclass(frozen=True)
class Balance:
    opening: Q
    buys: Q
    matched_sales: Q
    exits: Q

    @property
    def fee(self):
        return feed.F * (self.buys + self.matched_sales + self.exits)

    @property
    def buy_debit(self):
        return (1 + feed.F) * self.buys

    @property
    def matched_credit(self):
        return (1 - feed.F) * self.matched_sales

    @property
    def exit_credit(self):
        return (1 - feed.F) * self.exits

    @property
    def before_receipt(self):
        return self.opening - self.buy_debit

    @property
    def after_receipt(self):
        return self.before_receipt + self.matched_credit + self.exit_credit


def cash_components(book, plan):
    """Точное разложение в долях входящей стоимости, только в памяти"""
    balance = Balance(
        opening=1 - sum(book["c"], feed.ZERO) - book["e"],
        buys=plan["buys"],
        matched_sales=sum((-d for d in plan["d"] if d < 0), feed.ZERO),
        exits=book["e"],
    )
    target = plan["alpha"] * sum(book["x"], feed.ZERO)
    feed.require(
        balance.opening >= 0
        and balance.matched_sales + balance.exits == plan["sales"]
        and balance.fee == plan["fee"]
        and balance.after_receipt == plan["cash"] == 1 - balance.fee - target,
        "STOP_CASH_BALANCE",
    )
    return balance


def _selected_balance(book, mode):
    plan = feed.trade(book, book["k"][mode])
    balance = cash_components(book, plan)
    feed.require(balance.after_receipt >= 0 and feed.fits(plan, book["risk"][mode]), "STOP_ADMISSION")
    return balance


def funding(rows):
    """Сводные счетчики для штаба, одинаковый знаменатель в каждом режиме"""
    result = {
        book: dict(
            active=0, gap=0, cut=0, mix_cut=0, prefunded=dict.fromkeys(MODES, 0),
            newly_funded=0, lost_funding=0, higher_fee=0, lower_cash=0,
        )
        for book in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key in feed.BOOKS:
            book = row["books"][key]
            risk, k = book["risk"], book["k"]
            feed.require(k["ROBUST"] <= min(k["MAX"], k["MIX"]), "STOP_SCALE_ORDER")
            old = _selected_balance(book, "MAX")
            new = _selected_balance(book, "ROBUST")
            released = Q(k["MAX"] - k["ROBUST"], feed.GRID) * sum(book["x"], feed.ZERO)
            fee_change = new.fee - old.fee
            cash_change = new.after_receipt - old.after_receipt
            feed.require(
                new.buys <= old.buys and new.matched_sales >= old.matched_sales
                and old.buys - new.buys + new.matched_sales - old.matched_sales == released
                and abs(fee_change) <= feed.F * released
                and cash_change == released - fee_change,
                "STOP_SCALE_CASH",
            )
            old_ok, new_ok = old.before_receipt >= 0, new.before_receipt >= 0

            group = result[key]
            group["active"] += 1
            group["gap"] += risk["ROBUST"] > risk["MAX"]
            group["cut"] += k["ROBUST"] < k["MAX"]
            group["mix_cut"] += k["ROBUST"] < k["MIX"]
            group["prefunded"]["MAX"] += old_ok
            group["prefunded"]["ROBUST"] += new_ok
            group["newly_funded"] += not old_ok and new_ok
            group["lost_funding"] += old_ok and not new_ok
            group["higher_fee"] += fee_change > 0
            group["lower_cash"] += cash_change < 0
    return result
