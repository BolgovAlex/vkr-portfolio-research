"""Проверки разрешенных входов и связи с R35"""

import copy
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader

ROOT = Path(__file__).resolve().parents[5]


def synthetic(r35):
    q, s, limit = 2, Fraction(100), Fraction(95)
    limits = [{"model": "H", "signal": "2020-02-28", "security_id": "TEST.ID", "symbol": "TEST",
               "shares": "2", "mark_usd": "100", "sell_limit_cents": "9500", "authorization": "NOT_GRANTED"}]
    below = r35.at_price(q, s, limit, s - Fraction(1, 100))
    at = r35.at_price(q, s, limit, s)
    above = r35.at_price(q, s, limit, s + Fraction(1, 100))
    depth = [{"model": "H", "security_id": "TEST.ID", "symbol": "TEST", "shares": "2", "mark_usd": "100",
              "limit_usd": "95", "need_cent_below": str(below["min_k"]), "need_at_mark": str(at["min_k"]),
              "need_cent_above": str(above["min_k"]), "outside_first_at_mark": str(q - at["min_k"]),
              "loss_bp_at_min": str(10000 * at["loss_at_min_k"]),
              "loss_bp_one_less": str(10000 * at["loss_at_previous_k"]),
              "min_cents_for_all": str(r35.boundary(q, s, limit, q)["min_cents"]), "actual_slippage": "UNKNOWN"}]
    return limits, depth


class LoaderTests(unittest.TestCase):
    def test_only_two_data_files_and_pinned_r35_code_are_read(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(path.resolve())
            return original(path)

        with patch.object(Path, "read_bytes", audited):
            positions, _, hashes = loader.read_inputs(ROOT)
        self.assertEqual(len(positions), 11)
        self.assertEqual(set(hashes), {loader.LIMITS, loader.DEPTH, loader.R35})
        self.assertEqual(seen, [(ROOT / path).resolve() for path in (loader.LIMITS, loader.DEPTH, loader.R35)])

    def test_missing_tampered_and_unallowed_inputs_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            locked = loader.Locked(temp)
            with self.assertRaises(loader.Stop) as absent:
                locked.read(loader.LIMITS)
            self.assertEqual((absent.exception.reason, absent.exception.key["path"]), ("input unavailable", loader.LIMITS))
            target = Path(temp) / loader.LIMITS
            target.parent.mkdir(parents=True)
            target.write_bytes(b"not the pinned file")
            with self.assertRaises(loader.Stop) as altered:
                locked.read(loader.LIMITS)
            self.assertEqual((altered.exception.reason, altered.exception.key["path"]), ("input SHA mismatch", loader.LIMITS))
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
        _, r35, _ = loader.read_inputs(ROOT)
        limits, depth = synthetic(r35)
        self.assertEqual(len(loader.join(limits, depth, r35)), 1)
        for field, value in (("need_at_mark", "1"), ("loss_bp_one_less", "0"),
                             ("shares", "3"), ("actual_slippage", "PASS")):
            altered = copy.deepcopy(depth)
            altered[0][field] = value
            with self.subTest(field=field), self.assertRaises(loader.Stop):
                loader.join(limits, altered, r35)
        with self.assertRaises(loader.Stop):
            loader.join(limits, depth + copy.deepcopy(depth), r35)
        with self.assertRaises(loader.Stop):
            loader.join(limits, [], r35)

    def test_invalid_csv_header_stops(self):
        with self.assertRaises(loader.Stop):
            loader.csv_rows(b"model,signal\nH,2020-02-28\n", loader.LIMIT_FIELDS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
