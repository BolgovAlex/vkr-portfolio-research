"""Искусственные проверки границы сборки и полноты состояния."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.signal = "2019-12-31"
        self.universe = [dict(signal=self.signal, security_id=f"CUSIP.{i:09d}", active="1") for i in range(16)]
        self.marks = [dict(signal=x["signal"], security_id=x["security_id"], mark_usd="2.50") for x in self.universe]
        self.states = [dict(model=m, signal=self.signal, nav_usd="100", settled_usd="100", unsettled_usd="0", rights_usd="0") for m in "BHM"]
        self.holdings = [dict(model=m, signal=self.signal, security_id=x["security_id"], held_shares="0", mark_usd="2.5") for m in "BHM" for x in self.universe]

    def validate(self):
        return run.validate_inventory(self.holdings, self.states, self.universe, self.marks, (self.signal,))

    def test_complete_inventory_and_equal_decimals(self):
        holdings, _ = self.validate()
        self.assertEqual(len(holdings), 48)

    def test_missing_active_position_is_stop(self):
        self.holdings.pop()
        with self.assertRaises(ValueError):
            self.validate()

    def test_duplicate_position_is_stop(self):
        self.holdings.append(dict(self.holdings[0]))
        with self.assertRaises(ValueError):
            self.validate()

    def test_inactive_positive_exit_permitted_zero_forbidden(self):
        inactive = dict(signal=self.signal, security_id="CUSIP.INACTIVE", active="0")
        self.universe.append(inactive)
        self.marks.append(dict(signal=self.signal, security_id=inactive["security_id"], mark_usd="2.5"))
        position = dict(model="B", signal=self.signal, security_id=inactive["security_id"], held_shares="1", mark_usd="2.5")
        self.holdings.append(position)
        self.states[0]["nav_usd"] = "102.5"
        self.validate()
        position["held_shares"] = "0"
        with self.assertRaises(ValueError):
            self.validate()

    def test_missing_book_and_different_mark_are_stop(self):
        self.states.pop()
        with self.assertRaises(ValueError):
            self.validate()
        self.states.append(dict(model="M", signal=self.signal, nav_usd="100", settled_usd="100", unsettled_usd="0", rights_usd="0"))
        self.holdings[0]["mark_usd"] = "2.51"
        with self.assertRaises(ValueError):
            self.validate()

    def test_removed_inactive_positive_position_breaks_nav(self):
        inactive = dict(signal=self.signal, security_id="CUSIP.INACTIVE", active="0")
        self.universe.append(inactive)
        self.marks.append(dict(signal=self.signal, security_id=inactive["security_id"], mark_usd="2.5"))
        self.holdings.append(dict(model="B", signal=self.signal, security_id=inactive["security_id"], held_shares="81", mark_usd="2.5"))
        self.states[0]["nav_usd"] = "302.5"
        self.validate()
        self.holdings.pop()
        with self.assertRaisesRegex(ValueError, "NAV differs"):
            self.validate()


class LockTests(unittest.TestCase):
    def test_trusted_kit_and_changed_used_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "example.csv"
            data.write_bytes(b"column\nvalue\n")
            expected = hashlib.sha256(data.read_bytes()).hexdigest()
            kit = root / run.KIT
            kit.parent.mkdir(parents=True)
            kit.write_text("path,sha256\nexample.csv," + expected + "\n", encoding="utf-8")
            kit_sha = hashlib.sha256(kit.read_bytes()).hexdigest()
            with patch.object(run, "KIT_SHA", kit_sha):
                locked = run.LockedInputs(root)
                self.assertEqual(locked.rows("example.csv"), [{"column": "value"}])
                data.write_bytes(b"column\nchanged\n")
                with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                    locked.read("example.csv")
                with self.assertRaisesRegex(ValueError, "without pinned SHA"):
                    locked.read("unlisted.csv")

    def test_changed_kit_is_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            kit = Path(tmp) / run.KIT
            kit.parent.mkdir(parents=True)
            kit.write_text("path,sha256\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                run.LockedInputs(tmp)


if __name__ == "__main__":
    unittest.main()
