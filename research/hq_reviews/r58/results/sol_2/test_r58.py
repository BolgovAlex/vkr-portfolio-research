from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from adapter import Blocked, join_states, process
from controls import example_request
from run import prepare, read_json, run


class AdvanceTests(unittest.TestCase):
    def setUp(self):
        self.request = example_request()

    def assert_blocked(self, key, status="STOP"):
        response = process(self.request)
        self.assertEqual(response["status"], status, response)
        self.assertEqual(response["issues"][0]["key"], key, response)
        self.assertNotIn("account", response)

    def next_session(self, account):
        return {
            "op": "advance", "model": account["model"], "date": "2020-02-07",
            "days": self.request["days"], "signal": self.request["signal"], "account": account,
            "orders": [],
            "market": {"status": "OK", "prices_cents": account["marks_cents"].copy(), "fills": []},
            "income": {"status": "OK", "rights": deepcopy(account["rights"]),
                       "earned": [], "paid": [], "earned_micro": 0, "paid_micro": 0},
        }

    def test_components_and_refused_exit(self):
        before = deepcopy(self.request)
        result = process(self.request)
        self.assertEqual(self.request, before)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["unfilled_exits"], ["SYN.EXIT"])
        self.assertEqual(result["continuation"]["status"], "STOP")
        self.assertEqual(result["continuation"]["issues"][0]["key"], "2020-02-06/SYN.EXIT")
        self.assertEqual(result["issues_over_10"], ["SYN.SELL"])
        self.assertFalse(result["stock_over_80"])
        for field, expected in {
            "price_micro": 2_000_000, "earned_micro": 1_600_000, "paid_micro": 2_500_000,
            "cost_micro": 108_000, "turnover_micro": 360_000_000,
        }.items():
            self.assertEqual(result[field], expected, field)
        state = result["account"]
        self.assertEqual(state["stock"], {"SYN.BUY": 3, "SYN.EXIT": 2, "SYN.SELL": 2})
        self.assertEqual(state["cash_micro"], 946_423_200)
        self.assertEqual(state["unsettled"], [
            {"security_id": "SYN.SELL", "origin": "2020-02-06", "release": "2020-02-11",
             "amount_micro": 203_938_800},
        ])
        self.assertEqual(state["rights"], [self.request["income"]["earned"][0]])
        self.assertEqual(state["nav_micro"], 946_423_200 + 203_938_800 + 1_600_000 + 454_000_000)

    def test_missing_refused_order_in_log(self):
        del self.request["market"]["fills"][1]
        self.assert_blocked("market.fills/SYN.EXIT")

    def test_missing_price_and_unknown_source(self):
        del self.request["market"]["prices_cents"]["SYN.EXIT"]
        self.assert_blocked("market.prices_cents/SYN.EXIT", "UNKNOWN")
        self.request["market"] = {"status": "UNKNOWN", "issues": [
            {"key": "coverage/SYN.EXIT", "reason": "Нет строки источника"},
        ]}
        self.assert_blocked("coverage/SYN.EXIT", "UNKNOWN")

    def test_wrong_fill_or_fee(self):
        fill = self.request["market"]["fills"][0]
        for field, value in (("filled", 2), ("fee_micro", fill["fee_micro"] + 1)):
            with self.subTest(field=field):
                old = fill[field]
                fill[field] = value
                self.assert_blocked("market.fills/SYN.BUY")
                fill[field] = old

    def test_signal_and_session_order(self):
        self.request["date"] = "2020-02-07"
        self.assert_blocked("date")
        self.request["date"] = "2020-02-06"
        self.request["signal"] = "2020-02-04"
        self.assert_blocked("signal")

    def test_signal_cash_exact_reserve_and_inclusive_limit(self):
        state = self.request["account"]
        exact = 3 * 5250 * 10003
        state["nav_micro"] += exact - state["cash_micro"]
        state["cash_micro"] = exact
        fill = self.request["market"]["fills"][0]
        self.request["market"]["prices_cents"]["SYN.BUY"] = 5250
        fill["price_cents"], fill["fee_micro"] = 5250, 3 * 5250 * 3
        ok = process(self.request)
        self.assertEqual(ok["status"], "OK")
        self.assertEqual(ok["account"]["cash_micro"], 99_970_000 + 2_500_000)
        state["cash_micro"] -= 1
        state["nav_micro"] -= 1
        self.assert_blocked("orders/reserve_micro")

    def test_due_right_can_be_earned_and_paid_in_one_close(self):
        income = self.request["income"]
        earned = income["earned"][0]
        earned["planned"] = self.request["date"]
        income["paid"].append(earned)
        income["paid_micro"] += earned["amount_micro"]
        income["rights"].clear()
        result = process(self.request)
        self.assertEqual(result["account"]["cash_micro"], 946_423_200 + 1_600_000)
        self.assertEqual(result["account"]["nav_micro"], 1_605_962_000)
        self.assertEqual(result["account"]["rights"], [])

    def test_zero_right_without_position_and_positive_right_on_same_purchase(self):
        income = self.request["income"]
        granted = {"security_id": "SYN.BUY", "origin": self.request["date"],
                   "planned": "2021-01-03", "amount_micro": 0}
        income["earned"].append(granted)
        income["rights"].append(granted)
        result = process(self.request)
        self.assertEqual(result["account"]["rights"][0], granted)
        self.assertEqual(result["account"]["nav_micro"], 1_605_962_000)
        granted["amount_micro"] = 1
        income["earned_micro"] += 1
        self.assert_blocked("income.earned/SYN.BUY/2020-02-06")

    def test_duplicate_payment_and_repeated_payment_on_following_close(self):
        income = self.request["income"]
        paid = income["paid"][0]
        income["paid"].append(paid)
        self.assert_blocked("income.paid/SYN.EXIT/2020-02-03")
        income["paid"].pop()
        state = process(self.request)["account"]
        next_request = self.next_session(state)
        self.assertEqual(process(next_request)["status"], "OK")
        next_request["income"]["paid"] = [paid]
        next_request["income"]["paid_micro"] = paid["amount_micro"]
        self.request = next_request
        self.assert_blocked("income.paid/SYN.EXIT/2020-02-03")

    def test_unknown_release_stays_pending(self):
        self.request["account"]["unsettled"][0]["release"] = None
        result = process(self.request)
        self.assertEqual(result["status"], "OK")
        state = result["account"]
        self.assertEqual(state["cash_micro"], 946_423_200 - 99_970_000)
        self.assertEqual(state["unsettled"][0]["amount_micro"], 99_970_000)
        self.assertIsNone(state["unsettled"][0]["release"])
        self.assertEqual(state["nav_micro"], 1_605_962_000)
        self.assertEqual(result["diagnostics"][0]["key"], "unsettled/SYN.OLD/2020-02-03")

    def test_exact_concentration_boundary(self):
        stock = {f"SYN.{i}": 1 for i in range(8)}
        marks = dict.fromkeys(stock, 10_000)
        account = {"model": "H", "date": "2020-02-06", "cash_micro": 200_000_000,
                   "unsettled": [], "rights": [], "stock": stock,
                   "marks_cents": marks, "nav_micro": 1_000_000_000}
        request = self.next_session(account)
        result = process(request)
        self.assertFalse(result["stock_over_80"])
        self.assertEqual(result["issues_over_10"], [])
        request["market"]["prices_cents"]["SYN.0"] += 1
        over = process(request)
        self.assertTrue(over["stock_over_80"])
        self.assertEqual(over["issues_over_10"], ["SYN.0"])

    def test_invalid_prior_nav(self):
        self.request["account"]["nav_micro"] += 1
        self.assert_blocked("account.nav_micro")

    def test_join_only_contiguous_states_of_same_book_and_pass(self):
        start = self.request["account"]
        middle = process(self.request)["account"]
        last = process(self.next_session(middle))["account"]
        left = {"pass": "nominal", "model": "H", "accounts": [start, middle]}
        right = {"pass": "nominal", "model": "H", "accounts": [middle, last]}
        result = join_states(self.request["days"], left, right)
        self.assertEqual(result["accounts"], [start, middle, last])
        self.assertIsNot(result["accounts"][1], middle)
        for invalid, key in (
            ({**right, "pass": "zero"}, "pass"),
            ({**right, "model": "B"}, "model"),
            ({**right, "accounts": [start, last]}, "accounts"),
            ({**right, "accounts": [last]}, "accounts/boundary"),
        ):
            with self.subTest(key=key):
                with self.assertRaises(Blocked) as error:
                    join_states(self.request["days"], left, invalid)
                self.assertEqual(error.exception.issue["key"], key)


class PlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.documents, cls.first = prepare(ROOT)

    def test_isolated_archive_controls(self):
        rows = self.tables["short_controls.csv"]
        self.assertEqual(Counter(row["model"] for row in rows), {"H": 2, "B": 2, "M": 2})
        self.assertEqual(sum(row["archived_fills"] for row in rows), 64)
        self.assertTrue(all(row["status"] == "PASS" for row in rows))
        self.assertEqual(len(self.tables["march_snapshots.csv"]), 3)

    def test_calendar_keeps_two_independent_passes(self):
        rows = self.tables["calendar.csv"]
        self.assertEqual(len(rows), 1512)
        self.assertEqual(Counter((r["pass"], r["model"]) for r in rows),
                         {(p, b): 252 for p in ("nominal", "zero") for b in "HBM"})
        for p in ("nominal", "zero"):
            for b in "HBM":
                line = [r for r in rows if (r["pass"], r["model"]) == (p, b)]
                self.assertEqual(line[0]["previous_close"], "2019-12-31")
                self.assertEqual(len({r["out_account_key"] for r in line}), 252)
                self.assertEqual(len({r["slot"] for r in line}), 12)
                self.assertTrue(all(r["slot_authorization"] == "NOT_GRANTED" for r in line))
                self.assertEqual([r["valuation_close"] for r in line[:-1]],
                                 [r["previous_close"] for r in line[1:]])
                self.assertEqual([r["out_account_key"] for r in line[:-1]],
                                 [r["in_account_key"] for r in line[1:]])
        self.assertEqual({r["key"] for r in self.first},
                         {f"{p}/{b}/2019-12-31/decision" for p in ("nominal", "zero") for b in "HBM"})

    def test_liquidity_and_boundary_before_next_signal(self):
        summary = self.documents["liquidity_summary.json"]
        for key, expected in {
            "potential_sales": 12, "settlement_matches_trade_t2": 12,
            "dollar_calendar_days_strict": 47, "dollar_calendar_days_on_or_after": 33,
            "calendar_days_extra_strict": 14, "dollar_sessions_after_sale": 24,
            "dollar_sessions_including_sale_day": 36, "next_signals_in_scope": 11,
            "release_before_or_at_next_signal": 11, "least_sessions_from_release_to_next_signal": 15,
        }.items():
            self.assertEqual(summary[key], expected, key)
        rows = {r["signal"]: r for r in self.tables["liquidity.csv"]}
        self.assertEqual(rows["2020-06-30"]["dollar_calendar_days_strict"], 6)
        self.assertEqual(rows["2020-01-31"]["latest_sale_released_by_cutoff"], "2020-02-25")
        self.assertEqual(rows["2020-01-31"]["first_later_sale_released_after_cutoff"], "2020-02-26")
        self.assertTrue(all(r["actual_cash_available"] == "UNKNOWN" for r in rows.values()))

    def test_missing_pin_publishes_only_blocker(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(run(path, path / "out"), 2)
            self.assertEqual({p.name for p in (path / "out").iterdir()}, {"status.json", "output.sha256"})
            status = read_json(path / "out" / "status.json")
            self.assertEqual(status["calculation"], "UNKNOWN")
            self.assertEqual(status["dependent"], "STOP")
            self.assertEqual(status["annual_slots"]["used"], 0)

    def test_replay_is_byte_identical(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            self.assertEqual(run(ROOT, out), 0)
            self.assertEqual({p.name: p.read_bytes() for p in out.iterdir()},
                             {p.name: p.read_bytes() for p in (HERE / "output").iterdir()})
            saved = read_json(out / "example.json")
            self.assertEqual(process(saved["request"]), saved["response"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
