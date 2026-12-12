"""Проверка изоляции J2 на искусственной ленте с отдельным хранителем."""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D
from decimal import localcontext
from importlib import import_module
from pathlib import Path
from shutil import copytree
from subprocess import run as command
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from .. import handoff as a2_handoff
from .. import planning
from .. import run as a2_run
from ..selection import Buy, Forecast
from . import handoff, review, run
from .selection import PARTIAL_VERSION
from .traversal import SearchLimits

IDENTITY = {
    "schema": handoff.SCHEMA,
    "commit": "a" * 40,
    "sha256": {"j2/selection.py": "b" * 64},
    "imports": {},
}
EARLY = [str(a2_run.FIRST), str(a2_run.SECOND)]


class SyntheticHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory(prefix="p37-c2-handoff-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.frozen = cls.root / "frozen"
        cls.receipt = cls.root / "external-review.json"
        with (
            patch.object(handoff, "code_identity", return_value=IDENTITY),
            patch.object(handoff, "check_inputs"),
        ):
            result = run.execute(cls.frozen)
            if result["status"] != handoff.AWAITING_REVIEW:
                raise AssertionError(
                    f"Искусственная заморозка не завершена: {result['status']}"
                )
            with patch.object(
                a2_run,
                "archive_feed",
                side_effect=AssertionError("Ревью запросило ленту"),
            ):
                approval = review.reproduce_synthetic(cls.frozen, IDENTITY)
        cls.receipt.write_bytes(handoff.payload(approval))

    def setUp(self):
        temp = TemporaryDirectory(prefix="test-", dir=self.root)
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)
        self.enterContext(patch.object(handoff, "code_identity", return_value=IDENTITY))
        self.enterContext(patch.object(handoff, "check_inputs"))

    def paths(self, frozen=None, receipt=None):
        return (frozen or self.frozen, receipt or self.receipt)

    def rejected(self, label, *, frozen=None, receipt=None, altered=False, dates=None):
        out = self.scratch / label
        with self.assertRaises(
            (ValueError, KeyError, MemoryError, OSError, RuntimeError)
        ):
            run.execute(out, reviewed=self.paths(frozen, receipt), altered=altered)
        requested = handoff.read_json(out / "error.json")["requested_tape"]
        self.assertNotIn(str(a2_run.TERMINAL), requested)
        if dates is not None:
            self.assertEqual(requested, dates)

    def mutate(self, tag, name):
        changed = self.scratch / tag
        copytree(self.frozen, changed)
        path = changed / name
        path.write_bytes(path.read_bytes() + b"\n")
        return changed

    def test_external_recount_then_one_late_request_with_bytewise_repeat(self):
        bound = handoff.require_review(self.frozen, self.receipt, IDENTITY)
        self.assertEqual(set(bound["files_sha256"]), set(handoff.FILES))
        self.assertEqual(set(bound["order_sha256_by_role"]), {"J", "M", "S", "F"})
        self.assertEqual(
            bound["candidate_sha256"], handoff.checksum(self.frozen / handoff.JOURNAL)
        )
        self.assertEqual(
            handoff.read_json(self.frozen / "result.json")["requested_tape"], EARLY
        )
        out = self.scratch / "resume"
        result = run.execute(out, reviewed=self.paths())
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["requested_tape"], [*EARLY, str(a2_run.TERMINAL)])
        for name in (*handoff.FILES, handoff.JOURNAL):
            self.assertEqual(
                (self.frozen / name).read_bytes(), (out / name).read_bytes(), name
            )

    def test_first_p23_request_and_common_book_match_unmodified_a2(self):
        target = self.scratch / "a2"
        target.mkdir()
        a2_handoff.start_attempt(target, IDENTITY, "freeze")
        with (
            localcontext() as money,
            threadpool_limits(limits=1),
            run.synthetic_dependencies(),
            a2_run.archive_feed(run.synthetic_archive) as read,
        ):
            money.prec = 40
            a2_run.run_stages(read, target, IDENTITY)
        for name in ("first-decision.json", "common-book.json"):
            self.assertEqual(
                (self.frozen / name).read_bytes(), (target / name).read_bytes(), name
            )

    def test_no_late_read_for_stale_missing_foreign_or_invalid_receipts(self):
        bound = handoff.sealed(self.frozen, IDENTITY)
        cases = {
            "missing": None,
            "empty": b"",
            "invalid": b"{}",
            "old_a2_format": handoff.payload(a2_handoff.review_receipt(bound)),
            "stale_attempt": handoff.payload(
                handoff.review_receipt({**bound, "attempt_id": "0" * 32})
            ),
        }
        for label, content in cases.items():
            with self.subTest(case=label):
                path = self.scratch / f"{label}.json"
                if content is not None:
                    path.write_bytes(content)
                self.rejected(label, receipt=path, dates=[])

    def test_no_late_read_for_each_modified_file(self):
        for name in (*handoff.FILES, "attempt.json", "result.json", handoff.JOURNAL):
            with self.subTest(file=name):
                changed = self.mutate("modified-" + name, name)
                self.rejected("resume-" + name, frozen=changed, dates=[])

    def test_recomputed_inner_digests_cannot_replace_external_receipt(self):
        name = "first-decision.json"
        changed = self.mutate("rehashed", name)
        path = changed / "result.json"
        result = handoff.read_json(path)
        updated = handoff.checksum(changed / name)
        result["first_decision_sha256"] = updated
        result["handoff"]["files_sha256"][name] = updated
        path.write_bytes(handoff.payload(result))
        self.rejected("inner-digests-only", frozen=changed, dates=[])

        # Даже согласованную подмену отсекает побайтный повтор до поздней выдачи
        claimed = self.scratch / "rehashed-external.json"
        claimed.write_bytes(
            handoff.payload(handoff.review_receipt(handoff.sealed(changed, IDENTITY)))
        )
        self.rejected(
            "inner-and-outer-digests", frozen=changed, receipt=claimed, dates=EARLY
        )

    def test_module_substitution_before_or_during_resume_never_reads_late(self):
        changed = deepcopy(IDENTITY)
        changed["sha256"]["j2/selection.py"] = "0" * 64
        with patch.object(handoff, "code_identity", return_value=changed):
            self.rejected("module-before-resume", dates=[])
        with patch.object(handoff, "code_identity", side_effect=(IDENTITY, changed)):
            self.rejected("module-during-resume", dates=EARLY)

    def test_changed_early_tape_never_reads_late(self):
        self.rejected("different-prefix", altered=True, dates=EARLY)

    def blocked(self, label, status, reason, *, limits=None):
        out = self.scratch / label
        result = run.execute(out, reviewed=self.paths(), limits=limits)
        self.assertEqual(result["status"], "blocked_selection")
        self.assertEqual(result["blocker"], reason)
        self.assertEqual(result["requested_tape"], EARLY)
        self.assertEqual(result["second"]["selection"]["status"], status)
        self.assertNotIn("handoff", result)
        self.assertTrue((out / "candidates.partial.jsonl").exists())
        with self.assertRaisesRegex(ValueError, "Нет полной заморозки"):
            handoff.sealed(out, IDENTITY)

    def test_j2_work_and_vector_limits_never_allow_partial_selection(self):
        cases = {
            "j2_work_limit": SearchLimits(work=1),
            "j2_vector_limit": SearchLimits(vectors=0),
        }
        for reason, limits in cases.items():
            with self.subTest(reason=reason):
                self.blocked(reason, "incomplete", reason, limits=limits)

    def test_partial_journal_preserves_four_checked_rows_without_approval(self):
        buys = tuple(Buy(str(i), 1, D("0.01"), i, 26, 25) for i in (0, 1))
        forecast = Forecast((1.0, 1.0), (0.0, 0.0), (0.0, 0.0))

        def decision(*_args):
            _, receipt = planning.select(buys, D(0), np.eye(2), forecast, forecast)
            return None, {"selection": receipt}

        with patch.object(a2_run, "second_decision", decision):
            self.blocked(
                "four",
                "incomplete",
                "j2_vector_limit",
                limits=SearchLimits(work=119, vectors=4),
            )
        out = self.scratch / "four"
        journal = out / "candidates.partial.jsonl"
        selection = handoff.read_json(out / "second-decision.json")["selection"]
        self.assertEqual(selection["partial_sha256"], handoff.checksum(journal))
        self.assertIsNone(selection["canonical_sha256"])
        header, *rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        self.assertEqual(header, [PARTIAL_VERSION, ["0", "1"]])
        self.assertEqual(
            rows,
            [
                [49, "0.490147", [24, 25], False, None, "cash_rejected"],
                [50, "0.50015", [24, 26], False, None, "cash_rejected"],
                [49, "0.490147", [25, 24], False, None, "cash_rejected"],
                [50, "0.50015", [25, 25], False, None, "cash_rejected"],
            ],
        )

    def test_resource_error_before_reviewed_boundary_saves_failure(self):
        with patch.object(
            a2_run, "second_decision", side_effect=MemoryError("synthetic")
        ):
            self.rejected("memory-error", dates=EARLY)
        error = handoff.read_json(self.scratch / "memory-error" / "error.json")
        self.assertEqual(error["type"], "MemoryError")

    def test_zero_budget_and_policy_fallback_do_not_create_j2_freeze(self):
        original = a2_run.standard

        def standard(*args, first):
            native, reference = original(*args, first=first)
            if first:
                return native, reference
            audit = {**reference.audit, "policy_reason": status}
            if status == "zero_budget":
                orders = tuple(row for row in reference.orders if row[1] < 0)
                return native, replace(reference, orders=orders, audit=audit)
            audit["policy_status"] = "untested_synthetic_policy"
            return native, replace(reference, audit=audit)

        for status in ("zero_budget", "reference_fallback"):
            with (
                self.subTest(status=status),
                patch.object(a2_run, "standard", standard),
            ):
                self.blocked(status, status, status)

    def test_reference_unfunded_status_never_creates_j2_freeze(self):
        original = a2_run.second_decision

        def decision(*args):
            reference, submission = original(*args)
            submission["selection"].update(
                status="reference_unfunded", reason="reference_reserve_exceeds_cash"
            )
            return reference, submission

        with patch.object(a2_run, "second_decision", decision):
            self.blocked(
                "unfunded", "reference_unfunded", "reference_reserve_exceeds_cash"
            )

    def test_archive_modes_are_closed_without_starting_keeper(self):
        args = (
            (run, ["run", "--run-archive", "--out", str(self.scratch / "would-run")]),
            (
                review,
                [
                    "review",
                    "--frozen",
                    str(self.frozen),
                    "--out",
                    str(self.scratch / "would-review"),
                ],
            ),
        )
        with patch.object(
            a2_run, "archive_feed", side_effect=AssertionError("Открылся хранитель")
        ):
            for module, argv in args:
                with self.subTest(module=module.__name__):
                    with (
                        patch.object(sys, "argv", argv),
                        redirect_stderr(io.StringIO()),
                        self.assertRaises(SystemExit) as caught,
                    ):
                        module.main()
                    self.assertEqual(caught.exception.code, 2)


