"""Авторские проверки публичного реестра и опасного края повтора"""

import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "research" / "hq_reviews"))

from r174 import feed

from api import GUARD, _guard_events, _same_rule, collect
import run


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = feed.sources("sol_3", ROOT)
        cls.result = collect(cls.docs)

    def test_exact_guard_rows_and_attempts(self):
        finding = self.result["finding"]
        self.assertEqual(finding["guard_rows"], 30)
        self.assertEqual(finding["guard_complete_rows"], 18)
        self.assertEqual(finding["guard_method_modes"], 6)
        self.assertEqual(finding["guard_updated_rows"], 12)
        self.assertEqual(finding["guard_updated_attempt_variants"], 18)
        self.assertEqual(finding["guard_attempts"], 8)

    def test_changed_receipt_is_not_a_changed_trigger(self):
        base = dict(monitoring=["daily"], risk=dict(soft_drawdown=.075))
        self.assertTrue(_same_rule(base, dict(cash_pay_date="fixture-next-day")))
        self.assertFalse(_same_rule(base, dict(risk=dict(soft_drawdown=.08))))
        self.assertFalse(_same_rule(base, dict(monitoring=["weekly"])))

        docs = self.docs.copy()
        path = GUARD + "_gis/protocol.json"
        overlay = json.loads(docs[path])
        overlay["risk_policy"] = "Наступление следующего платежа само выставляет заявку"
        docs[path] = json.dumps(overlay)
        with self.assertRaisesRegex(ValueError, "GUARD_RULE_CHANGED"):
            _guard_events(docs)

    def test_error_and_unchanged_repeats_keep_one_unit(self):
        events = [event for event in self.result["events"] if event["unit"] == "guard.kelly.daily"]
        self.assertEqual([event["status"] for event in events],
                         ["ERROR", "REPEAT", "REPEAT", "REPEAT", "REPEAT"])
        self.assertTrue(all(event["scope"] == "IN" for event in events))
        self.assertTrue(all(event["spec"] == events[0]["spec"] for event in events))
        units = feed.validate(events, self.docs)
        self.assertEqual(set(units), {"guard.kelly.daily"})

    def test_candidates_and_budget_keep_unknown_coverage(self):
        f = self.result["finding"]
        self.assertEqual(f["screened_rounds"], 63)
        self.assertEqual(sum(f[key] for key in ("test_rounds", "fixed_rounds", "local_rounds",
                                               "unclear_rounds")), 63)
        self.assertEqual(f["ambiguous_series"], 4)
        self.assertEqual(f["possible_listed_units"], 23)
        b = feed.budget({"sol_3": self.result["events"]})
        self.assertEqual((b["policies"]["lower"], b["policies"]["listed_upper"]), (6, 29))
        self.assertEqual(b["rules"]["lower"], 3)
        self.assertIsNone(b["policies"]["global_upper"])

    def test_cli_reports_anonymous_failure_without_overwrite(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "new"
            stderr = io.StringIO()
            with (patch.object(run, "_calculate", side_effect=ValueError(tmp + "/private")),
                  redirect_stderr(stderr)):
                self.assertEqual(run.main(tmp, out), 2)
                self.assertEqual(run.main(tmp, out), 2)
            payload = (out / "summary.json").read_text()
            self.assertEqual(json.loads(payload), {"result": {"status": "STOP", "reason": "INPUT_OR_EVIDENCE"}})
            self.assertEqual(json.loads(stderr.getvalue()),
                             {"result": {"status": "STOP", "reason": "OUTPUT_DIRECTORY"}})
            self.assertNotIn(tmp, payload + stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
