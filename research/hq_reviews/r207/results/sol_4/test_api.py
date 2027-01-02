from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r207 import feed
from r207.results.sol_4 import api


def _case():
    signal = dict(
        signal_id="TEST-SIGNAL", symbol="AMZN", side="BUY", d=1, signal_ns=0,
        mid2=20_000, p0=10_000, safe=10_006,
    )
    snapshots = (
        (0, 25, 30, 55, 100),
        (100, 20, 40, 40, 80),
        (1000, 0, 10, 15, 20),
    )
    return signal | {
        "shares": 50, "nominal2": 1_000_000,
        "arrivals": [
            dict(signal, shares=10_000, delay_ms=delay, arrival_ns=delay * 1_000_000,
                 q0=q0, lo=lo, visible_hi=visible, hi=hi)
            for delay, q0, lo, visible, hi in snapshots
        ],
    }


class DepthTest(unittest.TestCase):
    def test_prefix_and_nonmonotone_delay(self):
        c = _case()
        r = api.depth(c)
        self.assertEqual((r["lo"], r["hi"], r["base"], r["visible_hi"]), (10, 20, 0, 15))
        self.assertEqual((r["short_lo2"], r["short_hi2"]), (600_000, 800_000))
        self.assertEqual(r["tail_gain2"], 100_000)
        self.assertEqual(r["delays"]["0"]["tail_gain2"], 0)
        self.assertGreater(r["delays"]["100"]["lo"], r["delays"]["0"]["lo"])
        self.assertEqual((r["delay_effect"]["extra_lo2"], r["delay_effect"]["extra_hi2"]), (200_000, 800_000))
        self.assertEqual([x["shares"] for x in c["arrivals"]], [10_000, 10_000, 10_000])

    def test_bad_snapshot_and_strict_leadership_edge(self):
        case = _case()
        case["arrivals"][1]["arrival_ns"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.depth(case)
        c = _case()
        c["safe"] = 10_007
        for row in c["arrivals"]:
            row["safe"] = 10_007
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.depth(c)

        bounds = {
            "AMZN": (Fraction(1, 5), Fraction(3, 10)),
            "INTC": (Fraction(3, 10), Fraction(2, 5)),
            "MSFT": (Fraction(1, 10), Fraction(1, 10)),
        }
        self.assertEqual(api._leader(bounds)["status"], "FAIL")
        self.assertEqual(api._leader(bounds | {"AMZN": (Fraction(3, 10), Fraction(1, 2))})["status"], "UNKNOWN")
        self.assertEqual(api._leader(bounds | {"AMZN": (Fraction(1, 2), Fraction(1, 2))})["status"], "PASS")
        self.assertEqual(api._leader(bounds | {"AMZN": None})["status"], "UNKNOWN")

    def test_published_results_without_opening_later_marks(self):
        with patch.object(feed, "marks", side_effect=AssertionError("Открыта будущая отметка")):
            result = api.study()
        self.assertEqual(len(result["cases"]), 360)
        summary = result["summary"]
        self.assertEqual(summary["hypothesis"], {"status": "PASS", "modes": {"Q2000": "PASS", "USD100000": "PASS"}})
        modes = summary["by_mode"]
        self.assertEqual(modes["USD10000"]["worst"]["safe_leader"]["status"], "UNKNOWN")
        a = modes["USD100000"]["worst"]["symbols"]["AMZN"]
        self.assertEqual((a["count"], a["nominal2"], a["short_lo2"], a["short_hi2"]), (24, 479_443_276, 51_919_127, 177_066_118))
        self.assertEqual(a["status_counts"], {"PASS": 8, "FAIL": 6, "UNKNOWN": 10})
        self.assertGreater(Fraction(a["short_share_lo"]), Fraction("0.108"))
        self.assertEqual(a["delay_effect"]["extra_lo2"], 22_044_388)

        slice_ = result["cases"]["AMZN-52200-BUY/USD100000"]["delays"]["100"]
        self.assertEqual((slice_["visible_hi"], slice_["hi"], slice_["tail_gain2"]), (348, 451, 4_560_119))
        self.assertEqual((slice_["visible_status"], slice_["status"]), ("FAIL", "UNKNOWN"))
        influential = modes["USD100000"]["most_influential_snapshot"]["margin_lo"]
        self.assertEqual((influential["id"], influential["delay_ms"], influential["status_after"]),
                         ("AMZN-36000-SELL/USD100000", 1000, "PASS"))
