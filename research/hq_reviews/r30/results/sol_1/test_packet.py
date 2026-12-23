"""Авторские проверки публичного интерфейса и границы доступа"""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r30.results.sol_1"

from .controls import Fixtures
from .packet import SUBMISSION_FIELDS, build
from .sources import Inputs, Refusal, SOL1, digest, encode


ROOT = HERE.parents[4]


class PublicPacket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = Inputs(ROOT)
        cls.fixtures = Fixtures(cls.inputs)
        cls.first = cls.fixtures.replay_input("1")
        cls.jan = cls.fixtures.replay_input("4")

    def test_hash_refusals_precede_dependent_reads(self):
        for field in ("decision_sha256", "inventory_sha256"):
            with self.subTest(field=field), patch.object(Inputs, "__init__", side_effect=AssertionError("доступ до хеша")):
                with self.assertRaisesRegex(Refusal, "SHA-256 отличается"):
                    build(ROOT, **dict(self.jan, **{field: "0"*64}))

    def test_noncanonical_and_extra_decision_fields(self):
        extended = encode(dict(json.loads(self.jan["decision"]), foreign="1"))
        for raw in (extended, self.jan["decision"]+b"\n"):
            with self.assertRaisesRegex(Refusal, "канонический документ"):
                build(ROOT, **dict(self.jan, decision=raw, decision_sha256=digest(raw)))

    def test_unknown_decision_commitment(self):
        with self.assertRaises(Refusal) as stopped:
            build(ROOT, **dict(self.jan, decision_sha256=None))
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_full_slot_row_is_checked(self):
        bad = dict(self.jan["slot"], previous_slot="2")
        with self.assertRaisesRegex(Refusal, "закрепленного расписания"):
            build(ROOT, **dict(self.jan, slot=bad))

    def test_initial_has_no_predecessor(self):
        with self.assertRaisesRegex(Refusal, "нет предыдущего снимка"):
            build(ROOT, **dict(self.first, previous=self.jan["previous"]))

    def test_previous_inventory_must_match_before_producing_orders(self):
        prev = dict(self.jan["previous"], inventory_sha256="0"*64)
        with self.assertRaisesRegex(Refusal, "не принадлежит предыдущему снимку"):
            build(ROOT, **dict(self.jan, previous=prev))

    def test_previous_snapshot_sha_known_and_lowercase(self):
        for sha, status in (("", "UNKNOWN"), ("A"*64, "STOP")):
            prev = dict(self.jan["previous"], snapshot_sha256=sha)
            with self.subTest(status=status), self.assertRaises(Refusal) as stopped:
                build(ROOT, **dict(self.jan, previous=prev))
            self.assertEqual(stopped.exception.status, status)

    def test_packet_lock_gate_precedes_submitting(self):
        changed = encode(dict(json.loads(self.jan["decision"]), packet_lock_sha256="0"*64))
        submit = self.inputs.module(f"{SOL1}/submission.py")
        with patch.object(submit, "submit", side_effect=AssertionError("подача до привязки пакета")):
            with self.assertRaisesRegex(Refusal, "packet_lock_sha256") as stopped:
                build(ROOT, **dict(self.jan, decision=changed, decision_sha256=digest(changed)))
        self.assertEqual(stopped.exception.last_accepted_date, "2020-01-31")

    def test_submission_has_no_execution_price_access(self):
        empty = self.fixtures.empty_input()
        access = self.inputs.terra_access()
        original = Path.read_bytes

        def guarded(path):
            if path.resolve().is_relative_to(ROOT):
                name = str(path.resolve().relative_to(ROOT))
                self.assertNotIn(path.name, {"closes.csv", "fills.csv", "expected_daily.csv"})
                self.assertFalse("/full/orders.csv" in name or "/full/packets.csv" in name)
            return original(path)

        with (patch.object(access.Access, "open_day", side_effect=AssertionError("открыта сессия")),
              patch.object(access.prices, "build", side_effect=AssertionError("прочитаны цены")),
              patch.object(Path, "read_bytes", guarded)):
            result = build(ROOT, **empty)
        stamp = json.loads(result["submission"])
        self.assertEqual(stamp.keys(), SUBMISSION_FIELDS)
        self.assertEqual(encode(stamp), result["submission"])
        self.assertEqual(stamp["slot"], empty["slot"])
        self.assertEqual(digest(result["submission"]), result["submission_sha256"])
        for field in ("orders", "packets", "holdings"):
            self.assertEqual(digest(result[field]), stamp[field+"_sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
