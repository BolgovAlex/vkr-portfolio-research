from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import daily, render


def state(cash=0, pending=0, rights=0, equity=0):
    return dict(cash=cash, pending=pending, rights=rights, equity=equity, nav=cash + pending + rights + equity)


def day(opening, closing, **fields):
    return {
        **closing, "opening": opening, "book": "B", "id": "B/2020-01-02",
        "date": "2020-01-02", "previous": "2019-12-31", "signal": "2019-12-31",
        "phase": "MODEL", "execution_day": True,
        "earned": 0, "fee": 0, "paid_net": 0, "settled_sales_net": 0, "buy_debit": 0,
        "price_change": 0, "cash_change": closing["cash"] - opening["cash"],
        "accruals": [], "payments": [], **fields,
    }


def purchase():
    return day(
        state(cash=100000000000), state(cash=90183756010, equity=9813300000),
        assets={"X": dict(h=0, l=105, sent=105, q=105, m=94510000, p=93460000, v=93460000,
                          fee=2943990, earned=0, paid=0)},
        fee=2943990, buy_debit=9816243990,
    )


class DailyTests(unittest.TestCase):
    def test_purchase_revaluation_cancels_execution_advantage(self):
        r = daily(purchase())
        self.assertEqual((r["movement"], r["gap"]), (-110250000, -110250000))
        self.assertEqual((r["start"], r["final"], r["fee"], r["net"]), (100000000000, 99997056010, 2943990, -2943990))
        self.assertEqual(r["assets"]["X"]["net"], r["net"])
        self.assertIn("чистый вклад -2,94399 USD", render(r))

    def test_closed_position_has_no_closing_mark_and_proceeds_stay_pending(self):
        c = day(
            state(cash=50000000, equity=80000000), state(cash=50000000, pending=83974800),
            assets={"X": dict(h=4, l=0, sent=-4, q=-4, m=20000000, p=21000000, v=None,
                              fee=25200, earned=0, paid=0)},
            price_change=4000000, fee=25200,
        )
        r = daily(c)
        self.assertEqual((r["movement"], r["gap"], r["net"]), (0, -4000000, 3974800))
        self.assertEqual(r["sale_net"], 83974800)
        self.assertEqual(r["cash_change"], 0)

    def test_payment_after_exit_and_zero_event_do_not_create_income(self):
        c = day(
            state(cash=80000000, rights=1250000), state(cash=81250000), execution_day=False,
            assets={
                key: dict(h=0, l=0, sent=0, q=0, m=None, p=None, v=None, fee=0, earned=0, paid=paid)
                for key, paid in (("X", 1250000), ("Y", 0))
            },
            payments=[dict(security_id="X", origin="2019-12-12", planned="2020-01-02", amount_micro=1250000)],
            accruals=[dict(security_id="Y", origin="2020-01-02", planned="2020-01-09", amount_micro=0)],
            paid_net=1250000,
        )
        r = daily(c)
        self.assertEqual((r["earned"], r["net"], r["cash_change"]), (0, 0, 1250000))
        self.assertEqual(r["accrual_events"], {"count": 1, "zero": 1})
        self.assertEqual(r["balances"]["rights"], {"open": 1250000, "end": 0})
        self.assertIn("X - выплата после выхода 1,25 USD", render(r))

    def test_missing_required_mark_leaves_nav_known_and_contribution_unknown(self):
        c = purchase()
        c["assets"]["X"]["v"] = None
        r = daily(c)
        self.assertIsNone(r["movement"])
        self.assertIsNone(r["net"])
        self.assertEqual((r["nav_change"], r["gap"], r["status"]), (-2943990, -110250000, "UNKNOWN"))

    def test_double_counted_cash_or_trade_outside_execution_stops(self):
        c = purchase()
        c["cash_change"] += 1
        with self.assertRaisesRegex(ValueError, "STOP движение свободной кассы"):
            daily(c)
        c = purchase()
        c["execution_day"] = False
        with self.assertRaisesRegex(ValueError, "STOP приказ вне сессии исполнения"):
            daily(c)


if __name__ == "__main__":
    unittest.main()
