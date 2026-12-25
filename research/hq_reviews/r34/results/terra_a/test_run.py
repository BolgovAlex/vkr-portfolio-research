"""Проверки порядка входов и независимого контроля границ"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calc
import inputs
import run

ROOT = Path(__file__).resolve().parents[5]


def exit_row():
    return dict(model="H", signal="2020-02-28", security_id="CUSIP.X", symbol="X", shares="10",
                mark_usd="100", authorization="NOT_GRANTED")


def price_row():
    return dict(signal="2020-02-28", date="2020-03-02", security_id="CUSIP.X", source_rows="1",
                source_status="conditional_nominal_vendor_close", source_close_usd="100",
                share_factor_from_anchor="1", cash_failure="false", basis_failure="false", unit="USD",
                unit_evidence="nominal_close_candidate_usd", admissible="OK", admissible_close_usd="100", reason="")


class StageTests(unittest.TestCase):
    def test_limit_stage_does_not_read_march_price(self):
        locked = inputs.Locked(ROOT)
        rows = run.stage_limits(locked)
        self.assertEqual(len(rows), 11)
        self.assertNotIn(inputs.CLOSES, locked.used)
        self.assertEqual({row["symbol"]: row["sell_limit_cents"] for row in rows},
                         {"DTE": 10609, "FE": 4231, "PAYX": 7361, "SYY": 6332})

    def test_frozen_mismatch_stops_before_reading_prices(self):
        actual = inputs.Locked(ROOT)

        class FailingFrozen:
            root, used = actual.root, actual.used
            calls = []

            def read(self, rel):
                self.calls.append(rel)
                if rel == inputs.FROZEN:
                    raise inputs.Stop("frozen input unavailable", path=rel, action="freeze_limits")
                return actual.read(rel)

        fake = FailingFrozen()
        with tempfile.TemporaryDirectory() as temp, patch.object(run.inputs, "Locked", return_value=fake):
            target = Path(temp) / "out"
            with self.assertRaises(inputs.Stop):
                run.main(ROOT, target)
            summary = json.loads((target / "summary.json").read_text())
            self.assertEqual((summary["code_status"], summary["path"]), ("STOP", inputs.FROZEN))
            self.assertEqual(summary["historical_sequence_status"], "FAIL_PRICE_VIEW_BEFORE_FREEZE")
            self.assertFalse((target / "limits.csv").exists())
            self.assertNotIn(inputs.CLOSES, fake.calls)


class VerifyTests(unittest.TestCase):
    def test_rejects_nonminimal_or_missing_bound(self):
        r33 = run.pinned_r33(inputs.Locked(ROOT))
        frozen = calc.freeze_limits([exit_row()])
        values = calc.scenarios(frozen, {"CUSIP.X": price_row()}, r33)
        run.verify_scenarios(frozen, values)
        broken = copy.deepcopy(values)
        first = next(row for row in broken if row["scenario"] == "baseline")
        first["required_first_shares"] = int(first["required_first_shares"]) - 1
        with self.assertRaises(inputs.Stop):
            run.verify_scenarios(frozen, broken)
        broken = copy.deepcopy(values)
        broken.pop()
        with self.assertRaises(inputs.Stop):
            run.verify_scenarios(frozen, broken)


if __name__ == "__main__":
    unittest.main(verbosity=2)
