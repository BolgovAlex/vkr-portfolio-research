import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r174 import feed
from r174.results.sol_2.api import annual_event, collect, path, read_annual


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = feed.sources("sol_2", Path(__file__).resolve().parents[5])

    def test_both_stops_and_one_completed_study(self):
        collected = collect(self.docs)
        self.assertEqual(set(collected), {"events", "gaps", "finding"})
        finding = collected["finding"]
        self.assertEqual((finding["annual_starts"], finding["annual_stops"],
                          finding["completed_strategies"]), (3, 2, 3))
        self.assertEqual((finding["prefix_rounds"], finding["prefix_replays_or_continuations"],
                          finding["annual_confirmed_path_replays"]), (40, 10, 3))
        self.assertEqual(finding["annual_completed_studies"], 1)

        events = {row["event"]: row for row in collected["events"]}
        self.assertEqual(events["r62-nominal-h"]["status"], "ERROR")
        self.assertEqual(events["r64-nominal-b"]["status"], "REPEAT")
        self.assertIn("команде 14", events["r64-nominal-b"]["why"])
        self.assertFalse(any(key.startswith(("r62-zero-", "r64-zero-")) for key in events))
        for book in ("h", "b", "m"):
            keys = (f"r62-nominal-{book}", f"r64-nominal-{book}",
                    f"r67-nominal-{book}", f"r67-zero-{book}")
            self.assertEqual(len({events[key]["unit"] for key in keys}), 1)

        budget = feed.budget({"sol_2": collected["events"]})
        self.assertEqual((budget["policies"]["lower"], budget["policies"]["listed_upper"]), (3, 4))
        self.assertEqual((budget["rules"]["lower"], budget["rules"]["listed_upper"]), (1, 1))
        self.assertIsNone(budget["policies"]["global_upper"])

    def test_prefix_replay_and_new_tariff_use_different_units(self):
        refs = ["research/stage_close/s01/README.md"]
        spec = {"method": "kelly", "fee_bp": 3, "rule": "monthly"}
        start = annual_event("test-start", "ERROR", refs, "Вымышленный отказ", spec)
        repeat = annual_event("test-repeat", "RUN", refs, "Вымышленный повтор", spec, start)
        changed = annual_event("test-other", "ERROR", refs, "Вымышленный старт при другом тарифе",
                               spec | {"fee_bp": 10}, start)
        self.assertEqual((repeat["unit"], repeat["status"]), (start["unit"], "REPEAT"))
        self.assertNotEqual(changed["unit"], start["unit"])
        self.assertEqual(changed["status"], "ERROR")
        budget = feed.budget({"sol_2": [start, repeat, changed]})
        self.assertEqual(budget["policies"]["lower"], 2)
        self.assertEqual(budget["rules"]["lower"], 1)

    def test_admission_without_matching_start_is_not_run_evidence(self):
        ref = path(64, "year2/ANNUAL_START.json")
        start = json.loads(self.docs[ref])
        start["approval"] = "0" * 64
        docs = self.docs | {ref: json.dumps(start)}
        with self.assertRaises(ValueError):
            read_annual(docs, 64)
