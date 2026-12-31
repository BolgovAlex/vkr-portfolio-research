import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r131.results.sol_1 import api, run


class FakeFeed:
    DAYS = ("1996-12-31", "1997-01-31", "1997-02-28")
    CALENDAR = (*DAYS, "1997-03-31")

    def __init__(self):
        self.history_calls = []
        self.scenario_calls = []
        self.matrix = np.tile(np.linspace(0.06, 0.02, 8), (2, 1))

    def jobs(self, root):
        for index, (day, end) in enumerate(zip(self.DAYS, self.CALENDAR[1:], strict=True)):
            yield {"day": day, "end": end, "ready": index != 1, "keys": tuple(range(8))}

    def historical(self, job):
        self.history_calls.append(job["day"])
        return object()

    def scenarios(self, job, nodes):
        self.scenario_calls.append(job["day"])
        return self.matrix


class StudyTests(unittest.TestCase):
    def test_one_matrix_per_date_failure_independent_of_other_fits(self):
        source = FakeFeed()
        calls = []

        def observe(matrix, c, e, criterion):
            self.assertIs(matrix, source.matrix)
            self.assertEqual(c, (0.0,) * 8)
            self.assertEqual(e, 0.0)
            calls.append(criterion)
            if len(calls) == 1:
                raise api.SolveError("EXAMPLE_STOP", gap=0.01)
            return solve(matrix, c, e, criterion)

        solve = api.solve
        with patch.object(api, "solve", side_effect=observe):
            months = run.study(Path("."), source)
        self.assertEqual(calls, ["LOG", "MV", "LOG", "MV"])
        self.assertEqual(source.history_calls, [source.DAYS[0], source.DAYS[2]])
        self.assertEqual(source.history_calls, source.scenario_calls)
        self.assertEqual([(row.h.status, row.m.status) for row in months], [
            ("STOP", "OK"), ("UNKNOWN", "UNKNOWN"), ("OK", "OK"),
        ])
        self.assertEqual(months[0].h.diagnostics["gap"], 0.01)
        self.assertEqual(run.summarize(months)["stats"]["paired"]["ok"], 1)

    def test_budget_is_checked_before_matrix_read(self):
        source = FakeFeed()
        with patch.object(run, "MAX_READY", 1), patch.object(run, "MAX_SOLVES", 2):
            months = run.study(Path("."), source)
        self.assertEqual(source.scenario_calls, [source.DAYS[0]])
        self.assertEqual(months[-1].h.reason, "SOLVE_BUDGET")
        self.assertEqual(months[-1].m.reason, "SOLVE_BUDGET")
        self.assertFalse(months[-1].m.attempted)

    def test_truncated_job_feed_stops_at_date(self):
        source = FakeFeed()
        first = next(source.jobs(Path(".")))
        with patch.object(source, "jobs", return_value=iter([first])):
            months = run.study(Path("."), source)
        self.assertEqual(months[1].h.status, "STOP")
        self.assertEqual(months[1].day, source.DAYS[1])
        self.assertEqual(months[2].m.reason, "AFTER_JOBS_STOP")
        self.assertEqual(source.scenario_calls, [source.DAYS[0]])

    def test_output_has_no_per_issue_metrics(self):
        source = FakeFeed()
        months = run.study(Path("."), source)
        with tempfile.TemporaryDirectory() as working:
            report = Path(working) / "new"
            run.write_results(months, report)
            with (report / "months.csv").open(newline="", encoding="utf-8") as tab:
                rows = list(csv.DictReader(tab))
            self.assertEqual(len(rows), len(source.DAYS))
            self.assertEqual(rows[1]["material_support"], "UNKNOWN")
            self.assertNotIn("weights", rows[0])
            self.assertNotIn("objective", rows[0])
            self.assertNotIn("gap", rows[0])
            self.assertNotIn("hhi", rows[0])
            self.assertEqual(set(path.name for path in report.iterdir()), {"months.csv", "section.md", "summary.json"})
            summary = json.loads((report / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["stats"]["paired"]["ok"], 2)
            self.assertIsNone(summary["stats"]["paired"]["mean_weight_l1"])
            self.assertNotIn("mean_weight_l1", summary["periods"]["1997–2005"]["paired"])

    def test_material_direction_and_undefined_concentration(self):
        self.assertEqual(run.direction(7, 5, 2), "H")
        self.assertEqual(run.direction(7, 8, 2), "NO")
        self.assertEqual(run.direction(6, 8, 2), "M")
        self.assertEqual(run.direction(None, 0.25, 0.05), "UNKNOWN")
        self.assertIsNone(run.stock_stats((0.0,), 0.0)["hhi"])
        self.assertEqual(run.stock_stats((0.0, 3e-15), 0.0)["support"], 1)


if __name__ == "__main__":
    unittest.main()
