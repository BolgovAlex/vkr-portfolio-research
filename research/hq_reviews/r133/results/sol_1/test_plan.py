import json
import sys
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r133.results.sol_1 import api, example, run


def signal(keys, links=None, ready=True):
    return {"keys": keys, "links": links or {}, "ready": ready}


def order(x, nav=100_000.0, **extra):
    return {"x": x, "nav": nav, **extra}


class PlanChecks(unittest.TestCase):
    def test_equal_label_without_link_requires_two_sides(self):
        account = {"TEST": 0.08}
        result = api.plan(signal(("TEST",)), order((0.075,)), account)
        self.assertEqual(result["public"], {"buys": 1, "sells": 1, "exits": 1, "status": "OK"})
        buy = result["private"]["moves"][0]
        sale = result["private"]["exits"][0]
        self.assertEqual((buy["previous"], buy["current"], buy["notional_usd"]), (None, "TEST", 7500))
        self.assertEqual((sale["previous"], sale["current"], sale["notional_usd"]), ("TEST", None, 8000))
        self.assertIsNone(buy["quantity"])
        self.assertAlmostEqual(result["private"]["totals"]["fee_usd"], 4.65)
        self.assertAlmostEqual(result["private"]["cash"]["after_usd"], 92495.35)
        self.assertEqual(account, {"TEST": 0.08})
        self.assertNotIn("TEST", json.dumps(result["public"], allow_nan=False))
        json.dumps(result, allow_nan=False)

    def test_dated_rename_with_unchanged_target_has_no_trade(self):
        result = api.plan(signal(("NEW",), {"NEW": "OLD"}), order((0.08,)), {"OLD": 0.08})
        self.assertEqual(result["public"], {"buys": 0, "sells": 0, "exits": 0, "status": "OK"})
        self.assertEqual(result["private"]["moves"][0]["action"], "HOLD")
        self.assertEqual(result["private"]["totals"]["fee"], 0)

    def test_liquidate_every_positive_holding_when_cash_only(self):
        result = api.plan(signal((), ready=False), order(()), {"A": 0.08, "B": 0.11, "Z": 0.0})
        self.assertEqual(result["public"], {"buys": 0, "sells": 2, "exits": 2, "status": "OK"})
        self.assertAlmostEqual(result["private"]["totals"]["turnover"], 0.19)
        self.assertAlmostEqual(result["private"]["cash"]["after_usd"], 99994.30)

    def test_limits_apply_after_fee_and_small_target_is_retained(self):
        at_cap = 0.1 / (1 + 0.1 * api.FEE)
        result = api.plan(signal(("X",)), order((at_cap,)), {})
        self.assertEqual(result["public"]["status"], "OK")
        self.assertEqual(result["private"]["limits"]["name_at_cap"], 1)
        self.assertEqual(api.plan(signal(("X",)), order((0.1,)), {})["private"]["reason"], "POST_FEE_LIMIT")
        self.assertEqual(api.plan(signal(tuple(str(i) for i in range(10))), order((0.08,) * 10), {})
                         ["private"]["reason"], "POST_FEE_LIMIT")
        tiny = api.plan(signal(("X",)), order((1e-14,)), {})
        self.assertEqual(tiny["public"]["buys"], 1)
        self.assertEqual(tiny["private"]["moves"][0]["target"], 1e-14)

    def test_missing_and_conflict_with_saved_fee(self):
        self.assertEqual(api.plan(signal(("X",)), order((None,)), {})["public"]["status"], "UNKNOWN")
        self.assertEqual(api.plan(signal(("X",)), order((0.08,), fee=0), {})["private"]["reason"], "SAVED_FEE")
        self.assertEqual(api.plan(signal(("X",)), order((-0.01,)), {})["private"]["reason"], "NEGATIVE_TARGET")
        self.assertEqual(api.plan(signal(("X",)), order((0.01,), nav=0), {})["public"]["status"], "STOP")

    def test_nonfinite_amount_still_produces_strict_json(self):
        result = api.plan(signal(tuple(str(i) for i in range(8))), order((0.09,) * 8, nav=1.7e308), {"OLD": 0.9})
        self.assertEqual(result["private"]["reason"], "NONFINITE_NOTIONAL")
        json.dumps(result, allow_nan=False)


