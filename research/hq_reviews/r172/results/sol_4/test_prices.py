from contextlib import redirect_stdout
from fractions import Fraction as Q
from io import StringIO
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r172 import feed
from api import _bounds, _exposure, prices
from run import main


def pair(v, g):
    amount = sum(v[0], feed.ZERO)
    return dict(v=v, g=g, amount=amount, fee=feed.F * amount, cash=1 - (1 + feed.F) * amount)


def row(plan, ready=True):
    return {"ready": ready, "pairs": dict.fromkeys(feed.PAIRS, plan)}


class PriceTest(unittest.TestCase):
    def setUp(self):
        self.v = ((Q("0.3"), Q("0.1")), (Q("0.2"), Q("0.2")))

    def test_exact_intervals_are_both_attained(self):
        g = (Q("1.0003"), Q(1))
        p = pair(self.v, g)
        amount, common = _exposure(p)
        shared, independent, _ = _bounds(g[0] - g[1], amount, common, 10)
        cap = Q(1, 1000)
        corners = list(product((0, cap), repeat=2))

        def terminal(gross, positions, shock):
            return gross - (1 + feed.F) * sum(a * b for a, b in zip(positions, shock, strict=True))

        def diff(a, b):
            return terminal(g[0], self.v[0], a) - terminal(g[1], self.v[1], b)

        common_values = [diff(x, x) for x in corners]
        independent_values = [diff(x, y) for x, y in product(corners, repeat=2)]
        self.assertEqual(shared, (min(common_values), max(common_values)))
        self.assertEqual(independent, (min(independent_values), max(independent_values)))
        self.assertGreater(shared[0], 0)
        self.assertLess(independent[0], 0)

    def test_touch_is_not_strict_and_not_a_flip_for_either_sign(self):
        edge = (1 + feed.F) * Q("0.0001")
        plans = [pair(self.v, (1 + d, Q(1))) for d in (edge, -edge, 0, Q("0.0003"))]
        cash = row(pair(((), ()), (Q(1), Q(1))), ready=False)
        result = prices(iter([*map(row, plans), cash]))["BH"]
        self.assertEqual([result[k] for k in ("months", "active", "invested", "wins", "losses")],
                         [5, 4, 4, 2, 1])
        self.assertEqual(result["slip"]["10"], {
            "strict_shared": 1, "strict_independent": 0, "restored": 1,
            "flipped_shared": 0, "funded": 4,
        })
        self.assertEqual(result["slip"]["100"]["flipped_shared"], 3)

    def test_exact_funding_boundary_and_terminal_positivity(self):
        limit = 1 / ((1 + feed.F) * (1 + Q(1, 100)))
        charge = (1 + feed.F) * limit * Q(1, 100)
        tie = pair(((limit,), (limit,)), (Q(1), Q(1)))
        self.assertEqual(prices([row(tie)])["BH"]["slip"]["100"]["funded"], 1)
        over = limit + Q(1, 10**12)
        deficit = pair(((over,), (over,)), (Q(1), Q(1)))
        self.assertEqual(prices([row(deficit)])["BH"]["slip"]["100"]["funded"], 0)
        with self.assertRaises(ValueError):
            prices([row(pair(((limit,), (limit,)), (charge, Q(1))))])

    def test_cli_hides_failures_and_does_not_replace_an_output(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "new"
            stdout = StringIO()
            with patch("run._calculate", side_effect=OSError("private-marker")), redirect_stdout(stdout):
                self.assertEqual(main(root, out, root), 1)
            text = (out / "summary.json").read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["result"]["status"], "STOP")
            self.assertEqual(stdout.getvalue(), "STOP\n")
            self.assertNotIn("private-marker", text)
            with redirect_stdout(StringIO()):
                self.assertEqual(main(root, out, root), 1)
            self.assertEqual((out / "summary.json").read_text(encoding="utf-8"), text)

    def test_cli_marks_missing_outcome_unknown(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "new"
            stdout = StringIO()
            with patch("run._calculate", side_effect=ValueError("UNKNOWN - изменение позиции")):
                with redirect_stdout(stdout):
                    self.assertEqual(main(root, out, root), 1)
            self.assertEqual(json.loads((out / "summary.json").read_text())["result"]["status"], "UNKNOWN")
            self.assertEqual(stdout.getvalue(), "UNKNOWN\n")

    def test_cli_hides_write_failure(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            stdout = StringIO()
            with patch("run._calculate", return_value={"BH": {}}):
                with patch.object(Path, "open", side_effect=OSError("private-marker")):
                    with redirect_stdout(stdout):
                        self.assertEqual(main(root, root / "new", root), 1)
            self.assertEqual(stdout.getvalue(), "STOP\n")


if __name__ == "__main__":
    unittest.main()
