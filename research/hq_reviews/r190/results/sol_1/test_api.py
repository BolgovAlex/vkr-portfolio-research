import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r190 import feed
from r190.results.sol_1.api import limits


def book(name, turnover, drawdown):
    return {
        scope: {
            "book": name, "scope": scope, "months": months, "end": end,
            "turnover": D(turnover[i]), "max_drawdown": D(drawdown[i]),
        }
        for i, (scope, months, end) in enumerate((
            ("STRICT", 270, "2019-06-28"), ("FLAT", 300, "2021-12-31"),
        ))
    }


class LimitsTest(unittest.TestCase):
    def test_exact_limit_and_values_that_round_to_it(self):
        m = book("M", ("10", "14"), (".20", ".23"))
        h = book("H", ("15.625", "20.25"), (".25", ".28"))
        result = limits(h, m)
        for row in result["rows"]:
            self.assertEqual((row["turnover_pass"], row["drawdown_pass"]), (True, True))
            self.assertEqual((D(row["turnover_buffer_pp"]), D(row["drawdown_buffer_pp"])), (0, 0))
        self.assertEqual(D(result["remaining_turnover_gap"]), D(".625"))
        self.assertEqual(D(result["actual_turnover_gap"]), D(".625"))
        self.assertEqual(D(result["minimum_m_drawdown_pct"]), 20)

        h["FLAT"].update(turnover=D("20.250000000000001"), max_drawdown=D(".28000000000000001"))
        row = limits(h, m)["rows"][1]
        self.assertEqual((D(row["turnover_gap_pp"]), D(row["drawdown_gap_pp"])), (25, 5))
        self.assertEqual((row["turnover_pass"], row["drawdown_pass"]), (False, False))

    def test_gap_can_fall_while_both_maxima_rise(self):
        m = book("M", ("10", "16"), (".20", ".27"))
        b = book("B", ("17", "22"), (".30", ".32"))
        result = limits(b, m)
        strict, flat = result["rows"]
        self.assertEqual((strict["turnover_pass"], strict["drawdown_pass"]), (False, False))
        self.assertEqual((flat["turnover_pass"], flat["drawdown_pass"]), (True, True))
        self.assertEqual(D(result["remaining_turnover_gap"]), D("-.75"))
        self.assertEqual(D(result["actual_turnover_gap"]), -1)
        self.assertEqual(D(result["minimum_m_drawdown_pct"]), 25)
        self.assertEqual(D(result["minimum_m_drawdown_increase_pp"]), 5)

    def test_nonmonotone_prefix_and_incompatible_dates_stop(self):
        m = book("M", ("10", "16"), (".20", ".27"))
        h = book("H", ("9", "8"), (".20", ".30"))
        with self.assertRaisesRegex(ValueError, "^STOP turnover$"):
            limits(h, m)
        h["FLAT"].update(turnover=D(12), end="2021-12-30")
        with self.assertRaisesRegex(ValueError, "^STOP calendar$"):
            limits(h, m)

    def test_archived_b_turnover_shortfall_and_drawdown_threshold(self):
        accounts = feed.accounts()
        result = limits(accounts["B"], accounts["M"])
        self.assertEqual(round(D(result["remaining_turnover_gap"]), 8), D("-3.40567462"))
        self.assertEqual(round(D(result["actual_turnover_gap"]), 8), D("-0.12551567"))
        self.assertEqual(round(D(result["minimum_m_drawdown_pct"]), 8), D("35.12273050"))
        self.assertEqual(round(D(result["rows"][1]["turnover_buffer_pp"]), 8), D("-13.12063582"))


if __name__ == "__main__":
    unittest.main()
