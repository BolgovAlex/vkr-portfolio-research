"""Авторские проверки допуска, целостности и границы чтения"""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[4]))
    __package__ = "research.hq_reviews.r32.results.sol_1"

from .cases import altered_previous, link, repin
from .consumer import receive
from .fixtures import Fixtures, HANDOFF, PREFIXES, PUBLISHED
from .sources import Inputs, Refusal, digest


ROOT = HERE.parents[4]


class TestConsumer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = Inputs(ROOT)
        cls.fixtures = Fixtures(cls.inputs)
        cls.first = cls.fixtures.request(1)
        cls.jan = cls.fixtures.request(4)

    def test_receive_reads_no_controls_or_market_and_starts_no_process(self):
        original = Path.read_bytes
        frozen = {HANDOFF, PREFIXES, PUBLISHED}
        before = deepcopy(self.jan["delivery"])

        def guarded(path):
            location = path.resolve()
            if location.is_relative_to(ROOT):
                rel = location.relative_to(ROOT).as_posix()
                self.assertNotIn(rel, frozen)
                self.assertNotIn("/pilot/nominal/", rel)
                self.assertNotIn(path.name, {"handoffs.csv", "submission_journal.csv", "closes.csv", "fills.csv",
                                             "expected_daily.csv"})
            return original(path)

        with (patch.object(Path, "read_bytes", guarded),
              patch.object(subprocess, "Popen", side_effect=AssertionError("потребитель запустил процесс"))):
            result = receive(ROOT, **self.jan)
        self.assertEqual(self.jan["delivery"], before)
        self.assertEqual(result.keys(), {"scope", "authorization", "rows", "cash"})
        self.assertEqual((result["scope"], result["authorization"]), ("TEST_ONLY", "NOT_GRANTED"))
        self.assertEqual(len(result["rows"]), 20)

    def test_original_r31_stop_is_preserved(self):
        parts = self.jan["delivery"]
        with self.assertRaisesRegex(self.inputs.own.Refusal, "бюджет TEST_ONLY должен быть нулевым") as stopped:
            self.inputs.own.build(
                ROOT, self.jan["slot"], self.jan["account"], self.jan["inventory"],
                self.jan["inventory_sha256"], parts["targets"], parts["decision"], digest(parts["decision"]),
                previous=self.jan["previous"], origin=parts["origin"], origin_sha256=digest(parts["origin"]),
                test_only=True,
            )
        self.assertEqual(stopped.exception.status, "STOP")

    def test_external_prefix_pin_precedes_input_reads(self):
        with patch.object(Inputs, "__init__", side_effect=AssertionError("чтение до проверки префикса")):
            with self.assertRaises(Refusal) as stopped:
                receive(ROOT, **dict(self.jan, prefix_sha256=None))
        self.assertEqual(stopped.exception.status, "UNKNOWN")

    def test_exact_zero_integer_limit(self):
        for value in (False, 0.0, 1, None):
            with self.subTest(value=value), self.assertRaisesRegex(Refusal, "три целых нуля"):
                receive(ROOT, **dict(self.first, real_limit=dict(self.first["real_limit"], kelly=value)))

    def test_other_previous_snapshot_refuses_before_arithmetic(self):
        changed = altered_previous(self.jan)
        with patch.object(self.inputs.own, "_diagnostics", side_effect=AssertionError("расчет до фиксации снимка")):
            with self.assertRaisesRegex(Refusal, "SHA-256 отличается для документа предыдущего"):
                receive(ROOT, **changed)

    def test_first_signal_rejects_spurious_previous_pin(self):
        with self.assertRaisesRegex(Refusal, "нет хеша предыдущего"):
            receive(ROOT, **dict(self.first, previous_document_sha256="0"*64))

    def test_changed_earlier_commitment_is_checked(self):
        state = json.loads(self.jan["delivery"]["prefix"])
        state["manifest"]["commitments"][1]["end_sha256"] = "0"*64
        with self.assertRaisesRegex(Refusal, "связка BEGIN, END") as stopped:
            receive(ROOT, **repin(self.jan, state))
        self.assertEqual(stopped.exception.key[-1], "2")

    def test_missing_earlier_evidence_is_not_a_completed_step(self):
        state = json.loads(self.jan["delivery"]["prefix"])
        state["results"][0]["files"] = {}
        with self.assertRaisesRegex(Refusal, "неполный набор исходных свидетельств"):
            receive(ROOT, **repin(self.jan, state))

    def test_source_unknown_is_not_changed_to_zero(self):
        state = json.loads(self.jan["delivery"]["prefix"])
        state["journal"]["events"][-1].update(status="UNKNOWN", reason="нет доказанного целого")
        link(state, 3)
        with self.assertRaisesRegex(Refusal, "нет доказанного целого") as stopped:
            receive(ROOT, **repin(self.jan, state))
        self.assertEqual(stopped.exception.status, "UNKNOWN")
        self.assertEqual(stopped.exception.last_accepted_date, "2020-01-31")

    def test_origin_must_equal_authenticated_current_step(self):
        parts = dict(self.first["delivery"], origin=self.first["delivery"]["origin"]+b"\n")
        with self.assertRaisesRegex(Refusal, "origin не совпадает"):
            receive(ROOT, **dict(self.first, delivery=parts))


if __name__ == "__main__":
    unittest.main(verbosity=2)
