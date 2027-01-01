from copy import deepcopy
from fractions import Fraction as Q
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r175 import feed
from r175.results.sol_2.api import _project, book, nav, render, study


def fill(name, qty, price):
    order = feed.order(name, qty, price)
    return dict(id=order["id"], name=name, qty=qty, price=price, fee=10 * abs(qty) * price)


def state_before_last_sale():
    qty = dict.fromkeys(feed.NAMES, 0)
    qty.update({name: 80 for name in "DEFGHIJKL"})
    qty["M"] = 38
    return {
        "cash": 24_220_200_000, "qty": qty, "fees": 59_800_000, "due": {},
        "paid": ["sale_A", "sale_B", "sale_C", "div_A", "div_I"],
    }


def row(month, label, state, *, tail=False, prices=None, **trade):
    prices = feed.marks(month) if prices is None else prices
    return dict(
        month=month, label=label, state=state, prices=prices, nav=nav(state, prices),
        risk={"ROBUST": Q(51, 1000) if tail else Q(1, 25)},
        flags={"stock": False, "issue": False, "tail": tail}, **trade,
    )


class AccountTests(unittest.TestCase):
    def test_final_values_and_markup(self):
        self.assertEqual(study(), {
            "fees": [64_750_000, 64_650_000, 68_750_000, 63_486_000],
            "final_nav": [99_858_250_000, 99_861_350_000, 100_014_250_000, 100_142_514_000],
        })
        self.assertEqual(_project(80, False, 100), (63_170_000, 99_876_830_000))

    def test_last_sale_changes_claim_and_fee_not_cash(self):
        before = state_before_last_sale()
        saved = deepcopy(before)
        trade = fill("M", -38, 9700)
        after = book(before, trade)
        self.assertEqual(before, saved)
        self.assertTrue(all(after[k] is not before[k] for k in ("qty", "due", "paid")))
        self.assertEqual(after["cash"], before["cash"])
        self.assertEqual(after["qty"]["M"], 0)
        self.assertEqual(after["fees"], 63_486_000)
        self.assertEqual(after["due"], {"sale_M": 3_682_314_000})
        self.assertEqual(nav(after, feed.marks(3)), study()["final_nav"][-1])
        self.assertEqual(nav(before, feed.marks(3)) - nav(after, feed.marks(3)), trade["fee"])
        with self.assertRaisesRegex(ValueError, "остаток"):
            book(before, fill("M", -50, 9700))
        for due, paid in (({"sale_M": 0}, []), ({}, ["sale_M"])):
            with self.assertRaisesRegex(ValueError, "Повтор"):
                book(before | {"due": due, "paid": paid}, trade)

    def test_exact_purchase_cash_and_zero_fill(self):
        order = fill("I", 1, 10000)
        due = {"div_A": 100_000_000}
        funds = feed.initial() | {"cash": 100_099_999, "due": due}
        with self.assertRaisesRegex(ValueError, "касса"):
            book(funds, order)
        funded = book(funds | {"cash": 100_100_000}, order)
        self.assertEqual((funded["cash"], funded["qty"]["I"], funded["due"]), (0, 1, due))
        canceled = order | {"qty": 0, "fee": 0}
        self.assertEqual(book(funded, canceled), funded)
        with self.assertRaisesRegex(ValueError, "Комиссия"):
            book(funded, canceled | {"fee": 1})
        with self.assertRaisesRegex(ValueError, "Комиссия"):
            book(funds, order | {"fee": order["fee"] - 1})

    def test_nav_requires_marks_only_for_positive_positions(self):
        state = state_before_last_sale()
        prices = feed.marks(3)
        prices.pop("A")
        value = nav(state, prices)
        prices.pop("I")
        with self.assertRaisesRegex(ValueError, "отметки"):
            nav(state, prices)
        self.assertEqual(nav(state, prices | {"I": 0}), value - 8_240_000_000)

    def test_render_shows_partial_fill_and_credit(self):
        before = feed.initial()
        after_ex = before | {"due": {"div_A": 100_000_000}}
        sale = fill("A", -80, 10000)
        sold = book(after_ex, sale)
        buy = fill("I", 40, 10000)
        bought = book(sold, buy)
        paid = bought | {"cash": bought["cash"] + bought["due"]["sale_A"],
                         "due": {"div_A": bought["due"]["div_A"]}, "paid": ["sale_A"]}
        paid_div = paid | {"cash": paid["cash"] + paid["due"]["div_A"],
                           "due": {}, "paid": ["sale_A", "div_A"]}

        trail = [
            row(0, "start", before),
            row(1, "ex_div_A", after_ex),
            row(1, "sale_A", sold, intent=feed.order("A", -80, 10000), submitted=-80, fill=sale),
            row(1, "buy_I", bought, intent=feed.order("I", 80, 10000), submitted=80, fill=buy),
            row(1, "close", bought),
            row(2, "pay_sale_A", paid, prices=feed.marks(1)),
            row(2, "pay_div_A", paid_div, prices=feed.marks(1)),
        ]
        expected = deepcopy(trail)
        text = render(trail)
        self.assertEqual(trail, expected)
        for label in (
            "Покупка I | заявка 80, подано 80, подтверждено 40 акций",
            "Отмена остатка 40 акций, причина - доступный объем",
            "Зачислена выручка за A до пакета покупок, 7 992,00 USD",
            "Зачислен дивиденд A, 100,00 USD",
        ):
            self.assertIn(label, text)

    def test_render_shows_partial_sale_and_open_claim(self):
        before = state_before_last_sale()
        receipt = fill("M", -38, 9700)
        after = book(before, receipt)
        text = render([
            row(3, "mark", before, tail=True),
            row(3, "sale_M", after, intent=feed.order("M", -50, 9700), submitted=-38, fill=receipt),
            row(3, "close", after),
        ])
        for label in (
            "Продажа M | заявка 50, подано 38, подтверждено 38 акций",
            "Сокращение при подаче на 12 акций, причина - фактический остаток",
            "Предупреждение | ES95 выше 5%",
            "NAV 100 142,514 USD",
            "К получению | выручка за M 3 682,314 USD",
        ):
            self.assertIn(label, text)
