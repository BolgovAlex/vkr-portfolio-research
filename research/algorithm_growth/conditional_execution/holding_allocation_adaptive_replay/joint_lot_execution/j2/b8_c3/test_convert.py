import json
import tempfile
import unittest
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import convert


class ConverterTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.work = Path(private.name)
        self.out = self.work / "conversion"
        self.journal = self.work / "frozen/candidates.jsonl"
        self.journal.parent.mkdir()
        ids = ["A", "B", "C"]
        rows = [
            ["j2-candidates-v1", ids],
            [123, "1.240372", [0, 1, 0], True, [0, 0, 1], "variance_pass"],
            [123, "1.240372", [1, 0, 0], True, [0, 1, 0], "variance_pass"],
        ]
        self.lines = [convert.encode(row) + b"\n" for row in rows]
        canonical = b"".join(self.lines)
        self.journal.write_bytes(canonical)
        canonical_sha = sha256(canonical).hexdigest()
        source = {
            "complete": True,
            "status": "selected",
            "canonical_version": rows[0][0],
            "canonical_rows": 2,
            "enumerated_vectors": 2,
            "variance_eligible": 2,
            "canonical_bytes": len(canonical),
            "canonical_sha256": canonical_sha,
            "cash_rejected": 0,
            "reference_unfunded": 0,
            "matched_controls": 0,
            "variance_rejected": 0,
        }
        counts = {"F": 1, "H": 1, "J": 1}
        contract = {
            "names": ids,
            "S": [0, 0, 1],
            "orders": [[123, "1.24", 0, 1]] * 3,
            "source": source,
            "threshold": (1e-9).hex(),
            "models": {
                "H": [[], [(0.1).hex(), (0.0).hex(), (-0.1).hex()], []],
                "J": [[], [(0.2).hex(), (0.0).hex(), (-0.2).hex()], []],
            },
            "machine": {
                "F": [[0, 1, 0], False, 1],
                "H": [[0, 1, 0], False, 1],
                "J": [[1, 0, 0], False, 1],
            },
        }
        contract_raw = convert.encode(contract)
        (self.work / "contract.json").write_bytes(contract_raw)
        contract_sha = sha256(contract_raw).hexdigest()
        gate = {
            "status": "VERIFIED",
            "machine_match": True,
            "input_error": False,
            "canonical_sha256": canonical_sha,
            "contract_sha256": contract_sha,
            "externally_expected_sha256": contract_sha,
            "machine_positive_counts": counts,
            "rows": 2,
        }
        gate_raw = convert.encode(gate)
        (self.work / "machine_gate.json").write_bytes(gate_raw)
        self.gate_sha = sha256(gate_raw).hexdigest()
        pins = patch.multiple(
            convert,
            C3_X_CONTRACT_SHA256=contract_sha,
            C3_X_GATE_SHA256=self.gate_sha,
            C3_CANON_SHA256=canonical_sha,
            POSITIVE_COUNTS=counts,
        )
        pins.start()
        self.addCleanup(pins.stop)

    def test_exact_contracts_use_canonical_rows_and_worst_first_ranks(self):
        receipt = convert.convert(self.work, self.out)
        raw = (self.out / "rows.jsonl").read_bytes()
        self.assertEqual(raw, b"[[1,0,0],[0,1,0]]\n[[0,1,0],[0,0,1]]\n")
        for threshold, epsilon in (
            ("decimal", Fraction(1, 10**9)),
            ("binary64", Fraction.from_float(1e-9)),
        ):
            body = (self.out / f"{threshold}.json").read_bytes()
            spec = json.loads(body)
            self.assertEqual(spec["source_sha256"], self.gate_sha)
            self.assertEqual(spec["rows_sha256"], sha256(raw).hexdigest())
            self.assertEqual((spec["count"], spec["bytes"]), (2, len(raw)))
            self.assertEqual((spec["F_rank"], spec["J_rank"]), (0, 1))
            self.assertEqual(spec["reserve_unit"], 250000)
            self.assertEqual(spec["reserves"], [310093] * 3)
            self.assertEqual(
                Fraction(spec["H"][0], spec["unit"]), Fraction.from_float(0.1)
            )
            self.assertEqual(
                Fraction(spec["J"][0], spec["unit"]), Fraction.from_float(0.2)
            )
            self.assertEqual(Fraction(spec["e"], spec["unit"]), epsilon)
            self.assertEqual(
                receipt["produced_manifest_sha256"][threshold], sha256(body).hexdigest()
            )
            self.assertFalse(body.endswith(b"\n"))

    def test_refuses_equal_cost_replacement_of_own_m_truncation_and_permutation(self):
        control_changed = json.loads(self.lines[2])
        control_changed[4] = [0, 0, 1]
        for label, lines in (
            ("подмена M", [*self.lines[:2], convert.encode(control_changed) + b"\n"]),
            ("усечение", self.lines[:2]),
            ("перестановка", [self.lines[0], self.lines[2], self.lines[1]]),
        ):
            with self.subTest(label=label):
                self.journal.write_bytes(b"".join(lines))
                with self.assertRaisesRegex(ValueError, "SHA канона C3"):
                    convert.convert(self.work, self.out)
                self.assertFalse(self.out.exists())

    def test_private_output_only(self):
        (self.work / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "вне Git"):
            convert.convert(self.work, self.out)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