class CodeBinding(unittest.TestCase):
    def test_changed_or_untracked_new_module_rejected_by_real_git_identity(self):
        with TemporaryDirectory(prefix="p37-c2-code-binding-") as directory:
            repo = Path(directory)
            area = repo / "stage"
            (area / "j2").mkdir(parents=True)
            module = area / "j2" / "selection.py"
            module.write_text("value = 1\n")
            for args in (
                ["init", "-q"],
                ["add", "stage/j2/selection.py"],
                [
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@localhost",
                    "commit",
                    "-qm",
                    "code",
                ],
            ):
                command(["git", "-C", directory, *args], check=True)
            _, hashes = handoff._tracked_sources(repo, area, ("j2/selection.py",))
            self.assertEqual(hashes["j2/selection.py"], handoff.checksum(module))
            (area / "j2" / "traversal.py").write_text("value = 1\n")
            with self.assertRaisesRegex(ValueError, "отсутствует в HEAD"):
                handoff._tracked_sources(repo, area, ("j2/traversal.py",))
            module.write_text("value = 2\n")
            with self.assertRaisesRegex(
                ValueError, "чистая отслеживаемая рабочая копия"
            ):
                handoff._tracked_sources(repo, area, ("j2/selection.py",))

    def test_substituted_import_rejected_even_with_clean_head_identity(self):
        hashes = {name: handoff.PINS.get(name, "f" * 64) for name in handoff.CODE_FILES}

        def substituted(name):
            if name.endswith(suffix):
                return SimpleNamespace(__file__="/substituted/selection.py")
            return import_module(name)

        for suffix in (".j2.selection", ".marked_budget_frontier.search"):
            with (
                self.subTest(imported=suffix),
                patch.object(
                    handoff,
                    "_tracked_sources",
                    return_value=(IDENTITY["commit"], hashes),
                ),
                patch.object(handoff, "import_module", side_effect=substituted),
                self.assertRaisesRegex(ValueError, "путь импорта J2"),
            ):
                handoff.code_identity()


if __name__ == "__main__":
    unittest.main()
