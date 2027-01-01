"""Точный хвост, ограничения и обезличенный отказ на вымышленных входах"""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r172 import feed

import run
from api import ES_FIELDS, _public_tails, risk, tail_contributions


def group(left, right):
    return tuple(left), tuple(right), tuple(a - b for a, b in zip(left, right, strict=True))


class RiskTests(unittest.TestCase):
    def test_fractional_tail_with_equal_boundary_losses(self):
        top, tied = Q(".1"), Q(".05")
        losses = (tied,) + (top,) * 13 + (0,) * 254 + (tied,) * 2
        contributions = tail_contributions(losses)
        for i in (0, 268, 269):
            self.assertEqual(contributions[i], tied / 81)
        self.assertEqual(contributions[1:14], (top / Q("13.5"),) * 13)
        self.assertEqual(sum(contributions), Q(53, 540))
        self.assertEqual(sum(loss >= feed.BUDGET for loss in losses), 16)

    def test_binding_causes_count_once_per_month(self):
        paths = {law: ((Q(".01"), Q(".02")),) for law in feed.LAWS}
        s = 1 / (10 + feed.F)
        b = feed.composition((s, Q(0)), paths)
        h = feed.composition((Q(0), s), paths)
        z = feed.composition((Q(0), Q(0)), paths)
        books = {"B": b, "H": h, "M": z}
        plans = {}
        for pair in feed.PAIRS:
            plan = feed.matched(*(books[k] for k in pair))
            plan.update(feed.outcome(plan, (Q("-.6"), Q(0))))
            plans[pair] = plan
        out = risk([
            dict(day=0, ready=True, books=books, pairs=plans),
            dict(day=1, ready=False, books={}, pairs={k: feed.empty() for k in feed.PAIRS}),
        ])
        self.assertEqual(out["BH"]["binding"], dict(size=1, equity=0, name=1, es=0))
        self.assertEqual(out["BH"]["ties"], 1)
        self.assertEqual(out["BH"]["risk_gt"], 1)
        self.assertEqual(out["BH"]["hits_left"], 1)
        self.assertEqual(out["BH"]["hits_right"], 0)
        self.assertEqual(out["BM"]["binding"], dict(size=1, equity=0, name=0, es=0))
        self.assertEqual(out["BM"]["risk_eq"], 1)
        self.assertTrue(all(out["BH"][key] is None for key in ES_FIELDS))

    def test_sparse_tail_difference_suppresses_both_sides(self):
        left = (Q(".2"),) + (Q(".1"),) * 13 + (0,) * 256
        right = (Q(".201"),) + left[1:]
        values = group(tail_contributions(left), tail_contributions(right))
        self.assertGreaterEqual(feed.support(values[0]), 5)
        self.assertGreaterEqual(feed.support(values[1]), 5)
        self.assertEqual(feed.support(values[2]), 1)
        self.assertEqual(_public_tails({"BH": values})["BH"], dict.fromkeys(ES_FIELDS))

    def test_rare_recoverable_contrasts_protect_main_pair(self):
        bh = group((Q(".15"),) * 9, (Q(".05"),) * 9)
        hm = group((Q(".07"),) * 9, (Q(".03"),) * 9)
        bm = group((Q(".201"),) + (Q(".20"),) * 8, (Q(".06"),) * 9)
        published = _public_tails({"BH": bh, "BM": bm, "HM": hm})
        self.assertIsNotNone(published["BH"]["es_diff"])
        self.assertEqual(published["BM"], dict.fromkeys(ES_FIELDS))
        self.assertEqual(published["HM"], dict.fromkeys(ES_FIELDS))

    def test_cli_errors_do_not_expose_exception_or_overwrite(self):
        secret = "PRIVATE_MARKER"
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            stderr = io.StringIO()
            with patch.object(run, "_calculate", side_effect=ValueError(secret)), redirect_stderr(stderr):
                self.assertEqual(run.main(tmp, out, tmp), 2)
                self.assertEqual(run.main(tmp, out, tmp), 2)
            payload = (out / "summary.json").read_text()
            self.assertEqual(json.loads(payload), {"result": {"status": "STOP", "reason": "INPUT_OR_CONTRACT"}})
            self.assertNotIn(secret, payload + stderr.getvalue())
            self.assertNotIn(tmp, payload + stderr.getvalue())
            self.assertNotIn("Traceback", stderr.getvalue())

            failed_write = io.StringIO()
            with (
                patch.object(run, "_calculate", return_value={}),
                patch.object(run, "_write", side_effect=OSError(secret)),
                redirect_stderr(failed_write),
            ):
                self.assertEqual(run.main(tmp, Path(tmp) / "failed", tmp), 2)
            self.assertEqual(json.loads(failed_write.getvalue()),
                             {"result": {"status": "STOP", "reason": "OUTPUT_WRITE"}})


if __name__ == "__main__":
    unittest.main()
