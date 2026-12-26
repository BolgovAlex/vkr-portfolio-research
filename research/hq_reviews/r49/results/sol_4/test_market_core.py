"""Авторские проверки дневного рынка R49 на искусственном входе"""

import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r49.results.sol_4.market_core import MODELS, SCOPE, market


class MarketCoreTest(unittest.TestCase):
    def setUp(self):
        positions = {
            "A": {"held": 0, "change": 2, "limit_cents": 100},
            "B": {"held": 3, "change": -2, "limit_cents": 200},
            "C": {"held": 0, "change": 1, "limit_cents": 150},
            "D": {"held": 1, "change": -1, "limit_cents": 130},
            "E": {"held": 1, "change": -2, "limit_cents": 90},
            "F": {"held": 0, "change": 0, "limit_cents": None},
        }
        book = {"cash": 10_000_000, "reserve": 3_501_050, "positions": positions}
        self.seed = {
            "scope": SCOPE,
            "price_keys": list("ABCDE"),
            "event_keys": list("ABCDEF"),
            "books": {model: deepcopy(book) for model in MODELS},
        }
        self.day = {
            "scope": SCOPE,
            "case": "TOUCH",
            "t": 0,
            "marks": {"A": 100, "B": 200, "C": 151, "D": 129, "E": 90},
            "coverage": dict.fromkeys("ABCDE", 0) | {"F": 1},
            "ex": {"F": {"origin": "D0", "due": 2, "rate": 0}},
        }
        self.loader = Mock(return_value=self.day)

    def test_strict_stops_before_reading_any_input(self):
        result = market(None, "unknown", -1, self.loader, "STRICT")
        self.loader.assert_not_called()
        self.assertEqual((result["status"], result["reason"], result["reads"]), ("STOP", "FE_NONSESSION", 0))
        self.assertEqual((result["market"], result["submission"]), ("NOT_GRANTED", "STOP"))

    def test_unavailable_mode_case_and_day_refuse_before_callback(self):
        for case, t, mode, key in (
            ("TOUCH", 0, "LIVE", "mode"),
            ("unknown", 0, "NEXT_CLOSE", "case"),
            ("TOUCH", True, "NEXT_CLOSE", "t"),
            ("TOUCH", 5, "NEXT_CLOSE", "t"),
        ):
            with self.subTest(case=case, t=t, mode=mode), self.assertRaisesRegex(ValueError, key):
                market(self.seed, case, t, self.loader, mode)
        self.loader.assert_not_called()

    def test_d0_fills_at_limit_with_exact_commissions_and_no_mutation(self):
        seed_before = deepcopy(self.seed)
        days_before = deepcopy(self.day)
        result = market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)
        self.assertEqual((result["status"], result["reads"]), ("OK", 1))
        expected = {
            "scope": SCOPE,
            "fills": {"A": 2, "B": -2, "C": 0, "D": 0, "E": 0},
            "reasons": {
                "A": "FILLED", "B": "FILLED", "C": "LIMIT_PRICE", "D": "LIMIT_PRICE", "E": "INSUFFICIENT_HOLDING",
            },
            "debit": 2_000_600,
            "proceeds": 3_998_800,
            "fees": 1_800,
        }
        self.assertEqual(result["deals"], {model: expected for model in MODELS})
        self.assertEqual(self.seed, seed_before)
        self.assertEqual(result["day"], days_before)
        result["day"]["ex"]["F"]["rate"] = 1
        self.assertEqual(self.day, days_before)

    def test_d4_reads_only_d4_and_does_not_repeat_orders(self):
        self.day["t"] = 4
        self.day["marks"]["C"] = 149
        self.day["coverage"]["F"] = 0
        self.day["ex"] = {}
        result = market(self.seed, "TOUCH", 4, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 4)
        self.assertEqual(result["day"]["marks"]["C"], 149)
        self.assertEqual(result["deals"], {
            model: {"scope": SCOPE, "fills": {}, "reasons": {}, "debit": 0, "proceeds": 0, "fees": 0}
            for model in MODELS
        })

    def test_missing_coverage_and_missing_event_stop(self):
        del self.day["coverage"]["A"]
        with self.assertRaisesRegex(ValueError, r"coverage\.A"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)
        self.loader.reset_mock()
        self.day["coverage"]["A"] = 0
        del self.day["ex"]["F"]
        with self.assertRaisesRegex(ValueError, r"ex\.F"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)

    def test_missing_source_and_missing_date_report_the_key(self):
        with self.assertRaisesRegex(ValueError, "load_day"):
            market(self.seed, "TOUCH", 0, None, "NEXT_CLOSE")
        self.loader.side_effect = KeyError(0)
        with self.assertRaisesRegex(ValueError, r"day\.TOUCH\.D0"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)

    def test_extra_mark_and_missing_due_stop(self):
        self.day["marks"]["F"] = 100
        with self.assertRaisesRegex(ValueError, r"marks\.F"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)
        self.loader.reset_mock()
        del self.day["marks"]["F"]
        del self.day["ex"]["F"]["due"]
        with self.assertRaisesRegex(ValueError, r"ex\.F\.due"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_called_once_with("TOUCH", 0)

    def test_reserve_cannot_be_financed_by_proceeds(self):
        self.seed["books"]["M"]["cash"] = 3_501_049
        with self.assertRaisesRegex(ValueError, r"books\.M\.cash"):
            market(self.seed, "TOUCH", 0, self.loader, "NEXT_CLOSE")
        self.loader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
