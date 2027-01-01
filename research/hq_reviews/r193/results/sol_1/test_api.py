import sys
import unittest
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r193 import feed
from r193.results.sol_1.api import allocation


def book(target, weights, status="apply", alpha="1"):
    return {"signals": [{
        "signal": "2021-01-04", "execution": "2021-01-05",
        "status": status, "alpha": D(alpha),
        "target": target, "weights": weights,
    }]}


class AllocationTest(unittest.TestCase):
    def test_overlap_with_remaining_weight_and_scale_composition(self):
        h = book({"A": D(".4"), "B": D(".4")}, {"A": D(".3")})
        m = book({"A": D(".2"), "C": D(".3")}, {"A": D(".3")}, status="another_gate")
        result = allocation(h, m)
        row = result["rows"][0]
        self.assertEqual(row["group"], "both_positive")
        self.assertEqual((D(row["target_tv"]), D(row["target_scale"]), D(row["target_composition"])),
                         (D(".6"), D(".3"), D(".3")))
        self.assertEqual(D(row["weight_tv"]), 0)
        self.assertEqual(result["comparison_after_execution"]["closer"], 1)
        self.assertEqual((result["same_status"], result["same_alpha"], result["same_gate"]), (0, 1, 0))

    def test_zero_targets_and_tiny_positive_weight(self):
        h = book({}, {"A": D(".1")}, alpha="0")
        m = book({}, {"B": D(".2")}, alpha="0")
        result = allocation(h, m)
        row = result["rows"][0]
        self.assertEqual((result["both_zero"], result["both_positive"]), (1, 0))
        self.assertEqual((D(row["target_tv"]), D(row["weight_tv"])), (0, D(".2")))
        h["signals"][0]["target"] = {"A": D("1e-32")}
        row = allocation(h, m)["rows"][0]
        self.assertEqual(row["group"], "right_zero")
        self.assertEqual(D(row["target_tv"]), D("1e-32"))
        self.assertEqual(D(row["target_composition"]), 0)

    def test_missing_target_does_not_zero_known_holdings(self):
        result = allocation(book(None, {"A": D(".1")}), book({}, {"B": D(".2")}))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["both_zero"])
        self.assertIsNone(result["equal_positive_targets"])
        self.assertIsNone(result["mean_target_tv"])
        self.assertEqual(D(result["mean_weight_tv"]), D(".2"))
        self.assertEqual(result["same_gate"], 1)

    def test_conflicting_calendar_stops(self):
        h, m = book({}, {}), book({}, {})
        m["signals"][0]["execution"] = "2021-01-06"
        with self.assertRaisesRegex(ValueError, "^STOP calendar$"):
            allocation(h, m)

    def test_archived_h_m1_positive_targets(self):
        data = feed.books()
        result = allocation(data["H"], data["M1"])
        self.assertEqual((result["same_gate"], result["both_zero"], result["both_positive"]), (25, 7, 18))
        self.assertEqual(result["equal_positive_targets"], 0)
        group = result["groups"]["both_positive"]
        self.assertEqual(round(D(group["mean_target_tv"]), 9), D(".001651663"))
        self.assertEqual(round(D(group["mean_weight_tv"]), 9), D(".002856453"))
        self.assertEqual(result["comparison_after_execution"]["largest_increase"]["signal"], "2018-10-31")


if __name__ == "__main__":
    unittest.main()
