"""Проверки дневного учета и границы ликвидности R47."""

from fractions import Fraction as F
import unittest
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r47.results.sol_2 import run
from research.hq_reviews.r47.results.sol_2.ledger import Day, Execution, Reserve, Right, Sale, Snapshot, flow


class FlowTests(unittest.TestCase):
    def test_partial_execution_and_two_reservations(self):
        initial = Snapshot(F(100))
        result = flow(initial, [
            Day("2020-01-02", reserves=(Reserve("A", F(60)), Reserve("B", F(25)))),
            Day("2020-01-03", executions=(
                Execution("B", F(10), (Sale("sale", F(30)),)),
                Execution("A", F(20), final=False),
            )),
        ])
        self.assertEqual(result.days[0].closing.free, 15)
        day = result.days[1]
        self.assertEqual((day.closing.settled, day.closing.reserved, day.closing.free, day.closing.sales_due),
                         (70, 40, 30, 30))
        self.assertEqual((day.movement.buy_debit, day.movement.reserve_released), (30, 15))
        self.assertEqual(result.continuation.reserves, (Reserve("A", F(40)),))
        continued = flow(result.continuation, [
            Day("2020-01-06", executions=(Execution("A", F(3)),)),
        ])
        self.assertEqual(continued.days[0].closing.free, 67)
        self.assertEqual(continued.days[0].closing.sales_due, 30)
        self.assertEqual(continued.days[0].movement.reserve_released, 37)
        self.assertEqual(initial, Snapshot(F(100)))

    def test_deficit_saves_last_funded_and_projection_never_recovers_status(self):
        result = flow(Snapshot(F(100)), [
            Day("2020-01-02", reserves=(Reserve("A", F(60)),)),
            Day("2020-01-03", reserves=(Reserve("B", F(40)), Reserve("C", F(30))),
                executions=(Execution("A", F(45), (Sale("unsettled", F(30)),)),),
                accruals=(Right("claim", F(4)),)),
            Day("2020-01-06", executions=(Execution("B", F(5)), Execution("C", F(10))),
                payouts=("claim",)),
        ])
        self.assertEqual([day.status for day in result.days], ["FUNDED", "STOP", "PRO_FORMA"])
        stop = result.first_deficit
        self.assertEqual((stop.date, stop.free_before_request, stop.shortfall), ("2020-01-03", 55, 15))
        self.assertEqual(stop.requested_reserves, (Reserve("B", F(40)), Reserve("C", F(30))))
        self.assertEqual(set(stop.reasons), {
            "RESERVE_EXCEEDS_FREE_CASH", "SALES_DUE_NOT_FREELY_AVAILABLE", "OPEN_RIGHTS_NOT_FREELY_AVAILABLE",
        })
        failed, recovered = result.days[1:]
        self.assertEqual((failed.closing.reserved, failed.closing.free), (70, -15))
        self.assertEqual((recovered.after_execution.free, recovered.closing.free, recovered.closing.sales_due),
                         (40, 44, 30))
        self.assertIsNone(result.continuation)
        self.assertEqual((result.last_funded.date, result.last_funded.settled), ("2020-01-02", 100))
        self.assertEqual(result.last_funded.reserves, (Reserve("A", F(60)),))
        self.assertEqual(result.last_funded.sales_due, ())
        self.assertEqual(result.last_funded.rights, ())

    def test_confirmed_sale_is_available_on_its_opening_only(self):
        result = flow(Snapshot(F(100)), [
            Day("2020-01-06"),
            Day("2020-01-02", reserves=(Reserve("sale-package", F(0)),)),
            Day("2020-01-03", executions=(Execution("sale-package", F(0), (
                Sale("confirmed", F(9), "2020-01-06"), Sale("undated", F(12)),
            )),)),
            Day("2020-01-07"),
        ])
        opened = {day.date: day.opening.free for day in result.days}
        self.assertEqual((opened["2020-01-03"], opened["2020-01-06"], opened["2020-01-07"]), (100, 109, 109))
        self.assertEqual(result.continuation.sales_due, (Sale("undated", F(12)),))
        with self.assertRaisesRegex(ValueError, "current sales are not spendable"):
            flow(Snapshot(F(100)), [
                Day("2020-01-02", reserves=(Reserve("sale-package", F(0)),)),
                Day("2020-01-03", executions=(Execution("sale-package", F(0), (
                    Sale("same-session", F(12), "2020-01-03"),
                )),)),
            ])

    def test_close_payout_is_available_for_next_reserve(self):
        state = Snapshot(F(10), rights=(Right("claim", F(7)),))
        result = flow(state, [
            Day("2020-01-02", reserves=(Reserve("next", F(16)),), payouts=("claim",)),
            Day("2020-01-03", executions=(Execution("next", F(15)),)),
        ])
        self.assertEqual((result.days[0].after_execution.free, result.days[0].payout, result.days[0].closing.free), (10, 7, 1))
        self.assertEqual(result.days[1].closing.free, 2)
        with self.assertRaisesRegex(ValueError, "execution exceeds"):
            flow(state, [Day("2020-01-02", executions=(Execution("unreserved", F(15)),), payouts=("claim",))])

    def test_zero_right_pays_once_and_replayed_days_are_rejected(self):
        state = flow(Snapshot(F(100)), [
            Day("2020-01-02", accruals=(Right("zero", F(0)),), payouts=("zero",)),
        ]).continuation
        self.assertEqual(state.rights, ())
        self.assertEqual(state.right_keys, ("zero",))
        with self.assertRaisesRegex(ValueError, "distinct open right"):
            flow(state, [Day("2020-01-03", payouts=("zero",))])
        with self.assertRaisesRegex(ValueError, "already accrued"):
            flow(state, [Day("2020-01-03", accruals=(Right("zero", F(0)),))])
        with self.assertRaisesRegex(ValueError, "already processed"):
            flow(state, [Day("2020-01-02")])

    def test_first_reservation_can_fail_with_initial_snapshot_preserved(self):
        initial = Snapshot(F(25))
        result = flow(initial, [Day("2020-01-02", reserves=(Reserve("A", F(27)),))])
        self.assertIs(result.last_funded, initial)
        self.assertEqual(result.days[0].closing.free, -2)
        self.assertIsNone(result.continuation)


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = run._load(ROOT)
        cls.sessions = tuple(sorted(row["date"] for row in data[run.FRAMES] if row["scope"] == run.SCOPE))
        cls.packets = run._packets(data[run.ORDERS], data[run.FILLS])
        cls.accruals, cls.payouts = run._rights(data[run.EVENTS], set(cls.sessions))

    def calc(self, model, price, payout):
        return flow(Snapshot(run.START), run._days(
            model, price, payout, self.sessions, self.packets, self.accruals, self.payouts,
        ))

    def test_twelve_paths_at_fixed_capital(self):
        closing_signal_free = {
            "H": ("362.551588", "342.071588", "-3990.443919", "-4010.923919"),
            "B": ("491.840363", "471.360363", "-3777.770136", "-3798.250136"),
            "M": ("449.367625", "428.887625", "-3884.862254", "-3905.342254"),
        }
        scenarios = [("ARCHIVE", "PLAN"), ("ARCHIVE", "DELAY_ALL"), ("LIMIT", "PLAN"), ("LIMIT", "DELAY_ALL")]
        for model in run.MODELS:
            for index, (price, payout) in enumerate(scenarios):
                with self.subTest(model=model, price=price, payout=payout):
                    result = self.calc(model, price, payout)
                    self.assertEqual(len(result.days), 23)
                    self.assertEqual(result.days[0].date, "2019-12-31")
                    second_signal, execution = result.days[-2:]
                    self.assertEqual((second_signal.date, execution.date), ("2020-01-31", "2020-02-03"))
                    self.assertEqual(second_signal.closing.free, F(closing_signal_free[model][index]))
                    if price == "LIMIT":
                        self.assertEqual((second_signal.status, execution.status), ("STOP", "PRO_FORMA"))
                        self.assertEqual(result.last_funded.date, "2020-01-30")
                        self.assertIsNone(result.continuation)
                    else:
                        self.assertTrue(all(day.status == "FUNDED" for day in result.days))
                        self.assertEqual(result.continuation.date, "2020-02-03")

    def test_delayed_dividends_leave_nav_unchanged_and_sales_unavailable(self):
        for model, on_close in (("H", F("78.72")), ("B", F(0)), ("M", F("79.95"))):
            for price in ("ARCHIVE", "LIMIT"):
                plan, stress = (self.calc(model, price, payout) for payout in ("PLAN", "DELAY_ALL"))
                for a, b in zip(plan.days, stress.days):
                    self.assertEqual(a.closing.settled + a.closing.rights, b.closing.settled + b.closing.rights)
                self.assertEqual(plan.days[-2].closing.free - stress.days[-2].closing.free, F("20.48"))
                end = plan.days[-1]
                self.assertGreater(end.after_execution.sales_due, 0)
                self.assertEqual(end.after_execution.settled, end.opening.settled - end.movement.buy_debit)
                self.assertEqual(end.closing.free - end.after_execution.free, on_close)
                self.assertEqual(end.closing.sales_due, end.movement.sale_added)


if __name__ == "__main__":
    unittest.main()
