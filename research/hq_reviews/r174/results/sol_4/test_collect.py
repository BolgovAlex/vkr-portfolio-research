from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "research/hq_reviews"))
from r174 import feed
from api import _decision_effect, collect
from run import main


class InventoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = feed.sources("sol_4", ROOT)

    def test_confirmed_paths_are_distinct_from_repricing_and_continuations(self):
        result = collect(self.docs)
        self.assertEqual(set(result), {"events", "gaps", "finding"})
        finding = result["finding"]
        keys = (
            "base_paths", "rank_limit_new_paths", "managed_continuations", "managed_book_continuations",
            "managed_solve_calls", "fixed_missing_vectors", "fixed_cost_settings", "fixed_joint_settings",
            "fixed_changes_from_control", "late_protocols", "late_needing_clarification",
        )
        self.assertEqual([finding[k] for k in keys], [4, 3, 3, 12, 261, 243, 8, 250, 249, 40, 0])
        events = result["events"]
        feedback = [event for event in events if event["event"].startswith("r132_feedback_")]
        self.assertEqual(len(feedback), 12)
        self.assertEqual({e["unit"] for e in feedback}, {"r131_h", "r131_b", "r131_m", "r131_e"})
        self.assertEqual({e["status"] for e in feedback}, {"REPEAT"})
        budget = feed.budget({"sol_4": events})
        self.assertEqual((budget["policies"]["lower"], budget["policies"]["listed_upper"]), (0, 7))
        self.assertEqual(budget["rules"]["listed_upper"], 1)
        self.assertIsNone(budget["policies"]["global_upper"])
        self.assertIsNone(budget["rules"]["global_upper"])

    def test_changed_prices_alone_and_redecisions_follow_different_paths(self):
        fixed = "При других ценах расчет сохраняет целевую долю из исходного опыта"
        updated = "При других ценах заново определять все цели из собственного состояния"
        self.assertEqual(_decision_effect(fixed), "FIXED")
        self.assertEqual(_decision_effect(updated), "REDECIDE")
        docs = dict(self.docs)
        key = "research/hq_reviews/r132/PLAN.md"
        docs[key] = docs[key].replace("Не меняя y", "Заново определять цели", 1)
        with self.assertRaises(ValueError):
            collect(docs)

    def test_plan_without_accepted_artifact_keeps_uncertainty(self):
        docs = dict(self.docs)
        key = "research/hq_reviews/r167/acceptance/experiment.json"
        card = json.loads(docs[key])
        docs[key] = json.dumps({**card, "outputs": []})
        result = collect(docs)
        self.assertEqual(result["finding"]["late_needing_clarification"], 1)
        r167 = next(e for e in result["events"] if e["event"] == "r167_protocol")
        self.assertEqual((r167["status"], r167["scope"]), ("UNKNOWN", "MAYBE"))
        self.assertTrue(any(gap.startswith("R167") for gap in result["gaps"]))

    def test_cli_sanitizes_errors_and_preserves_a_previous_output(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            out = root / "new"
            stdout = StringIO()
            with patch.object(feed, "sources", side_effect=OSError("private-marker")):
                with redirect_stdout(stdout):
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
