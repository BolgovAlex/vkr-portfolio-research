"""Денежные проверки и порог потерь на вымышленных наблюдениях"""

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

from r173 import feed

import run
from api import BUDGET, tail


def evaluated(g, es=(0, 0), *, hb="B", h="H"):
    amount = Q(".4")
    fee = amount * feed.F
    return dict(
        ready=True,
        fit={},
        choices=dict(CAL_HB=hb, CAL_H=h, H="H"),
        pair=dict(
            amount=amount, fee=fee, cash=1 - amount - fee,
            v=((amount, 0), (0, amount)), g=g, es=es,
        ),
    )


class TailTests(unittest.TestCase):
    def test_exact_five_percent_has_different_flags(self):
        eps = Q(1, 10**12)
        result = tail([evaluated((1 - BUDGET, 1 - BUDGET + eps), (BUDGET, BUDGET + eps))])
        self.assertEqual(result["balance_ok"], 1)
        self.assertEqual(
            result["portfolios"],
            dict(CAL_HB=dict(over_budget=0, hits=1), CAL_H=dict(over_budget=1, hits=0),
                 H=dict(over_budget=1, hits=0)),
        )
        self.assertEqual(result["controls"], dict.fromkeys(feed.DECISIONS, dict(avoided=0, introduced=1)))

    def test_paired_flows_and_common_denominator(self):
        rows = [
            evaluated((Q(".94"), Q(".96"))),
            evaluated((Q(".96"), Q(".94"))),
            evaluated((Q(".92"), Q(".94")), hb="H"),
            evaluated((Q(".94"), Q(".96")), h="B"),
            dict(ready=True, fit=None, choices=None),
            dict(ready=False, fit=None, choices=None),
        ]
        result = tail(iter(rows))
        self.assertEqual((result["months"], result["active"], result["evaluated"]), (6, 5, 4))
        self.assertEqual((result["picks_b"], result["balance_ok"]), (3, 4))
        self.assertEqual({name: p["hits"] for name, p in result["portfolios"].items()},
                         dict(CAL_HB=3, CAL_H=3, H=2))
        self.assertEqual(result["controls"], dict(CAL_H=dict(avoided=1, introduced=1),
                                                   H=dict(avoided=1, introduced=2)))

    def test_changed_fees_unequal_purchases_or_borrowing_stop(self):
        for case in ("fee", "nominal", "cash"):
            with self.subTest(case=case):
                row = evaluated((Q(1), Q(1)))
                pair = row["pair"]
                if case == "fee":
                    pair["fee"] += Q(1, 10**12)
                    pair["cash"] -= Q(1, 10**12)
                elif case == "nominal":
                    pair["v"] = (pair["v"][0], (0, Q(".399999")))
                else:
                    pair.update(amount=Q(1), fee=feed.F, cash=-feed.F, v=((1, 0), (0, 1)))
                with self.assertRaisesRegex(ValueError, "STOP_BALANCE"):
                    tail([row])

    def test_missing_outcome_is_unknown(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN_MISSING_OUTCOME"):
            tail([evaluated((None, Q(1)))])
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            with patch.object(run, "_calculate", side_effect=ValueError("UNKNOWN - изменение позиции")):
                self.assertEqual(run.main(tmp, out, tmp), 2)
            result = json.loads((out / "summary.json").read_text())
            self.assertEqual(result, {"result": {"status": "UNKNOWN", "reason": "MISSING_OUTCOME"}})

    def test_cli_failures_are_anonymous_and_preserve_existing_output(self):
        secret = "PRIVATE_MARKER"
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            stderr = io.StringIO()
            with patch.object(run, "_calculate", side_effect=OSError(secret)), redirect_stderr(stderr):
                self.assertEqual(run.main(tmp, out, tmp), 2)
                self.assertEqual(run.main(tmp, out, tmp), 2)
            payload = (out / "summary.json").read_text()
            self.assertEqual(json.loads(payload), {"result": {"status": "STOP", "reason": "INPUT_OR_CONTRACT"}})
            self.assertEqual(json.loads(stderr.getvalue()), {"result": {"status": "STOP", "reason": "OUTPUT_DIRECTORY"}})
            self.assertNotIn(secret, payload + stderr.getvalue())
            self.assertNotIn(tmp, payload + stderr.getvalue())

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
