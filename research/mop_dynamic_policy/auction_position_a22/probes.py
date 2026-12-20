"""Содержательные пробы A22 без движка и без рыночных цен."""
from datetime import datetime
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from basis_a22 import basis_transition
from inventory import conditional_quantity, run_chain


DAYS = ["2020-01-0" + str(i) for i in range(2, 9)]
BASIS = {day: (Fraction(1), "verified") for day in DAYS}
ENOUGH = 1000000


def order(i, requested, fill=None, volume=ENOUGH, delivery=None):
    return {
        "year": 2020, "book": "B", "security_id": "test", "signal": "2020-01-01",
        "execution": DAYS[i], "signed_order": requested,
        "archived_fill": requested if fill is None else fill, "lag_volume": volume,
        "execution_volume": volume, "delivery": delivery,
    }


def check(rows, basis=BASIS):
    return run_chain(rows, DAYS, basis, 0, "lag", 10)


class InventoryProbes(unittest.TestCase):
    def test_sell_from_zero_and_later_buy(self):
        rows = check([order(0, -5), order(1, 7, delivery=DAYS[3]), order(4, -1)])
        self.assertEqual(rows[0]["mechanical_after"], (-5, -5))
        self.assertEqual(rows[0]["control_fill"], (0, 0))
        self.assertEqual(rows[1]["mechanical_after"], (-5, -5))
        self.assertEqual(rows[2]["mechanical_before"], (2, 2))
        self.assertEqual(rows[2]["control_before"], (7, 7))
        self.assertEqual(rows[2]["exact_prefix_min"], -5)

    def test_archived_canceled_buy(self):
        rows = check([order(0, 9, fill=0, volume=None), order(3, -9)])
        self.assertTrue(rows[0]["exact"])
        self.assertEqual(rows[0]["conditional_quantity"], (0, 0))
        self.assertEqual(rows[1]["sale_shortfall"], (9, 9))
        self.assertEqual(rows[1]["control_after"], (0, 0))

    def test_confirmed_split_before_delivery(self):
        changed = {**BASIS, DAYS[1]: (Fraction(2), "documented_split")}
        rows = check([order(0, 4, delivery=DAYS[2]), order(4, -8)], changed)
        self.assertEqual(rows[1]["mechanical_before"], (8, 8))
        self.assertEqual(rows[1]["control_fill"], (-8, -8))
        self.assertIn((DAYS[1], Fraction(2)), rows[1]["basis_changes"])

    def test_unconfirmed_quantity_basis(self):
        changed = {**BASIS, DAYS[3]: (None, "unconfirmed_quantity_basis")}
        rows = check([order(0, 4, delivery=DAYS[2]), order(4, -3)], changed)
        self.assertFalse(rows[1]["exact"])
        self.assertEqual(rows[1]["mechanical_before"], (None, None))
        self.assertEqual(rows[1]["gap_reason"], "unconfirmed_quantity_basis")

    def test_unknown_volume_and_no_recovery_to_exact(self):
        rows = check([order(0, 10, volume=None, delivery=DAYS[2]), order(3, -12)])
        self.assertEqual(rows[0]["conditional_quantity"], (0, 10))
        self.assertEqual(rows[1]["mechanical_after"], (-12, -2))
        self.assertEqual(rows[1]["control_after"], (0, 0))
        self.assertFalse(rows[1]["exact"])
        self.assertEqual(rows[1]["violation_status"], "guaranteed")
        self.assertNotEqual(conditional_quantity(10, 10, 0, 10), (0, 10))

    def test_unconfirmed_delivery_and_premature_delivery(self):
        rows = check([order(0, 8), order(2, -3), order(4, -3)])
        self.assertEqual(rows[0]["gap_reason"], "unknown_delivery")
        self.assertEqual(rows[1]["mechanical_before"], (0, 8))
        self.assertFalse(rows[2]["exact"])
        with self.assertRaises(ValueError):
            check([order(0, 8, delivery=DAYS[0])])

    def test_event_kind_and_ratio_must_agree(self):
        point = ("2019-12-31", {"share_factor_from_anchor": 1, "basis_failure": False})
        cash = {"event_type": "dividends", "split_ratio": 1, "basis_failure": False}
        self.assertEqual(basis_transition(point, cash, point, None, None)[0], 1)
        for event in ({**cash, "event_type": "spin_off"}, {**cash, "split_ratio": 2},
                      {**cash, "event_type": "splits"}):
            self.assertEqual(basis_transition(point, event, point, None, None),
                             (None, "unsupported_quantity_event"))


if __name__ == "__main__":
    unittest.main()
