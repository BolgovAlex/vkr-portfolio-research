from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r188 import feed


def _daily(values):
    start = date(2020, 1, 1)
    return [
        {
            "book": "H", "date": (start + timedelta(days=i)).isoformat(),
            "phase": "START" if i == 0 else "MODEL",
            "nav_usd": Decimal(nav), "cash_usd": Decimal(0), "pending_usd": Decimal(0),
            "rights_usd": Decimal(0), "equity_usd": Decimal(nav),
            "gross_usd": Decimal(0), "fee_usd": Decimal(0),
        }
        for i, nav in enumerate(values)
    ]


class ProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(feed, "horizons", side_effect=AssertionError("вход R133")):
            cls.panels = api.study()["panels"]

    def test_tied_peak_trough_and_recovery(self):
        rows = _daily([100, 100, 90, 90, 100, 95, 90, 100])
        before = deepcopy(rows)
        with patch.object(feed, "paths", side_effect=AssertionError("чтение в profile")):
            r = api.profile(rows)
        self.assertEqual(rows, before)
        self.assertEqual((r["peak"], r["trough"], r["recovery"]), ("2020-01-02", "2020-01-03", "2020-01-05"))
        self.assertEqual(Decimal(r["drawdown_pct"]), Decimal(10))
        self.assertEqual((r["underwater_steps"], r["longest_underwater_steps"], r["underwater_total_steps"]),
                         (2, 2, 4))
        self.assertEqual(r["deepest"]["peak_to_recovery_steps"], 3)
        self.assertFalse(r["unrecovered_end"])

    def test_open_episode_and_no_drawdown_are_distinct(self):
        r = api.profile(_daily([100, 90, 95, 95]))
        self.assertIsNone(r["recovery"])
        self.assertTrue(r["unrecovered_end"])
        self.assertEqual(r["recovery_status"], "UNKNOWN")
        self.assertEqual(r["underwater_steps"], 3)
        self.assertEqual(r["ending_episode"]["last_observed_below"], "2020-01-04")
        flat = api.profile(_daily([100, 100, 101]))
        self.assertEqual((flat["peak"], flat["trough"], flat["recovery"]), (None, None, None))
        self.assertEqual((Decimal(flat["drawdown_pct"]), flat["underwater_steps"]), (Decimal(0), 0))
        self.assertEqual(flat["recovery_status"], "NO_DRAWDOWN")
        self.assertIsNone(api.profile([])["drawdown_pct"])

    def test_r67_leadership_and_peak_crosses_phase_boundary(self):
        panel = self.panels["R67"]
        b = panel["books"]["B"]
        self.assertEqual(b["end_nav_usd"], "118832.42381400")
        self.assertEqual(b["drawdown_pct"], "9.714675696538")
        self.assertEqual((b["underwater_steps"], b["longest_underwater_steps"]), (36, 46))
        self.assertEqual(panel["leaders"]["end_nav"], ["B"])
        self.assertEqual(panel["leaders"]["smallest_drawdown"], ["B"])
        phase = panel["plan_close_3"]["H"]
        self.assertEqual((phase["date"], phase["peak"], phase["drawdown_pct"]),
                         ("2020-06-12", "2020-06-02", "3.127055443544"))

    def test_m03_control_and_unrecovered_peak(self):
        panel = self.panels["M03"]
        self.assertEqual(panel["leaders"]["end_nav"], ["M10"])
        self.assertEqual(panel["leaders"]["smallest_drawdown"], ["M10"])
        self.assertEqual(panel["leaders"]["shortest_longest_underwater"], ["M3", "M10"])
        self.assertEqual(panel["leaders"]["fewest_underwater_steps"], ["H", "M1"])
        h = panel["books"]["H"]
        self.assertEqual(h["underwater_steps"], 125)
        self.assertTrue(h["deepest"]["unrecovered"])
        self.assertIsNone(h["recovery"])
        self.assertEqual(panel["drawdown_controls"]["H-M10"]["published_drawdown_diff_pp"], "10.54183269")
        self.assertEqual(panel["books"]["M10"]["recovery"], "2017-07-18")
        self.assertTrue(panel["books"]["M10"]["unrecovered_end"])

    def test_r67_bridge_reconciles_peak_to_trough(self):
        r = self.panels["R67"]["books"]["H"]["peak_to_trough_account"]
        self.assertEqual(r["delta"]["cash_usd"], "36837.28447200")
        self.assertEqual(r["delta"]["nav_usd"], "-12150.92052800")
        flows = r["flows"]
        self.assertEqual(
            Decimal(r["delta"]["nav_usd"]),
            Decimal(flows["price_change_usd"]) + Decimal(flows["earned_usd"]) - Decimal(flows["fee_usd"]),
        )

    def test_calendar_and_bad_balance_stop(self):
        rows = _daily([100, 80, 90])
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.profile([rows[0], rows[2], rows[1]])
        wrong = rows[:2] + [{**rows[2], "cash_usd": Decimal(1)}]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.profile(wrong)
        missing = rows[:2] + [{**rows[2], "nav_usd": None}]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.profile(missing)
