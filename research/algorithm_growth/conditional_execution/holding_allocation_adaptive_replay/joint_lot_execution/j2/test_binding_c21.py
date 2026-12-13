"""Проверки комплектности и происхождения заморозки J2."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from . import handoff
from .selection import CANONICAL_VERSION
from .traversal import COUNTER_VERSION

IDENTITY = {"schema": handoff.SCHEMA, "commit": "test", "environment": "test"}
CANONICAL = (
    b'["j2-candidates-v1",["A01"]]\n[100,"1.0003",[1],true,[1],"matched_control"]\n'
)


def fixture(root, source=handoff.SYNTHETIC):
    root.mkdir()
    handoff.start_attempt(root, IDENTITY, "freeze", source=source)
    for name in ("first-decision", "common-book", "second-inputs"):
        handoff.write_receipt(root, name, {})
    (root / "second-window.npy").write_bytes(b"fixture")
    journal = root / handoff.JOURNAL
    journal.write_bytes(CANONICAL)
    order = handoff.digest([])
    roles = dict.fromkeys(("J", "M", "S", "F"), order)
    _, decision = handoff.write_receipt(
        root,
        "second-decision",
        {
            "orders": {role: [] for role in roles},
            "order_sha256_by_role": roles,
            "selection": {
                "complete": True,
                "status": "selected",
                "counter_version": COUNTER_VERSION,
                "work": 6,
                "canonical_rows": 1,
                "enumerated_vectors": 1,
                "canonical_sha256": handoff.checksum(journal),
                "canonical_version": CANONICAL_VERSION,
                "canonical_bytes": len(CANONICAL),
            },
        },
    )
    handoff.write_receipt(
        root,
        "second-admission",
        {
            "decision_sha256": decision,
            "rejected": {},
            "admitted": {order: {"orders": []}},
        },
    )
    handoff.write_receipt(
        root,
        "result",
        {
            "status": handoff.AWAITING_REVIEW,
            "source": source,
            "handoff": handoff.binding(root, IDENTITY, source=source),
        },
    )
    bound = handoff.sealed(root, IDENTITY, source=source)
    path, _ = handoff.write_receipt(root, "independent", handoff.review_receipt(bound))
    return bound, path


class BindingC21(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)

    def test_strict_source_provenance(self):
        sources = (handoff.SYNTHETIC, handoff.ARCHIVE, handoff.ARCHIVE_TEST)
        for source in sources:
            root = self.root / source
            bound, proof = fixture(root, source)
            self.assertEqual(bound["source"], source)
            self.assertEqual(bound["canonical_bytes"], len(CANONICAL))
            self.assertEqual(
                handoff.require_review(root, proof, IDENTITY, source=source),
                bound,
            )
            for different in (item for item in sources if item != source):
                with (
                    self.subTest(source=source, expected=different),
                    self.assertRaisesRegex(ValueError, "происхождение"),
                ):
                    handoff.require_review(root, proof, IDENTITY, source=different)

    def test_missing_truncated_and_replaced_journal_fail_before_binding(self):
        for label, blob, error in (
            ("missing", None, FileNotFoundError),
            ("truncated", CANONICAL[:-8], ValueError),
            ("replaced", CANONICAL.replace(b"[1]", b"[2]", 1), ValueError),
        ):
            root = self.root / label
            _, proof = fixture(root)
            journal = root / handoff.JOURNAL
            if blob is None:
                journal.unlink()
            else:
                journal.write_bytes(blob)
            with (
                self.subTest(label=label),
                patch.object(handoff.a2, "binding") as prior,
            ):
                with self.assertRaises(error):
                    handoff.sealed(root, IDENTITY)
                with self.assertRaises(error):
                    handoff.require_review(root, proof, IDENTITY)
                prior.assert_not_called()

    def test_content_metadata_must_match_even_with_valid_digest(self):
        root = self.root / "metadata"
        bound, _ = fixture(root)
        for key, value in (
            ("canonical_rows", 2),
            ("canonical_bytes", len(CANONICAL) + 1),
            ("canonical_version", "j2-candidates-other"),
        ):
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(ValueError, "перечня|строк"),
            ):
                handoff._check_journal_metadata(root, {**bound, key: value})
        journal = root / handoff.JOURNAL
        journal.write_bytes(CANONICAL.replace(b"candidates-v1", b"candidates-v0", 1))
        with self.assertRaisesRegex(ValueError, "заголовок"):
            handoff._check_journal_metadata(
                root, {**bound, "candidate_sha256": handoff.checksum(journal)}
            )

    def test_old_proof_and_foreign_attempt_do_not_open_package(self):
        root = self.root / "legacy"
        bound, proof = fixture(root, handoff.ARCHIVE)
        for name, receipt, message in (
            (
                "v1",
                {
                    **handoff.review_receipt(bound),
                    "kind": "p37-j2-independent-recalculation-v1",
                },
                "внешняя квитанция пересчета",
            ),
            (
                "other-id",
                handoff.review_receipt({**bound, "attempt_id": "0" * 32}),
                "другому пакету",
            ),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                proof.write_bytes(handoff.payload(receipt))
                handoff.require_review(root, proof, IDENTITY, source=handoff.ARCHIVE)

    def test_result_and_attempt_source_must_agree(self):
        root = self.root / "source-mismatch"
        fixture(root, handoff.ARCHIVE)
        path = root / "result.json"
        result = handoff.read_json(path)
        path.write_bytes(handoff.payload({**result, "source": handoff.SYNTHETIC}))
        with self.assertRaisesRegex(ValueError, "источник в итоговой квитанции"):
            handoff.sealed(root, IDENTITY, source=handoff.ARCHIVE)

    def test_proof_replacement_after_precheck_is_rejected(self):
        root = self.root / "replacement"
        _, proof = fixture(root)
        sealed = handoff.sealed

        def replaced(*args, **kwargs):
            result = sealed(*args, **kwargs)
            with proof.open("ab") as stream:
                stream.write(b"\n")
            return result

        with (
            patch.object(handoff, "sealed", side_effect=replaced),
            self.assertRaisesRegex(ValueError, "другому пакету"),
        ):
            handoff.require_review(root, proof, IDENTITY)


if __name__ == "__main__":
    unittest.main()
