from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r165 import feed
from r165.results.sol_4.api import _bounds, _second_order, execution
from r165.results.sol_4.run import _toy_step


class ExecutionTests(unittest.TestCase):
    def test_exact_direction_boundary_with_cash_and_issue_headroom(self):
        _, r, p = _toy_step(feed)
        bounds = _bounds(r, p)
        self.assertEqual(p["q"], (3, 0))
        self.assertEqual(min(bounds.values()), 10)
        self.assertGreater(bounds["cash"], 25)
        self.assertGreater(bounds["issue"], 11)
        self.assertLess(bounds["issue"], 25)
        self.assertGreater(bounds["stocks"], 25)
        for quote in (feed.Q(10), feed.Q(10) + feed.Q(1, 10**12)):
            penalty = (quote - 10) * (1 + feed.F) * p["P2"] / 10_000
            value = p["q"][0] * r["z"][0]
            self.assertEqual(value > (p["B"] - penalty) * r["w"][0], quote > 10)

    def test_scope_and_counts_for_pending_packets(self):
        _, tight, p_tight = _toy_step(feed)
        wide = feed.account(tight["m"], tight["z"], (feed.ISSUE, feed.ZERO))
        cash = feed.account((0,), (feed.Q(1, 30),), (feed.ISSUE,))
        slack_marks = (feed.Q("332.90") / 10_000, tight["z"][1])
        slack = feed.account(tight["m"], slack_marks, (feed.ISSUE, feed.ZERO))
        pairs = (
            ("FULL", tight, p_tight),
            ("FULL", cash, feed.descend(cash)),
            ("PARTIAL", wide, feed.descend(wide)),
            ("PARTIAL", slack, feed.descend(slack)),
        )
        rows = [
            dict(book="H", status=status, variants={
                size: {**r, "plans": {"STEP": p}} for size in feed.SIZES
            })
            for status, r, p in pairs
        ]
        rows.append(dict(book="H", status="STOP"))
        result = execution(rows)
        self.assertEqual(result["H"]["FULL"]["V"], dict(
            n=2, pending=1, cash=0, direction=1, issue=0, stocks=0, within25=0,
        ))
        self.assertEqual(result["H"]["PARTIAL"]["V"], dict(
            n=2, pending=2, cash=0, direction=0, issue=0, stocks=0, within25=1,
        ))
        self.assertTrue(all(v == 0 for v in result["M"]["FULL"]["V"].values()))
        self.assertIsNone(_bounds(cash, feed.descend(cash)))

    def test_declines_before_debit_even_when_financial_ceiling_is_higher(self):
        _, tight, p = _toy_step(feed)
        wide = feed.account(tight["m"], tight["z"], (feed.ISSUE, feed.ZERO))
        p_wide = feed.descend(wide)
        self.assertGreater(min(_bounds(wide, p_wide).values()), 11)

        credit = (1 - feed.F) * p["sold"]
        accepted = _second_order(tight, p, sales_complete=True, credit_received=credit, quote_bp=10)
        self.assertEqual(accepted["status"], "RELEASE")
        self.assertEqual(accepted["quantity"], p["second"])
        self.assertEqual(p["before"] + credit - accepted["debit"], p["after"])
        for account, order, complete, received, quote, status in (
            (wide, p_wide, True, credit, 11, "STOP"),
            (tight, p, True, credit, None, "UNKNOWN"),
            (tight, p, False, feed.ZERO, 10, "STOP"),
            (tight, p, True, credit / 2, 10, "WAIT"),
        ):
            with self.subTest(status=status, quote=quote):
                state = _second_order(
                    account, order, sales_complete=complete, credit_received=received, quote_bp=quote,
                )
                self.assertEqual(state["status"], status)
                self.assertEqual(state["debit"], 0)
                self.assertEqual(sum(state["quantity"]), 0)


if __name__ == "__main__":
    unittest.main()
