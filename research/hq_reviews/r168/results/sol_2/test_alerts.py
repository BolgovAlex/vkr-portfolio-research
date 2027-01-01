from fractions import Fraction as Q
import math
import unittest
from unittest.mock import patch

from api import ALERT_LEVEL, MISS_COST, alerts, loss_event, tail, warns
from app import EXAMPLE, forecast
from run import calculate


def signal(i, h, b, y):
    return {
        "day": f"TEST_{i}", "end": f"TEST_{i+1}", "ready": True,
        "books": {"M": {"samples": {"H": h, "B": b, "MIX": h + b}, "y": y}},
    }


class TestAlerts(unittest.TestCase):
    def test_calendar_keeps_cash_without_counting_a_cash_loss(self):
        risk = [-0.05] * 2 + [0.02] * 8
        calm = [0.01] * 10
        just_warn = [-0.06] + [0.02] * 9
        cash = signal(1, [], [], -0.9)
        cash["ready"] = False
        out = alerts([
            signal(0, risk, calm, -0.05), cash,
            signal(2, calm, just_warn, 0.02), signal(3, calm, calm, -0.06),
        ])
        self.assertEqual((out["calendar"], out["active"], out["events"]), (4, 3, 2))
        self.assertEqual(out["alerts"]["H"], dict(hit=1, miss=1, false_alarm=0, quiet=1, loss=9))
        self.assertEqual(out["alerts"]["B"], dict(hit=0, miss=2, false_alarm=1, quiet=0, loss=19))
        self.assertEqual(out["alerts"]["MIX"], out["alerts"]["H"])
        self.assertEqual((out["never"], out["always"]), (18, 1))

    def test_exact_warning_and_loss_boundaries(self):
        self.assertTrue(loss_event(-0.05))
        self.assertTrue(loss_event(Q(-1, 20)))
        self.assertFalse(loss_event(math.nextafter(-0.05, math.inf)))
        self.assertTrue(warns(ALERT_LEVEL))
        self.assertFalse(warns(ALERT_LEVEL - Q(1, 10**18)))
        self.assertEqual(1 - ALERT_LEVEL, MISS_COST * ALERT_LEVEL)
        self.assertEqual(tail([Q(-1, 20)] * 2 + [0] * 8).count, 2)
        mix = forecast(EXAMPLE)["forecasts"]["MIX"]
        self.assertEqual(mix["decision"], "ALERT")
        self.assertEqual(mix["risk_percent"], "10")
        self.assertEqual(mix["scenarios"], {"loss": 2, "total": 20})

    def test_ready_missing_forecast_stops_before_reading_fact(self):
        class Locked(dict):
            def __getitem__(self, k):
                if k == "y":
                    raise AssertionError("Исход открыт раньше определения предупреждения")
                return super().__getitem__(k)

        row = signal(0, [], [0], 0)
        row["books"]["M"] = Locked(row["books"]["M"])
        with self.assertRaises(ValueError):
            alerts([row])

    def test_unknown_app_and_weighted_mixture(self):
        unknown = forecast({"H": [None, "-0.05"], "B": ["0.01"]})
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["forecasts"]["H"]["decision"], "UNKNOWN")
        self.assertEqual(unknown["forecasts"]["MIX"]["decision"], "UNKNOWN")
        self.assertEqual(unknown["forecasts"]["B"]["decision"], "QUIET")
        weighted = forecast({"H": ["-0.05"], "B": ["0"] * 9})["forecasts"]["MIX"]
        self.assertEqual(weighted["risk_percent"], "50")
        self.assertIsNone(weighted["scenarios"])
        with self.assertRaises(ValueError):
            forecast(dict(EXAMPLE, y="-0.20"))

    def test_invalid_calendar_and_public_stop(self):
        good = signal(0, [0], [0], 0)
        later = signal(2, [0], [0], 0)
        with self.assertRaises(ValueError):
            alerts([good, later])
        with patch("run._panel", return_value=[good]):
            report = calculate("TEST")
        self.assertIsNone(report["result"])
        self.assertEqual(report["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
