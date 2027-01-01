from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r175 import feed
from api import _purchase_m, execute, study
from run import main


class ExecutionTest(unittest.TestCase):
    def test_limit_one_cent_on_each_side_and_exact_touch(self):
        for direction in (1, -1):
            order = feed.order("I", 80 * direction, 10000)
            for price, expected in ((10000 - direction, direction * 17),
                                    (10000, direction * 17), (10000 + direction, 0)):
                with self.subTest(direction=direction, price=price):
                    self.assertEqual(execute(order, direction * 40, {"price": price, "size": 17}), {
                        "id": order["id"], "name": "I", "qty": expected,
                        "price": price, "fee": 10 * price * abs(expected),
                    })

    def test_two_caps_and_zero_fill_do_not_change_inputs(self):
        order = feed.order("M", -50, 9700)
        quote = {"price": 9701, "size": 50}
        original = (order.copy(), quote.copy())
        result = execute(order, -38, quote)
        self.assertEqual((result["qty"], result["fee"]), (-38, 3_686_380))
        self.assertEqual(execute(order, 0, quote)["fee"], 0)
        self.assertEqual(execute(order, -38, {"price": 9701, "size": 0})["qty"], 0)
        self.assertEqual(execute(order, -38, {"price": 9701, "size": 0})["fee"], 0)
        self.assertEqual((order, quote), original)

    def test_bad_input_raises_instead_of_reporting_zero(self):
        order = feed.order("I", 80, 10000)
        quote = {"price": 10000, "size": 40}
        problems = (
            (order, -1, quote), (order, 81, quote), (order, 1.0, quote), (order, True, quote),
            (dict(order, qty=0), 0, quote), (dict(order, limit=0), 40, quote),
            (dict(order, name="Z"), 40, quote), ({"name": "I"}, 40, quote),
            (order, 40, dict(quote, price=0)), (order, 40, dict(quote, size=-1)),
            (order, 40, dict(quote, size=40.0)),
        )
        for values in problems:
            with self.subTest(values=values), self.assertRaises(ValueError):
                execute(*values)

    def test_study_and_independent_grid_formula(self):
        cases = tuple(feed.cases())
        self.assertEqual(len(cases), 648)
        baseline = {}
        for k, early, bp in cases:
            free = (35_900 + (23_976 if early else 0)) * 1_000_000 - k * 100_100_000
            unit = 100_100_000 + 10_010 * bp
            expected = max(0, min(79, free // unit - 240))
            self.assertEqual(_purchase_m(k, early, bp), expected)
            baseline[k, early, bp] = expected

        result = study()
        self.assertEqual(result["filled_i"], [40, 40, 80, 80])
        self.assertEqual(result["fee_i"], [4_000_000, 4_000_000, 8_000_000, 8_000_000])
        self.assertEqual(result["lost_m"], {"0": 0, "1": 0, "10": 0, "100": 129})
        self.assertEqual([baseline[case] for case in feed.PRIMARY], [79, 78, 79, 38])
        for bp in feed.BPS:
            paired_loss = sum(
                baseline[k, early, 0] - baseline[k, early, bp]
                for k, early, shift in cases if shift == bp
            )
            self.assertEqual(result["lost_m"][str(bp)], paired_loss)

    def test_cli_failure_is_opaque_and_preserves_a_previous_output(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "new"
            stdout = StringIO()
            with patch("api.study", side_effect=ValueError("private-marker")), redirect_stdout(stdout):
                self.assertEqual(main(root, out), 1)
            text = (out / "summary.json").read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["result"]["status"], "STOP")
            self.assertNotIn("private-marker", text)
            with redirect_stdout(stdout):
                self.assertEqual(main(root, out), 1)
            self.assertEqual((out / "summary.json").read_text(encoding="utf-8"), text)
            self.assertEqual(stdout.getvalue(), "STOP\nSTOP\n")


if __name__ == "__main__":
    unittest.main()