class DemoChecks(unittest.TestCase):
    def test_floor_and_exact_spendable_cash_boundary(self):
        prices = {"X": D("65")}
        weights = {"X": D("0.10")}
        self.assertEqual(example.targets(D("649.99"), prices, weights, {})[0]["desired"], 0)
        self.assertEqual(example.targets(D("650"), prices, weights, {})[0]["desired"], 1)
        state = example.State(D("60.0180"), {})
        filled, receipt = example.buy(state, "X", 1, D("60"))
        self.assertEqual(receipt["status"], "OK")
        self.assertEqual(filled.cash, 0)
        insufficient = example.State(D("60.0179"), {})
        unchanged, refusal = example.buy(insufficient, "X", 1, D("60"))
        self.assertIs(unchanged, insufficient)
        self.assertEqual(refusal["status"], "STOP")
        self.assertEqual(D(refusal["shortage_usd"]), D("0.0001"))

    def test_scheduled_right_requires_confirmation_and_is_not_credited_twice(self):
        payment = example.Claim("R", "RIGHT", D("6.00"), "2001-02-05")
        state = example.State(D("10"), {}, (payment,))
        early, events = example.credit(state, "2001-02-04", {"R"})
        self.assertEqual(early, state)
        self.assertFalse(events)
        due, events = example.credit(state, "2001-02-05", set())
        self.assertEqual(due, state)
        self.assertFalse(events)
        posted, events = example.credit(due, "2001-02-05", {"R"})
        self.assertEqual(posted.cash, D("16"))
        self.assertEqual(len(events), 1)
        self.assertEqual(example.credit(posted, "2001-02-05", {"R"}), (posted, []))

    def test_two_demo_closings_reconcile_exactly(self):
        result = api.demo()
        first, second = result["steps"]
        self.assertEqual(result["scope"], "SYNTHETIC_ONLY")
        self.assertEqual(D(first["after"]["nav_usd"]), D("650.8320"))
        self.assertEqual(D(first["after"]["pending_sales_usd"]), D("499.8500"))
        self.assertEqual(D(first["after"]["cash_usd"]), D("24.9820"))
        self.assertEqual(first["rejected_extension"]["status"], "STOP")
        self.assertEqual(D(first["rejected_extension"]["shortage_usd"]), D("30.0345"))
        self.assertEqual(D(second["before"]["nav_usd"]), D(second["after_credit"]["nav_usd"]))
        self.assertEqual(D(second["after"]["rights_usd"]), D("6.0000"))
        self.assertEqual(D(second["after"]["pending_sales_usd"]), 0)
        self.assertEqual(D(second["after"]["nav_usd"]), D("654.3155"))
        self.assertIn("654,3155", run.example_table(result))
        self.assertEqual(result, api.demo())
        json.dumps(result, allow_nan=False)


class Tape:
    BOOKS = ("H", "M")
    DAYS = ("2000-12-29", "2001-01-31")
    CALENDAR = (*DAYS, "2001-02-28")

    def __init__(self, last_answer):
        self.last_answer = last_answer
        self.trace = []

    def records(self, root):
        for index, (day, end) in enumerate(zip(self.DAYS, self.CALENDAR[1:], strict=True)):
            self.trace.append(("signal", day))
            before = 100000 * (1 - 0.08 * api.FEE + 0.08 * 0.1) if index else 100000
            values = order((0.06 if index else 0.08,), before, prior="STRICT")
            yield dict(signal(("X",), {"X": "X"} if index else {}), day=day, end=end), dict.fromkeys(self.BOOKS, values), None

    def outcomes(self, root, *, through):
        self.trace.append(("request", through))
        for index, (day, end) in enumerate(zip(self.DAYS, self.CALENDAR[1:], strict=True)):
            self.trace.append(("outcome", end))
            if index == 0 or self.last_answer:
                yield {"start": day, "day": end}

    def actual(self, job, outcome):
        return (0.1,)


class AdmissionChecks(unittest.TestCase):
    def test_all_current_plans_precede_answer_and_future_removal(self):
        signatures = []
        first, last = Tape.CALENDAR[1:]
        horizons = {first: None, last: None}
        for available in (True, False):
            tape = Tape(available)
            original = api.plan
            snapshots = []

            def trace(job, saved, positions):
                before = original(job, saved, positions)
                tape.trace.append(("plan", job["day"]))
                snapshots.append(before)
                return before

            with patch.object(api, "plan", side_effect=trace):
                signals, ends, events = run.study(Path("."), source=tape, horizons=horizons)
            self.assertEqual(tape.trace, [
                ("signal", Tape.DAYS[0]), ("plan", Tape.DAYS[0]), ("plan", Tape.DAYS[0]), ("request", last), ("outcome", first),
                ("signal", Tape.DAYS[1]), ("plan", Tape.DAYS[1]), ("plan", Tape.DAYS[1]), ("outcome", last),
            ])
            signatures.append((signals, ends[first], snapshots))
            if not available:
                self.assertEqual(ends[last]["H"]["status"], "UNKNOWN")
                self.assertEqual(ends[last]["H"]["months"], 1)
                self.assertEqual(events[0]["reason"], "OUTCOME_UNAVAILABLE")
            else:
                self.assertEqual(ends[last]["H"]["months"], 2)
                self.assertEqual(ends[last]["H"]["sells"], 1)
        self.assertEqual(*signatures)


if __name__ == "__main__":
    unittest.main()
