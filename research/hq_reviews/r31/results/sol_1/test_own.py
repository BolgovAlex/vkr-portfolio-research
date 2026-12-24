"""Авторские проверки изоляции TEST_ONLY, передачи и округления"""

from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r31.results.sol_1"

from .cases import restamp
from .lots import artificial, relative_bounds
from .own import build
from .samples import Samples, toy_step
from .sources import Inputs, Refusal, digest, encode


ROOT = HERE.parents[4]


class OwnPacket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = Samples(Inputs(ROOT))
        cls.jan = cls.samples.account("4")
        cls.job = toy_step(cls.samples, cls.jan)
        cls.zero = toy_step(cls.samples, cls.samples.other_path(cls.jan))

    def test_own_first_two_dates_without_archive_or_process(self):
        first = toy_step(self.samples, self.samples.account("1"))
        original = Path.read_bytes

        def guarded(path):
            location = path.resolve()
            if location.is_relative_to(ROOT):
                rel = location.relative_to(ROOT).as_posix()
                self.assertNotIn("/pilot/nominal/", rel)
                self.assertNotIn(path.name, {"closes.csv", "fills.csv", "expected_daily.csv"})
            return original(path)

        with (patch.object(Path, "read_bytes", guarded),
              patch.object(subprocess, "Popen", side_effect=AssertionError("запущен процесс"))):
            for job in (first, self.job, self.zero):
                result = build(ROOT, **job)
                self.assertEqual((result["scope"], result["authorization"]), ("TEST_ONLY", "NOT_GRANTED"))
                self.assertTrue(result.keys().isdisjoint({"orders", "packets", "holdings", "submission", "submission_sha256"}))
                self.assertEqual(result["bound_sha256"], result["ledger_sha256"])
                self.assertEqual(result["ledger_sha256"], job["inventory_sha256"])

    def test_equal_snapshots_remain_path_bound(self):
        self.assertEqual(self.job["inventory"], self.zero["inventory"])
        self.assertEqual(self.job["previous"]["snapshot_sha256"], self.zero["previous"]["snapshot_sha256"])
        with self.assertRaisesRegex(Refusal, "предыдущий снимок из другого"):
            build(ROOT, **dict(self.job, previous=self.zero["previous"]))

    def test_altered_account_rejected_even_with_fixed_document(self):
        account = self.jan.account
        changed = replace(account, state=dict(account.state, nav_usd="1"))
        with self.assertRaisesRegex(Refusal, "NAV") as stopped:
            build(ROOT, **dict(self.job, account=changed))
        self.assertEqual(stopped.exception.last_accepted_date, "2020-01-31")

    def test_release_closed_before_cash_arithmetic(self):
        receipt = dict(json.loads(self.job["origin"]), scope="OWN", authorization="GRANTED")
        real = dict(restamp(self.job, receipt), test_only=False)
        module = sys.modules[build.__module__]
        with patch.object(module, "_diagnostics", side_effect=AssertionError("вызвана арифметика без допуска")):
            with self.assertRaisesRegex(Refusal, "NOT_GRANTED"):
                build(ROOT, **real)

    def test_unknown_check_result_preserved(self):
        receipt = json.loads(self.job["origin"])
        receipt["end"] = dict(receipt["end"], status="UNKNOWN", reason="нет проверенного свидетельства")
        with self.assertRaisesRegex(Refusal, "нет проверенного") as stopped:
            build(ROOT, **restamp(self.job, receipt))
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_missing_target_quantity_preserved(self):
        api = self.samples.api
        rows = api.rows(self.job["targets"])
        rows[0].update(rule_status="UNKNOWN", target_shares="")
        targets = api.table(rows, api.TARGETS)
        new_stamp = encode(dict(json.loads(self.job["decision"]), targets_sha256=digest(targets)))
        receipt = dict(json.loads(self.job["origin"]), decision_sha256=digest(new_stamp))
        receipt["end"]["targets_sha256"] = digest(targets)
        changed = dict(self.job, decision=new_stamp, decision_sha256=digest(new_stamp), targets=targets)
        with self.assertRaisesRegex(Refusal, "целое количество не доказано") as stopped:
            build(ROOT, **restamp(changed, receipt))
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_half_share_boundary_is_inclusive(self):
        def probe(lo, hi):
            return relative_bounds(Fraction(lo), Fraction(hi), 1)
        for lo, hi, expected in (("1.49", "1.5", (0, 1, "UNKNOWN")), ("1.5", "1.5", (1, 1, "PASS")),
                                 ("1.49", "1.499", (0, 0, "PASS"))):
            result = probe(lo, hi)
            self.assertEqual((result["extra_lower"], result["extra_upper"], result["status"]), expected)

    def test_artificial_cash_changes_after_floor(self):
        _, rows = artificial(self.samples)
        self.assertEqual(rows[1]["free_after_reserve_usd"], "100.03")
        self.assertEqual(rows[0]["free_after_reserve_usd"], "0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
