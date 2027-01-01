from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from api import _full_limit, feed, study, submit
from run import HERE, main


class SubmissionTests(unittest.TestCase):
    def test_exact_limit_and_one_millionth_short_with_receivable(self):
        state = feed.initial()
        state["cash"] = 79 * 100_100_000
        state["due"]["unpaid"] = 1_000_000_000
        order = feed.order("M", 79, 10_000)
        baseline = deepcopy((state, order))
        self.assertEqual(submit(state, order), 79)
        self.assertEqual((state, order), baseline)
        state["cash"] -= 1
        self.assertEqual(submit(state, order), 78)
        state["cash"] = 0
        self.assertEqual(submit(state, order), 0)

    def test_sale_and_integer_contract(self):
        state = feed.initial()
        state["cash"] = 0
        state["qty"]["M"] = 38
        self.assertEqual(submit(state, feed.order("M", -50, 9_700)), -38)
        self.assertEqual(submit(state, feed.order("I", -1, 10_000)), 0)
        self.assertEqual(submit(state, feed.order("M", 0, 9_700)), 0)
        self.assertRaises(ValueError, submit, state, feed.order("M", True, 9_700))
        self.assertRaises(ValueError, submit, state, feed.order("M", 1, 0))

    def test_grid_and_recovery(self):
        result = study()
        self.assertEqual(result["bought_m"], [79, 78, 79, 38])
        self.assertEqual(result["extra_cash"], [0, 35_900_000, 0, 4_039_900_000])
        self.assertEqual(result["full_until"], {"0": 39, "1": 39, "10": 39, "100": 36})
        self.assertEqual(result["shortened"], 167)
        self.assertIsNone(_full_limit(99, 100, 25, 80))
        self.assertEqual(_full_limit(100, 100, 25, 80), 0)
        self.assertEqual(_full_limit(150, 100, 25, 80), 2)
        self.assertEqual(_full_limit(149, 100, 25, 80), 1)

    def test_cli_will_not_overwrite(self):
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "existing"
            out.mkdir()
            result = out / "summary.json"
            result.write_text("unchanged", encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "^STOP - "):
                main([str(HERE.parents[4]), str(out)])
            self.assertEqual(result.read_text(encoding="utf-8"), "unchanged")
