import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from api import REPAIR, S01, _event, _replay, collect, feed
from run import HERE, main


class LedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = feed.sources("sol_1", HERE.parents[4])
        cls.report = collect(cls.docs)

    def test_published_replay_grid_and_rolemapped_budget(self):
        findings = self.report["finding"]
        self.assertEqual(findings["gamma_values"], 3)
        self.assertEqual((findings["s01_original_starts"], findings["s01_original_stops"]), (4, 2))
        self.assertEqual((findings["fee_changed_starts"], findings["fixed_order_revaluations"]), (10, 1))
        self.assertEqual(findings["data_correction_repeats"], 16)
        self.assertEqual((findings["m04_own_trajectories"], findings["m04_forecast_reports"]), (2, 2))
        self.assertEqual(set(self.report), {"events", "finding", "gaps"})
        budget = feed.budget({"sol_1": self.report["events"]})
        self.assertEqual((budget["policies"]["lower"], budget["policies"]["listed_upper"]), (4, 24))
        self.assertIsNone(budget["policies"]["global_upper"])

    def test_same_gamma_different_tariff_separates_units(self):
        trial = dict(method="markowitz", gamma=3, fee_bp=3, rule="monthly")
        repriced = dict(trial, fee_bp=10)
        before = _event("sample_r1", "sample_3", "ERROR", "IN", trial, (S01,), "Вымышленная остановка")
        repair = _event("sample_r2", "sample_3", "REPEAT", "IN", trial, (S01,), "Вымышленное исправление оценки")
        changed = _event("sample_10", "sample_10", "RUN", "IN", repriced, (S01,), "Вымышленное новое решение")
        result = feed.budget({"sol_1": [before, repair, changed]})
        self.assertEqual(result["policies"]["lower"], 2)
        self.assertEqual(result["rules"]["lower"], 1)
        with self.assertRaises(ValueError):
            feed.budget({"sol_1": [before, dict(repair, spec=repriced)]})

    def test_replay_rejects_a_tariff_change_even_at_the_same_gamma(self):
        name = REPAIR + "gamma_3_summary.json"
        modified = dict(self.docs)
        summary = json.loads(modified[name])
        summary["execution_fee_bps"] = 3
        modified[name] = json.dumps(summary)
        with self.assertRaisesRegex(ValueError, "Тождество версии S01"):
            _replay(modified)

    def test_cli_masks_missing_source(self):
        with tempfile.TemporaryDirectory() as parent:
            out = Path(parent) / "new"
            with patch.object(feed, "sources", side_effect=FileNotFoundError("synthetic-token")):
                with self.assertRaises(SystemExit) as exc:
                    main([str(HERE.parents[4]), str(out)])
            self.assertEqual(str(exc.exception), "UNKNOWN - обязательный документ недоступен")
            self.assertFalse(out.exists())
