"""Авторские проверки определения расходов, нулей и строгого порога"""

from fractions import Fraction as Q
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r186 import feed
from r186.results.astra import api


def purchase(v, ma=Q(100)):
    """Вымышленная покупка одной акции, все цены в USD"""
    m0 = Q(100)
    fee = 3 * v / 10000
    return dict(
        case_id="TEST-100", side="BUY", status="FULL", scope="COMPLETE",
        delay_ms=100, signal_ns=0, arrival_ns=100000000,
        shares=1, q_lo=1, q_hi=1, signal_mid_usd=m0, arrival_mid_usd=ma,
        vwap_usd=v, gross_usd=v, movement_usd=ma - m0, spread_usd=v - ma,
        depth_usd=Q(0), fee_usd=fee, pre_fee_usd=v - m0, total_usd=v - m0 + fee,
        slippage_bps_arrival=10000 * (v - ma) / ma,
        total_bps_signal=10000 * (v - m0 + fee) / m0,
    )


class Classification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = feed.cases()

    def test_budget_by_amounts(self):
        # Независимая сверка в долларах без деления на номинал
        with patch.object(feed, "cases", return_value=self.rows) as read:
            result = api.study()
            read.assert_called_once_with()
        matrix = [[0, 0], [0, 0]]
        pre_fee = 0
        for r in self.rows:
            if r["status"] not in ("FULL", "PARTIAL"):
                continue
            sign = 1 if r["side"] == "BUY" else -1
            g = r["gross_usd"]
            signal = r["q_lo"] * r["signal_mid_usd"]
            arrival = r["q_lo"] * r["arrival_mid_usd"]
            a = 10000 * sign * (g - arrival) > 10 * arrival
            cost = 10000 * sign * (g - signal)
            t = cost + 3 * g > 10 * signal
            matrix[int(a)][int(t)] += 1
            pre_fee += not a and cost > 10 * signal
        s = result["all"]
        self.assertEqual(matrix, [[2256, 56], [0, 1]])
        self.assertEqual(matrix, [[s["both_within"], s["missed"]], [s["reverse"], s["both_over"]]])
        self.assertEqual(s["missed_share"], "56/2313")
        self.assertEqual(Q(s["missed_given_a_within"]), Q(56, 2312))
        self.assertEqual((pre_fee, s["missed_pre_fee"], s["missed_due_to_fee"]), (19, 19, 37))
        self.assertEqual((s["opposite_sign"], s["with_zero"], s["base_crossings"]), (32, 0, 0))
        self.assertIsNone(result["by_side"]["BUY"]["reverse_given_a_over"])
        self.assertEqual(result["by_side"]["SELL"]["reverse_given_a_over"], "0")
        for group in ("by_delay_ms", "by_side", "by_status"):
            for field in ("n", "missed", "opposite_sign", "both_over"):
                self.assertEqual(sum(v[field] for v in result[group].values()), s[field])

    def test_boundary_and_reverse(self):
        at_a = api.classification(purchase(Q("100.1")))
        self.assertEqual((at_a["a_bp"], at_a["p_bp"]), ("10", "10"))
        self.assertIs(at_a["missed"], True)
        self.assertIs(at_a["p_over"], False)
        price = Q(100 * 10010, 10003)
        at_t = api.classification(purchase(price))
        above = api.classification(purchase(price + Q(1, 10**28)))
        self.assertEqual((at_t["t_bp"], at_t["missed"]), ("10", False))
        self.assertIs(above["missed"], True)
        self.assertEqual(format(Q(above["t_bp"]), ".6f"), "10.000000")
        back = api.classification(purchase(Q(100), Q(99)))
        self.assertEqual((back["p_bp"], back["t_bp"], back["reverse"]), ("0", "3", True))

    def test_zero_and_unknown(self):
        zero = api.classification(purchase(Q(100)))
        self.assertEqual((zero["a_bp"], zero["t_bp"], zero["missed"]), ("0", "3", False))
        free = api.classification(purchase(Q(1000000, 10003), Q("99.9")))
        self.assertEqual(free["t_bp"], "0")
        rejected = api.classification(next(r for r in self.rows if r["status"] == "REJECT"))
        for k in (*api.RATES, *api.FLAGS):
            self.assertIsNone(rejected[k])
        r = next(r for r in self.rows if r["status"] == "UNKNOWN")
        before = r.copy()
        with patch.object(feed, "cases", side_effect=AssertionError):
            seen = api.classification(r)
        self.assertEqual((seen["scope"], seen["status"]), ("VISIBLE_ONLY", "UNKNOWN"))
        self.assertEqual(seen["t_bp"], str(10000 * r["total_usd"] / (r["q_lo"] * r["signal_mid_usd"])))
        self.assertEqual(r, before)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.classification(dict(r, scope="COMPLETE"))

    def test_bases_and_sign(self):
        for side, expected in (("SELL", "5.319"), ("BUY", "-2.6807")):
            key = f"INTC-36000-{side}-100-" + ("100-1000" if side == "SELL" else "0-1000")
            r = next(r for r in self.rows if r["case_id"] == key)
            c = api.classification(r)
            self.assertGreater(Q(c["a_bp"]), 0)
            self.assertLess(Q(c["base_change_bp"]), 0)
            self.assertEqual(c["missed"], side == "SELL")
            self.assertEqual(Q(c["t_bp"]) * Q("2734.5") / 10000, Q(expected))
            self.assertEqual(Q(c["t_bp"]), sum(Q(c[k + "_bp"]) for k in api.COMPONENTS))
            self.assertEqual(Q(c["p_bp"]), Q(c["a_bp"]) + Q(c["base_change_bp"]) + Q(c["movement_bp"]))
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api.classification(dict(r, movement_usd=-r["movement_usd"]))

    def test_cli_stops_without_paths(self):
        script = Path(__file__).resolve().with_name("run.py")
        with tempfile.TemporaryDirectory() as out:
            run = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(script), str(script.parents[5]), out],
                capture_output=True,
            )
            self.assertEqual((run.returncode, run.stdout, run.stderr.strip()), (1, b"", b"STOP"))
            self.assertFalse(list(Path(out).iterdir()))


if __name__ == "__main__":
    unittest.main()
