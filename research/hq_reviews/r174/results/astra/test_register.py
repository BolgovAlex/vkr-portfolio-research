import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r174 import feed
from r174.results.astra import api, run

ROOT = Path(__file__).resolve().parents[5]


class TestRegister(unittest.TestCase):
    result: dict
    events: list[dict]
    budget: dict

    @classmethod
    def setUpClass(cls):
        cls.docs = feed.sources("astra", ROOT)
        cls.result = api.collect(cls.docs)
        cls.events = cls.result["events"]
        cls.budget = feed.budget({"astra": cls.events})

    def test_witness_and_grid(self):
        self.assertEqual(set(self.result), {"events", "finding", "gaps"})
        proven = {r["unit"]: r["spec"] for r in self.events if r["scope"] == "IN"}
        self.assertEqual(len(proven), 11)
        for a, b in combinations(proven.values(), 2):
            self.assertTrue(any(a[k] != b[k] for k in a.keys() & b.keys()))
        self.assertEqual({s["rule"] for s in proven.values()}, {"monthly", "quarterly"})
        for field, counts in [("policies", (11, 31, 13)), ("rules", (2, 21, 4))]:
            b = self.budget[field]
            self.assertEqual((b["lower"], b["listed_upper"], b["at_most_free"]), counts)
            self.assertIsNone(b["global_upper"])
            self.assertEqual(b["status"], "UNKNOWN")
        f = self.result["finding"]
        self.assertEqual(f["s07_planned"], 23 + 6)
        self.assertEqual(f["s07_proven_development_starts"], 0)

    def test_attempts(self):
        cash = [e for e in self.events if e["unit"] == "s09_cash"]
        self.assertEqual([e["status"] for e in cash], ["ERROR", "REPEAT", "REPEAT"])
        self.assertEqual(feed.budget({"astra": cash})["possible_units"], 1)
        f = self.result["finding"]
        self.assertEqual((f["s09_cases_with_outcome"], f["s09_failed_runs"],
                          f["s09_same_runs"], f["s09_checks"]), (11, 1, 1, 2))
        self.assertEqual(f["s09_repeat_cases"], 12)

    def test_new_failure_counts_but_identical_repair_does_not(self):
        def event(unit, name, status, rule):
            return api._event(unit, "IN", status, dict(method="kelly", rule=rule),
                              [api.S01], "Синтетический контроль исправления", "." + name)

        rows = [event("demo", "attempt", "ERROR", "monthly"),
                event("demo", "fix", "REPEAT", "monthly"),
                event("different", "failed", "ERROR", "quarterly")]
        before: dict = feed.budget({"astra": rows[:2]})
        after: dict = feed.budget({"astra": rows})
        self.assertEqual(before["policies"]["lower"], 1)
        self.assertEqual(after["policies"]["lower"], 2)
        rows[1]["spec"]["rule"] = "quarterly"
        with self.assertRaises(ValueError):
            feed.budget({"astra": rows})

    def test_derivatives_do_not_create_starts(self):
        f = self.result["finding"]
        self.assertEqual(f["annual_with_masks"], f["annual_completed"] + f["annual_stopped"])
        self.assertEqual(f["annual_completed"] + f["hp_recoveries"], 36)
        self.assertEqual(f["frozen_books"], 36)
        self.assertEqual(f["fixed_studies"], 8)
        self.assertTrue(all(e["scope"] == "OUT" for e in self.events if e["status"] == "FIXED"))
        self.assertEqual(f["h22_possible"], 6)

    def test_changed_evidence_stops(self):
        docs = self.docs.copy()
        path = api.S09 + "attempts.jsonl"
        entries = [json.loads(line) for line in docs[path].splitlines()]
        entries[3]["same_csvs_as_attempt_2"] = False
        docs[path] = "\n".join(map(json.dumps, entries))
        with self.assertRaises(ValueError):
            api.collect(docs)

    def test_safe_cli(self):
        with TemporaryDirectory() as tmp:
            marker = Path(tmp) / "existing"
            marker.write_text("unchanged", encoding="utf-8")
            for args in ([ROOT, tmp], [tmp, marker], []):
                stream = io.StringIO()
                with redirect_stderr(stream), redirect_stdout(stream):
                    self.assertEqual(run.cli(args), 1)
                self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertEqual(marker.read_text(encoding="utf-8"), "unchanged")
