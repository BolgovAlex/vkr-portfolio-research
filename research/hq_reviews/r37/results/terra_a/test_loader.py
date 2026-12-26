"""Проверки разрешенных входов и опорных результатов"""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader

ROOT = Path(__file__).resolve().parents[5]


class LoaderTests(unittest.TestCase):
    def test_only_three_data_files_and_two_pinned_modules_are_read(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(path.resolve())
            return original(path)

        with patch.object(Path, "read_bytes", audited):
            positions, references, _, _, hashes = loader.read_inputs(ROOT)
        self.assertEqual((len(positions), len(references), len(hashes)), (11, 9, 5))
        self.assertEqual(seen, [(ROOT / path).resolve() for path in (loader.LIMITS, loader.PERSONAL, loader.BOOKS, loader.R35, loader.R36)])

    def test_missing_tampered_and_unallowed_inputs_stop(self):
        for name in loader.PINS:
            with self.subTest(path=name), tempfile.TemporaryDirectory() as temp:
                locked = loader.Locked(temp)
                with self.assertRaises(loader.Stop) as absent:
                    locked.read(name)
                self.assertEqual((absent.exception.reason, absent.exception.key["path"]), ("input unavailable", name))
                target = Path(temp) / name
                target.parent.mkdir(parents=True)
                target.write_bytes(b"not the pinned file")
                with self.assertRaises(loader.Stop) as altered:
                    locked.read(name)
                self.assertEqual((altered.exception.reason, altered.exception.key["path"]), ("input SHA mismatch", name))
                with self.assertRaises(loader.Stop):
                    locked.read("../other.csv")

    def test_symlink_is_rejected_before_target_is_read(self):
        for component in ("file", "directory"):
            with self.subTest(component=component), tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve()
                link = root / loader.LIMITS
                if component == "file":
                    link.parent.mkdir(parents=True)
                    canary = root / "canary.txt"
                    canary.write_bytes(b"not an authorized input")
                    link.symlink_to(canary)
                else:
                    target = root / "other"
                    canary = target / "hq_reviews/r35/inputs/limits.csv"
                    canary.parent.mkdir(parents=True)
                    canary.write_bytes(b"not an authorized input")
                    (root / "research").symlink_to(target, target_is_directory=True)
                original = Path.read_bytes
                seen = []

                def audited(path):
                    seen.append(path)
                    return original(path)

                with patch.object(Path, "read_bytes", audited):
                    with self.assertRaises(loader.Stop) as caught:
                        loader.Locked(root).read(loader.LIMITS)
                self.assertEqual((caught.exception.reason, caught.exception.key["path"]),
                                 ("input path follows symlink", loader.LIMITS))
                self.assertEqual(seen, [])

    def test_join_rejects_mismatch_duplicate_or_changed_status(self):
        locked = loader.Locked(ROOT)
        limits = loader.csv_rows(locked.read(loader.LIMITS), loader.LIMIT_FIELDS)
        personal = loader.csv_rows(locked.read(loader.PERSONAL), loader.PERSONAL_FIELDS)
        _, _, r35, _, _ = loader.read_inputs(ROOT)
        self.assertEqual(len(loader.join_positions(limits, personal, r35)), 11)
        for field, value in (("need_at_mark", "1"), ("loss_bp_one_less", "0"),
                             ("shares", "3"), ("actual_slippage", "PASS")):
            altered = copy.deepcopy(personal)
            altered[0][field] = value
            with self.subTest(field=field), self.assertRaises(loader.Stop):
                loader.join_positions(limits, altered, r35)
        with self.assertRaises(loader.Stop):
            loader.join_positions(limits, personal + copy.deepcopy(personal[:1]), r35)
        with self.assertRaises(loader.Stop):
            loader.join_positions(limits, [], r35)

    def test_rejects_changed_book_summary_or_witness(self):
        positions, _, r35, r36, _ = loader.read_inputs(ROOT)
        locked = loader.Locked(ROOT)
        books = loader.csv_rows(locked.read(loader.BOOKS), loader.BOOK_FIELDS)
        for field, value in (("package_minimum", "1"), ("best_one_less_bp", "0"),
                             ("tail_vector", "TEST=1"), ("actual_slippage", "PASS")):
            altered = copy.deepcopy(books)
            altered[0][field] = value
            with self.subTest(field=field), self.assertRaises(loader.Stop):
                loader.check_references(positions, altered, r35, r36)

    def test_invalid_csv_header_stops(self):
        with self.assertRaises(loader.Stop):
            loader.csv_rows(b"model,signal\nH,2020-02-28\n", loader.LIMIT_FIELDS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
