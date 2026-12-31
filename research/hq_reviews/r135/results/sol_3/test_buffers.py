from copy import deepcopy
from fractions import Fraction
from math import fsum
import json
import unittest

from api import FEE, MAX_STRESS, TOL, _assessment, _limit, buffer


def example(*, d=0.01, lost=(1, 0), actual=(0.10, None)):
    x = (0.08, 0.07)
    order = dict(x=x, c=(0.06, x[1]), e=0.02, fee=FEE * 0.04, turnover=0.04)
    return {
        "order": order,
        "weights": {"keep": x, "logit": (x[0] - d, x[1] + d)},
        "moves": {"logit": (0, 1, d) if d else None},
        "lost": lost,
        "actual": actual,
    }


class BufferTests(unittest.TestCase):
    def test_sales_cash_and_premium_use_the_same_fee_rate(self):
        row = example()
        initial = deepcopy(row)
        z = buffer(row, "logit")
        self.assertEqual(row, initial)
        self.assertEqual(set(z), {
            "moved", "cash", "money_limit", "exposure_limit", "future_saving", "break_even",
        })
        self.assertAlmostEqual(z["cash"], 0.849988, places=14)
        self.assertEqual(z["cash"], buffer(row, "keep")["cash"])
        self.assertEqual(z["money_limit"], MAX_STRESS)
        self.assertEqual(z["exposure_limit"], MAX_STRESS)
        self.assertAlmostEqual(z["future_saving"], 0.0000033, places=16)
        self.assertAlmostEqual(z["break_even"], float(Fraction(33, 100030)), places=14)
        json.dumps(z, allow_nan=False)
        row["order"]["e"] = 0.0
        with self.assertRaisesRegex(ValueError, "TURNOVER"):
            buffer(row, "logit")

    def test_fixed_marks_can_bind_even_with_cash(self):
        row = example()
        issuer = 0.1 * (1.0 - row["order"]["fee"])
        x = (0.08, issuer - 0.01)
        row["order"].update(x=x, c=(0.06, x[1]))
        row["weights"].update(keep=x, logit=(x[0] - 0.01, issuer))
        z = buffer(row, "logit")
        self.assertEqual(z["money_limit"], MAX_STRESS)
        self.assertEqual(z["exposure_limit"], 0.0)

    def test_exposure_boundary_interior_basket_limit(self):
        row = example()
        fee = row["order"]["fee"]
        cost = 0.004 * 0.01 * (1.0 + FEE)
        total = 0.8 * (1.0 - fee - cost)
        x = (0.090, 0.080) + ((total - 0.17) / 8,) * 8
        target = (0.08, 0.09) + x[2:]
        row["order"].update(x=x, c=(0.070,) + x[1:])
        row["weights"].update(keep=x, logit=target)
        row["lost"] = None
        z, (issuer, equity) = _assessment(row, "logit")
        self.assertGreater(issuer, equity)
        self.assertAlmostEqual(z["exposure_limit"], 0.004, places=12)
        rate = z["exposure_limit"]
        capital = 1.0 - fee - rate * 0.01 * (1.0 + FEE)
        self.assertAlmostEqual(fsum(target), 0.8 * capital)
        self.assertLess(0.8 * (capital - 1e-8), fsum(target))

    def test_no_move_censoring_and_future_do_not_change_today(self):
        row = example()
        known = buffer(row, "logit")
        row.update(lost=None, actual=None)
        unknown = buffer(row, "logit")
        for field in ("moved", "cash", "money_limit", "exposure_limit"):
            self.assertEqual(known[field], unknown[field])
        for field in ("future_saving", "break_even"):
            self.assertIsNone(unknown[field])
        z = buffer(example(d=0), "logit")
        for field in ("money_limit", "exposure_limit", "break_even"):
            self.assertIsNone(z[field])
        self.assertEqual(z["future_saving"], 0.0)
        self.assertIsNone(buffer(example(d=0, lost=None), "logit")["future_saving"])

    def test_future_saving_only_uses_nonzero_lost_coefficients(self):
        positive = buffer(example(actual=(0.10, None)), "logit")
        self.assertGreater(positive["break_even"], 0.0)
        negative = buffer(example(lost=(0, 1), actual=(None, 0.10)), "logit")
        self.assertLess(negative["break_even"], 0.0)
        no_saving = buffer(example(lost=(0, 0), actual=(None, None)), "logit")
        self.assertEqual(no_saving["break_even"], 0.0)
        unknown = buffer(example(lost=(1, 1)), "logit")
        self.assertIsNone(unknown["future_saving"])
        high = buffer(example(actual=(100.0, None)), "logit")
        self.assertGreater(high["break_even"], MAX_STRESS)

    def test_unknown_posting_does_not_zero_other_metrics(self):
        row = example()
        row["order"]["e"] = None
        z = buffer(row, "logit")
        self.assertIsNone(z["cash"])
        self.assertIsNone(z["money_limit"])
        self.assertEqual(z["exposure_limit"], MAX_STRESS)
        self.assertGreater(z["future_saving"], 0.0)
        row["order"]["fee"] = None
        self.assertIsNone(buffer(row, "logit")["exposure_limit"])

    def test_small_move_and_zero_slack_keep_distinct_meaning(self):
        z = buffer(example(d=1e-12), "logit")
        self.assertEqual(z["moved"], 1e-12)
        self.assertGreater(z["future_saving"], 0.0)
        self.assertEqual(_limit(0.0, 0.01), 0.0)
        self.assertEqual(_limit(-TOL, 0.01), 0.0)
        self.assertEqual(_limit(TOL, 0.01), TOL / 0.01)
        self.assertIsNone(_limit(1.0, 0.0))


if __name__ == "__main__":
    unittest.main()
