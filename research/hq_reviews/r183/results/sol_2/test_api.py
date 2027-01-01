from copy import deepcopy
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r183 import feed


class YearTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = feed.cases()
        cls.report = api.study()

    def test_calendar_training_and_coverage(self):
        result = self.report
        self.assertEqual([r["year"] for r in result["years"]], list(range(1997, 2022)))
        self.assertTrue(all(r["months"] == 12 and r["whole_account"] == "STOP" for r in result["years"]))
        self.assertEqual(result["training_eligible_signals"], 264)
        self.assertEqual(result["totals"], {
            "months": 300, "ready": 235, "cash_decisions": 65, "strict_in": 271,
            "strict_out": 270, "strict_active": 205, "dependent_closes": 30,
            "covered": 137, "priced_transfer": 12, "clear_entries": 11,
        })
        self.assertEqual(result["full_choice"]["longest"], {"start": 2007, "finish": 2021, "years": 15})
        self.assertEqual(result["full_strict_choice"]["longest"], {"start": 2007, "finish": 2018, "years": 12})

    def test_2019_closing_year_and_phase_boundary(self):
        rows = [r for r in self.rows if r["after"]["end"].startswith("2019-")]
        r = api.year(rows)
        self.assertEqual((r["year"], r["strict_in"], r["strict_out"], r["dependent_closes"]), (2019, 7, 6, 6))
        self.assertEqual(r["first"]["signal"]["day"], "2018-12-31")
        self.assertTrue(r["first"]["after"]["strict_out"])
        self.assertFalse(r["last"]["signal"]["strict_in"])
        self.assertEqual(r["last"]["after"]["end"], "2019-12-31")
        self.assertEqual(r["phase_boundary"], {
            "status": "FIRST_DEPENDENT",
            "first_dependent": {"day": "2019-06-28", "end": "2019-07-31"},
        })

    def test_interval_exits_are_from_outcomes(self):
        rows = deepcopy(self.rows[:12])
        r = api.year(rows)
        self.assertEqual(r["first"]["after"]["exits"], 5)
        self.assertEqual(r["index_outcomes"]["exits"], 29)
        self.assertEqual(r["index_outcomes"]["exits"], sum(x["after"]["exits"] for x in rows))
        rows[0]["signal"]["exited"] += 1
        self.assertEqual(api.year(rows), r)

    def test_zero_coverage_is_distinct_from_zero_successes(self):
        early = self.report["years"][0]
        partial = self.report["years"][2010 - 1997]
        self.assertEqual(early["entries"]["clear_entries_share"], {
            "count": 0, "denominator": 0, "pct": None, "status": "NO_DENOMINATOR",
        })
        self.assertEqual(partial["entries"]["clear_entries_share"], {
            "count": 0, "denominator": 5, "pct": "0.000000", "status": "COUNTED",
        })
        self.assertEqual(partial["entries"]["uncovered"], 7)
        self.assertEqual(partial["entries"]["no_full_price"], 5)

    def test_missing_closing_duplicate_and_wrong_year_stop(self):
        rows = self.rows[:12]
        wrong = deepcopy(rows)
        wrong[0]["after"]["end"] = "1998-01-30"
        unlinked = deepcopy(rows)
        unlinked[1]["signal"]["day"] = "1997-01-30"
        missing = rows[:5] + rows[6:]
        duplicate = rows[:5] + rows[6:7] + rows[6:]
        for records in (wrong, unlinked, missing, duplicate):
            with self.assertRaises(ValueError):
                api.year(records)
