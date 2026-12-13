"""Проверки комплектности и повторной сверки у двух точек входа."""

import sys
import unittest
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .. import review as a2_review
from .. import run as a2_run
from ..h2 import run as h2
from . import handoff, review, run
from .test_handoff import IDENTITY


def invoke(module, *args):
    with patch.object(sys, "argv", [module.__name__, *map(str, args)]):
        module.main()


class OfflineFreezeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = TemporaryDirectory(prefix="p37-c21-offline-")
        cls.addClassCleanup(root.cleanup)
        cls.root = Path(root.name)
        cls.frozen = cls.root / "freeze"
        cls.proof = cls.root / "review.json"
        with (
            patch.object(handoff, "code_identity", return_value=IDENTITY),
            patch.object(handoff, "check_inputs"),
        ):
            result = run.execute(cls.frozen)
            if result["status"] != handoff.AWAITING_REVIEW:
                raise AssertionError("Искусственная заморозка не завершена")
            receipt = review.reproduce_synthetic(cls.frozen, IDENTITY)
        cls.proof.write_bytes(handoff.payload(receipt))
        cls.attempt = receipt["binding"]["attempt_id"]

    def setUp(self):
        root = TemporaryDirectory(dir=self.root)
        self.addCleanup(root.cleanup)
        self.scratch = Path(root.name)
        self.enterContext(patch.object(handoff, "code_identity", return_value=IDENTITY))
        self.enterContext(patch.object(handoff, "check_inputs"))
        self.enterContext(patch.object(h2.reproduce, "check_inputs"))
        self.enterContext(
            patch.object(
                h2,
                "code_identity",
                return_value={"j2": IDENTITY, "h2_files_sha256": {}},
            )
        )
        for name in ("archive_feed", "prepare_archive"):
            sentinel = self.enterContext(
                patch.object(a2_run, name, side_effect=AssertionError("Доступ к ленте"))
            )
            self.addCleanup(sentinel.assert_not_called)

    def invoke_h2(
        self, out, *, mode="--synthetic", frozen=None, proof=None, attempt=None
    ):
        invoke(
            h2,
            mode,
            "--frozen",
            frozen or self.frozen,
            "--j2-review",
            proof or self.proof,
            "--attempt-id",
            attempt or self.attempt,
            "--out",
            out,
        )

    def test_missing_journal_blocks_both_before_signal(self):
        frozen = self.scratch / "incomplete"
        copytree(self.frozen, frozen)
        (frozen / handoff.JOURNAL).unlink()
        review_out, h2_out = self.scratch / "no-review.json", self.scratch / "no-h2"
        with patch.object(
            a2_review, "load_signal", side_effect=AssertionError("Непроверенный сигнал")
        ) as load:
            with self.assertRaises((OSError, ValueError)) as error:
                invoke(review, "--synthetic", "--frozen", frozen, "--out", review_out)
            self.assertIn(handoff.JOURNAL, str(error.exception))
            with self.assertRaises((OSError, ValueError)) as error:
                self.invoke_h2(h2_out, frozen=frozen)
            self.assertIn(handoff.JOURNAL, str(error.exception))
        load.assert_not_called()
        self.assertFalse(review_out.exists())
        self.assertFalse(h2_out.exists())

    def test_archive_rejects_synthetic_and_h2_rejects_foreign_attempt(self):
        review_out, h2_out = self.scratch / "no-review.json", self.scratch / "no-h2"
        with patch.object(
            a2_review, "load_signal", side_effect=AssertionError("Непроверенный сигнал")
        ) as load:
            with self.assertRaisesRegex(ValueError, "происхождение"):
                invoke(
                    review, "--archive", "--frozen", self.frozen, "--out", review_out
                )
            with self.assertRaisesRegex(ValueError, "происхождение"):
                self.invoke_h2(h2_out, mode="--archive")
            with self.assertRaisesRegex(ValueError, "attempt_id"):
                self.invoke_h2(h2_out, attempt="foreign")
        load.assert_not_called()
        self.assertFalse(review_out.exists())
        self.assertFalse(h2_out.exists())

    def test_review_checks_journal_again_before_writing_proof(self):
        frozen = self.scratch / "changing"
        copytree(self.frozen, frozen)
        journal = frozen / handoff.JOURNAL
        out = self.scratch / "no-review.json"
        calculate = a2_review.reproduce_decision

        def mutate_after_calculation(*args):
            receipt = calculate(*args)
            journal.write_bytes(journal.read_bytes()[:-1])
            return receipt

        with (
            patch.object(
                a2_review, "reproduce_decision", side_effect=mutate_after_calculation
            ),
            self.assertRaisesRegex(ValueError, handoff.JOURNAL),
        ):
            invoke(review, "--synthetic", "--frozen", frozen, "--out", out)
        self.assertFalse(out.exists())

    def test_h2_checks_proof_bytes_again_before_writing_result(self):
        proof = self.scratch / "changing-proof.json"
        proof.write_bytes(self.proof.read_bytes())
        out = self.scratch / "h2"
        calculate = h2.calculate

        def mutate_after_calculation(*args, **kwargs):
            result = calculate(*args, **kwargs)
            proof.write_bytes(proof.read_bytes() + b"\n")
            return result

        with (
            patch.object(h2, "calculate", side_effect=mutate_after_calculation),
            self.assertRaisesRegex(ValueError, "изменились во время H2"),
        ):
            self.invoke_h2(out, proof=proof)
        result = handoff.read_json(out / "result.json")
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("winners", result)
        self.assertFalse((out / h2.MASKS).exists())


if __name__ == "__main__":
    unittest.main()
