from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import accounts


def example(closes, monthly=("0.4", "0.3")):
    opening = (100000, 100000)
    start = "1996-12-31"
    years = []
    for year, close in enumerate(closes, 1997):
        end = f"{year}-12-31"
        years.append({
            "year": year, "start": start, "end": end, "months": 12, "ready": 0,
            **{side: {"open": opening[i], "close": close[i]} for i, side in enumerate(("left", "right"))},
        })
        start, opening = end, close
    return {
        "id": "STRICT/B-H", "period": "STRICT", "pair": "B-H",
        "end": start, "months": 12 * len(closes), "ready": 0, "years": years,
        **{side: {
            "nav_usd": opening[i], "max_drawdown": monthly[i],
            "drawdown_peak": "1997-03-31", "drawdown_trough": "1998-06-30", "substitutions": "0",
        } for i, side in enumerate(("left", "right"))},
    }


class AccountTests(unittest.TestCase):
    def test_intra_year_monthly_drawdown_exceeds_observed_endpoint_drawdown(self):
        r = accounts(example([(100000, 110000), (80000, 105000), (90000, 110000)]))
        dd = r["drawdowns"]["left"]
        self.assertEqual((dd["sampled"], dd["monthly"], dd["gap_pp"]), ("0.200000", "0.400000", "20.000000"))
        self.assertEqual((dd["sampled_peak"], dd["sampled_trough"]), ("1996-12-31", "1998-12-31"))
        self.assertEqual((dd["monthly_peak"], dd["monthly_trough"]), ("1997-03-31", "1998-06-30"))
        self.assertEqual((r["path"][0]["ready"], r["path"][1]["ready"]), (None, 0))

    def test_equal_observations_do_not_create_spurious_reversals(self):
        closes = [(101000, 100000), (100000, 100000), (100000, 100000),
                  (99000, 100000), (100000, 100000), (98000, 100000), (102000, 100000)]
        r = accounts(example(closes))
        self.assertEqual(r["equal_dates"], ["1996-12-31", "1998-12-31", "1999-12-31", "2001-12-31"])
        self.assertEqual(r["intervals"], [
            {"start": "1997-12-31", "end": "2000-12-31", "from_sign": "POS", "to_sign": "NEG",
             "equal_dates": ["1998-12-31", "1999-12-31"]},
            {"start": "2002-12-31", "end": "2003-12-31", "from_sign": "NEG", "to_sign": "POS",
             "equal_dates": []},
        ])

    def test_equal_returns_widen_accumulated_gap_without_rate_effect(self):
        r = accounts(example([(150000, 100000), (450000, 300000)]))
        event = r["largest_widening"]
        self.assertEqual((event["open_gap_usd"], event["close_gap_usd"]), ("50000.000000", "150000.000000"))
        self.assertEqual((event["change_usd"], event["rate_usd"], event["scale_usd"]),
                         ("100000.000000", "0.000000", "100000.000000"))
        unequal = accounts(example([(150000, 100000), (300000, 100000)]))["largest_widening"]
        self.assertEqual((unequal["change_usd"], unequal["rate_usd"], unequal["scale_usd"]),
                         ("150000.000000", "125000.000000", "25000.000000"))

    def test_signed_change_and_widening_differ_when_the_leader_switches(self):
        r = accounts(example([(150000, 100000), (100000, 120000)]))
        self.assertEqual(r["largest_change"]["change_usd"], "-70000.000000")
        self.assertEqual(r["largest_widening"]["end"], "1997-12-31")
        self.assertEqual(r["largest_widening"]["widening_usd"], "50000.000000")

    def test_missing_monthly_observation_or_capital_is_unknown(self):
        missing_month = accounts(example([(90000, 100000)], monthly=(None, "0")))
        self.assertEqual(missing_month["drawdowns"]["left"]["sampled"], "0.100000")
        self.assertIsNone(missing_month["drawdowns"]["left"]["gap_pp"])
        self.assertEqual(missing_month["status"], "UNKNOWN")
        missing_year = accounts(example([(None, 100000), (105000, 103000)]))
        self.assertIsNone(missing_year["drawdowns"]["left"]["sampled"])
        self.assertIsNone(missing_year["path"][-1]["left_dd"])
        self.assertEqual(missing_year["delta_usd"], "2000.000000")
        self.assertIsNone(missing_year["largest_widening"])


if __name__ == "__main__":
    unittest.main()
