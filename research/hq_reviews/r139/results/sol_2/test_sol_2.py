"""Учебные проверки отказа, пустого допуска и границы замораживания"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r139 import feed
from r139.results.sol_2 import run, study
from r139.results.sol_2.api import access


def case(c, e, w, p, *, end=feed.STRICT_END):
    return dict(feed.candidate(c, e, w, p), day="2000-01-02", end=end, ready=True)


class Sol2Tests(unittest.TestCase):
    def test_one_extra_share_breaks_the_frozen_issue_limit(self):
        s = case(("0.099999", 0), 0, ("0.099999", "0.05"), (None, 200))
        self.assertEqual(access(s, "skip"), dict(eligible=False, admitted=False, active=False))
        self.assertEqual(access(s, "lock"), dict(eligible=True, admitted=True, active=True))
        self.assertEqual(s["before"], (None, 0))
        self.assertEqual(s["delta"], (0, 2))
        extra = dict(s, target=(None, 3), delta=(0, 3))
        limits, _ = study.audit(extra)
        self.assertFalse(limits["individual"])
        self.assertEqual(access(extra, "lock"), dict(eligible=True, admitted=False, active=False))

    def test_empty_is_not_active_even_with_the_forced_exit(self):
        s = case((0, 0), "0.2", ("0.05", 0), (None, 10))
        self.assertEqual(access(s, "complete"), dict(eligible=False, admitted=False, active=False))
        self.assertEqual(access(s, "skip"), dict(eligible=True, admitted=True, active=False))
        self.assertEqual(access(s, "skip"), access(s, "lock"))
        row = study.observe(s)
        self.assertEqual(row.coverage["known"], 0)
        self.assertEqual(row.coverage["skipped_new"], 1)

    def test_relaxed_frozen_target_is_only_a_diagnostic(self):
        s = case(("0.04", 0), 0, (0, "0.02"), (None, 20))
        row = study.observe(s)
        self.assertEqual(row.failures, ("frozen",))
        self.assertTrue(row.relaxed_active)
        self.assertFalse(row.gates["lock"]["admitted"])
        self.assertTrue(row.gates["lock"]["eligible"])

    def test_r138_exact_reference_and_stop_on_mismatch(self):
        s = case(("0.063", "0.024", 0), "0.11", ("0.072", "0.038", 0), ("9.93", "27.13", None))
        row = study.observe(s)
        self.assertEqual(row.reference, dict.fromkeys(study.REFERENCE_FIELDS, True))
        with patch("r139.results.sol_2.study.r138_cash", return_value=None):
            unknown = study.observe(s)
        self.assertEqual(run.build([unknown], None)["primary"]["status"], "UNKNOWN")
        original = study.r138_cash

        def altered(u, variant):
            cash = original(u, variant)
            return dict(cash, nav=cash["nav"] + 1)

        with patch("r139.results.sol_2.study.r138_cash", side_effect=altered):
            result = run.build([study.observe(s)], None)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["stop"], "R138_SAFE_MISMATCH")
        self.assertEqual(result["reference"]["different"], 1)

    def test_separate_window_counters(self):
        active = case(("0.09", 0), 0, ("0.09", "0.02"), (None, 100))
        empty = case((0,), 0, ("0.02",), (None,), end="2021-12-31")
        rows = [study.observe(active), study.observe(empty)]
        result = run.build(rows, "CALENDAR_COUNT")
        first = result["primary"]
        self.assertEqual((first["old_dates"], first["additional_active"]), (1, 1))
        late = next(r for r in result["flow"] if (r["window"], r["group"], r["mode"]) == ("LATE", "all", "lock"))
        self.assertEqual((late["dates"], late["empty"], late["active"]), (1, 1, 0))
        self.assertTrue(all(type(v) is int for k, v in late.items() if k not in ("window", "group", "mode")))


if __name__ == "__main__":
    unittest.main()
