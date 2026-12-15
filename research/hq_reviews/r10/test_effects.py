"""Content checks after parsing, in addition to the file hash checks."""
import io
import sys
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path

import three_effects as fx


class Corruption(unittest.TestCase):
    def setUp(self):
        self.replay, self.pair, self.alloc = fx.read(ROOT)

    def rejected(self, label):
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, label):
            fx.verify(self.replay, self.pair, self.alloc)

    def test_calendar(self):
        self.alloc["equal"]["calendar_2021"]["signals"].popitem()
        self.rejected("equal")

    def test_flag(self):
        self.replay["arms"]["control"]["market_paths"]["0"]["counts"]["selected_moment_breach"] = 0
        self.rejected("counts")

    def test_changed_moment_same_flag(self):
        state = next(iter(self.replay["arms"]["control"]["calendar_2021"]["signals"].values()))
        state["selected_moment"] = "2"
        self.rejected("moment selected")

    def test_canceling_changes(self):
        reports = self.alloc["pairs"]["1"]["months"]
        reports[1]["kelly_minus_equal"] += Decimal("0.001")
        reports[2]["kelly_minus_equal"] -= Decimal("0.001")
        self.rejected("month delta")

    def test_month_end(self):
        self.pair["experiments"]["equity_5pct"]["paired"]["0"]["months"][2]["end"] = "2021-01-01"
        self.rejected("end dates")

    def test_swapped_reference(self):
        self.alloc["kelly"]["market_paths"]["0"] = self.alloc["kelly"]["market_paths"]["1"]
        self.rejected("reference mismatch")


ROOT = Path(".")
if __name__ == "__main__":
    if len(sys.argv) > 1:
        ROOT = Path(sys.argv.pop(1))
    unittest.main()
