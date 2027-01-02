import json
from decimal import Decimal as D
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from api import _confirmed_prefix, _growth, _relative_growth, _stress_state, execution, feed, study


class ExecutionTests(TestCase):
    def test_return_normalizes_each_start(self):
        left = (D(200), D(220))
        right = (D(100), D(120))
        true_rate, true_sign = _relative_growth(left, right)
        close_only, close_sign = _growth(left[1], right[1])
        self.assertEqual((true_sign, close_sign, left[1] - right[1]), (-1, 1, 100))
        self.assertAlmostEqual(true_rate, -D(25) / 3, places=12)
        self.assertAlmostEqual(close_only, D(250) / 3, places=12)

    def test_prefix_stops_at_first_failure(self):
        self.assertEqual(
            _confirmed_prefix([(0, True), (1, True), (5, False), (10, True)]),
            {"status": "OK", "max_bp": 1},
        )
        self.assertEqual(
            _confirmed_prefix([(0, False), (1, True)]),
            {"status": "NONE", "max_bp": None},
        )

    def test_integer_microdollar_cash_boundary_and_zero_price_bound(self):
        row = dict(delta="10000000", low="1", high="11000000", required="500000000",
                   sign="True", funded="True", both="True")
        self.assertTrue(_stress_state(row, D(10), 50)["both"])
        row.update(required="500000001", funded="False", both="False")
        state = _stress_state(row, D(10), 50)
        self.assertTrue(state["sign"])
        self.assertFalse(state["funded"])
        row.update(low="0", sign="False")
        self.assertFalse(_stress_state(row, D(10), 50)["sign"])

    def test_witness_tie_and_missing_path(self):
        pair = {
            "delta_usd": "1.25",
            "slip": {
                "common": {"status": "NONE"},
                "independent": {
                    "status": "OK",
                    "witness": {"left_slip_bp": 5, "right_slip_bp": 1},
                    "difference_usd": "0",
                },
            },
        }
        path = {"id": "STRICT", "months": 270, "fee_bp": 3,
                "pairs": {name: pair for name in feed.PAIRS}}
        row = execution(path)["pairs"]["H-M"]
        self.assertEqual(row["base_sign"], 1)
        self.assertEqual(row["common"]["status"], "NONE")
        self.assertEqual(row["independent"]["sign"], 0)
        self.assertEqual(execution(None)["status"], "UNKNOWN")
        self.assertEqual(execution(dict(path, months=300))["status"], "STOP")

    def test_published_main_result(self):
        path = Path(__file__).parent / "output" / "summary.json"
        report = json.loads(path.read_text(encoding="utf-8"))["result"]
        bridge = report["bridge"]
        row = bridge["pairs"]["B-M"]
        self.assertEqual(round(D(row["fraction_2020_pct"]), 4), D("2.6177"))
        self.assertEqual(round(D(row["whole_2020_pct"]), 4), D("3.5635"))
        self.assertEqual((row["fraction_sign"], row["fraction_close_only_sign"]), (1, -1))
        self.assertEqual(D(row["stress_10"]["required_per_book_usd"]), D("424.978762"))
        self.assertEqual(row["stress_prefix"], {
            "0": {"status": "OK", "max_bp": 1}, "50": {"status": "OK", "max_bp": 10},
        })
        self.assertTrue(row["stress_10"]["sign_preserved"])
        self.assertFalse(row["stress_10"]["funded_without_buffer"])
        self.assertTrue(row["stress_10"]["funded_with_50_bp"])
        self.assertEqual(bridge["books"]["B"]["budget_10"]["short_signals"], 4)

    def test_missing_source_preserves_bridge_keys(self):
        with patch.object(feed, "cases", side_effect=FileNotFoundError):
            result = study()
        self.assertEqual(result["summary"]["status"], "UNKNOWN")
        self.assertEqual(set(result["cases"]), {"STRICT", "FLAT"})
        self.assertEqual(result["bridge"]["pairs"], {})
        self.assertEqual(result["bridge"]["books"], {})
