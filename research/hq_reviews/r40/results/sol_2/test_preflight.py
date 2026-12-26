"""Авторские проверки допуска уведомлений, исходных позиций и границы расчета"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r40.results.sol_2 import run


class PreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = run.inputs.ROOT
        run.verify_inputs(cls.root)
        cls.notices = run.build_notices(cls.root)

    def test_strict_preserves_stop_and_known_reserves(self):
        rows = run.preflight(self.root, self.notices, "STRICT")
        self.assertEqual([row["model"] for row in rows], ["H", "B", "M"])
        self.assertEqual([row["nonzero"] for row in rows], [13, 14, 14])
        self.assertEqual([row["reserve_usd"] for row in rows], ["40147.790725", "53560.833431", "40154.312681"])
        self.assertEqual([row["unused_usd"] for row in rows], ["437.621622", "414.642587", "386.151924"])
        for row in rows:
            self.assertEqual(tuple(row), run.READINESS_FIELDS)
            self.assertEqual((row["status"], row["delta_today_usd"], row["delta_next_usd"], row["submission"]),
                             ("STOP", "UNKNOWN", "UNKNOWN", "STOP"))

    def test_conditional_deltas_match_r39_and_never_change_reserve_or_unused(self):
        strict = run.preflight(self.root, self.notices, "STRICT")
        for mode, next_deltas in (("KEEP", ["0", "0", "0"]), ("PLAN_CLOSE", ["68.25", "0", "64.35"])):
            with self.subTest(mode=mode):
                rows = run.preflight(self.root, self.notices, mode)
                self.assertEqual([row["delta_next_usd"] for row in rows], next_deltas)
                for before, after in zip(strict, rows, strict=True):
                    self.assertEqual((after["status"], after["delta_today_usd"], after["submission"]),
                                     ("CONDITIONAL", "0", "STOP"))
                    for key in ("model", "nonzero", "reserve_usd", "unused_usd"):
                        self.assertEqual(before[key], after[key])

    def test_duplicate_delivery_refuses_entire_batch_before_reserve(self):
        notices = [*self.notices, dict(self.notices[1])]
        with patch.object(run, "_reserve") as reserve:
            with self.assertRaisesRegex(run.bridge.Refusal, "duplicate_or_empty_key: notices"):
                run.preflight(self.root, notices, "PLAN_CLOSE")
            reserve.assert_not_called()

    def test_absence_of_zero_b_claim_refuses_entire_batch(self):
        self.assertEqual(self.notices[1]["claim_usd"], "0")
        with patch.object(run, "_reserve") as reserve:
            with self.assertRaisesRegex(run.bridge.Refusal, "notice_coverage"):
                run.preflight(self.root, [row for row in self.notices if row["model"] != "B"], "KEEP")
            reserve.assert_not_called()

    def test_notice_from_another_version_or_book_is_refused(self):
        for field in ("account_sha256", "queue_sha256"):
            with self.subTest(field=field):
                changed = [*self.notices[:2], self.notices[2] | {field: self.notices[0][field]}]
                with patch.object(run, "_reserve") as reserve:
                    with self.assertRaisesRegex(run.bridge.Refusal, f"notice_{field}: M"):
                        run.preflight(self.root, changed, "PLAN_CLOSE")
                    reserve.assert_not_called()

    def test_corrupted_snapshot_bytes_and_internal_hash_are_refused(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            src = run.inputs.R34 / "H.account.json"
            for rel in (run.NEXT, src):
                path = folder / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((self.root / rel).read_bytes())
            altered = folder / src
            altered.write_bytes(altered.read_bytes() + b"\n")
            with self.assertRaisesRegex(run.bridge.Refusal, "input_hash: .*H.account.json"):
                run.preflight(folder, self.notices, "PLAN_CLOSE")
        reference = run._next(self.root)["H",] | {"snapshot_sha256": "0" * 64}
        with self.assertRaisesRegex(run.ledger.LedgerError, "snapshot_hash_mismatch"):
            run._snapshot(self.root, reference)

    def test_wrong_amount_right_key_dates_and_actual_status_fail_before_reserve(self):
        invalid = {
            "claim_usd": ("0", "schedule_amount_mismatch"),
            "security_id": ("CUSIP.25746U109", "schedule_right_key"),
            "origin": ("2020-02-07", "schedule_right_key"),
            "planned_date": ("2020-03-02", "schedule_dates"),
            "session": ("2020-03-03", "schedule_dates"),
            "actual_credit": ("PAID", "schedule_actual_status"),
            "actual_available": ("YES", "schedule_actual_status"),
        }
        for field, (wrong, reason) in invalid.items():
            with self.subTest(field=field):
                changed = [*self.notices[:2], self.notices[2] | {field: wrong}]
                with patch.object(run, "_reserve") as reserve:
                    with self.assertRaisesRegex(run.bridge.Refusal, reason):
                        run.preflight(self.root, changed, "PLAN_CLOSE")
                    reserve.assert_not_called()

    def test_missing_field_or_unknown_claim_does_not_create_zero(self):
        no_queue = dict(self.notices[1])
        del no_queue["queue_sha256"]
        with self.assertRaisesRegex(run.bridge.Refusal, "notice_fields"):
            run.preflight(self.root, [self.notices[0], no_queue, self.notices[2]], "KEEP")
        not_known = self.notices[1] | {"claim_usd": "UNKNOWN"}
        with self.assertRaisesRegex(run.bridge.Refusal, "claim_amount_unknown") as error:
            run.preflight(self.root, [self.notices[0], not_known, self.notices[2]], "KEEP")
        self.assertEqual(error.exception.status, "UNKNOWN")

    def test_notice_order_and_repeated_read_only_run_are_stable(self):
        original = run.preflight(self.root, self.notices, "PLAN_CLOSE")
        self.assertEqual(run.preflight(self.root, list(reversed(self.notices)), "PLAN_CLOSE"), original)
        self.assertEqual(run.preflight(self.root, self.notices, "PLAN_CLOSE"), original)

    def test_position_and_decision_join_is_keyed_and_rejects_repeated_rows(self):
        bound = run._bind(self.root, self.notices)["H"]
        before = [r for r in run._rows(self.root, run.BEFORE) if (r["model"], r["case"]) == ("H", "BEFORE")]
        changes = [r for r in run._rows(self.root, run.DECISION) if r["model"] == "H"]
        saved = json.loads(run._read(self.root, run.DIAGNOSTICS))
        report = saved["reports"]["H"]
        diagnostic = saved["diagnostics"]["H"]
        fe = [r for r in run._rows(self.root, run.FE) if r["model"] == "H"]
        first = run._reserve(bound, before, changes, diagnostic, report, fe)
        permuted = diagnostic | {"rows": list(reversed(diagnostic["rows"]))}
        second = run._reserve(bound, list(reversed(before)), list(reversed(changes)), permuted, report, fe)
        self.assertEqual(first, second)
        with self.assertRaisesRegex(run.bridge.Refusal, "duplicate_or_empty_key: decision"):
            run._reserve(bound, before, [*changes[:-1], dict(changes[0])], diagnostic, report, fe)
        with self.assertRaisesRegex(run.bridge.Refusal, "package_coverage: H"):
            run._reserve(bound, before[1:], changes, diagnostic, report, fe)

    def test_boundary_hashes_and_input_files_are_stable(self):
        files = [self.root / run.inputs.R34 / f"{m}.{kind}.json" for m in run.MODELS for kind in ("account", "queue")]
        files.extend(self.root / path for path in (run.NEXT, run.BEFORE, run.DECISION, run.DIAGNOSTICS, run.FE))
        original = {path: path.read_bytes() for path in files}
        candidate = [dict(row) for row in self.notices]
        prepared = run._prepare(self.root, candidate)
        self.assertEqual([r["rows"] for r in prepared.boundary], [20, 19, 20])
        for row, notice in zip(prepared.boundary, candidate, strict=True):
            self.assertEqual((row["account_sha256"], row["queue_sha256"]),
                             (notice["account_sha256"], notice["queue_sha256"]))
            self.assertEqual((row["transition"], row["actual_credit"], row["actual_available"]),
                             ("STOP", "UNKNOWN", "UNKNOWN"))
            self.assertTrue(run._sha(row["verified_inputs_sha256"]))
        for mode in run.bridge.MODES:
            run._readiness(self.root, prepared, mode)
        self.assertEqual(candidate, self.notices)
        self.assertEqual({path: path.read_bytes() for path in files}, original)


if __name__ == "__main__":
    unittest.main()
