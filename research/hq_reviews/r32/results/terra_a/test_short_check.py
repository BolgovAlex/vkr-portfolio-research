"""Проверки сохраненных продаж и изоляции короткого контроля"""

import copy
import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("r32_terra_a_short_test", HERE / "short_check.py")
short = importlib.util.module_from_spec(spec)
spec.loader.exec_module(short)


def read(path):
    return (ROOT / path).read_bytes()


class SavedSalesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reads = []

        def tracked(path):
            cls.reads.append(path)
            return read(path)

        cls.rows = short.build(tracked)
        raw = read(short.ARCHIVE)
        archive = short._load(ROOT / short.ARCHIVE, raw, "_r32_terra_a_short_archive_test_")
        cls.source = archive.build(read)

    def test_fourteen_saved_sales_and_no_source_result_as_input(self):
        self.assertEqual(len(self.rows), 14)
        self.assertTrue(all(row["check"] == "PASS" and row["scope"] == "TEST_ONLY"
                            and row["authorization"] == "NOT_GRANTED" for row in self.rows))
        self.assertEqual(sum(row["position_effect"] == "FULL_POSITION_EXIT" for row in self.rows), 13)
        partial, = [row for row in self.rows if row["position_effect"] == "PARTIAL_POSITION_SALE"]
        self.assertEqual((partial["model"], partial["security_id"], partial["held_at_signal"], partial["signed_order"],
                          partial["test_fill_fraction"], partial["integer_residual"], partial["continuous_residual"],
                          partial["source_order_status"]), ("B", "CUSIP.760759100", 111, -4, "4/111", 107, "107", "FULL"))
        self.assertNotIn("research/hq_reviews/r31/results/terra_a/output/short.csv", self.reads)
        self.assertLess(self.reads.index("research/hq_reviews/r25/pilot/nominal/full/orders.csv"),
                        self.reads.index("research/hq_reviews/r25/pilot/nominal/full/fills.csv"))

    def test_module_sha_mutations_are_rejected(self):
        for path in short.PINS:
            def altered(name):
                return read(name) + (b" " if name == path else b"")
            with self.subTest(path=path), self.assertRaises(short.Stop) as caught:
                short.build(altered)
            self.assertEqual((caught.exception.action, caught.exception.key["path"]), ("verify_module", path))

    def test_invalid_sale_quantities_are_not_promoted(self):
        for name, value in (("signed_order", 1), ("signed_order", 0), ("signed_order", -1000000),
                            ("held_at_signal", 0), ("held_at_signal", True), ("held_at_signal", "")):
            row = dict(self.source[0], **{name: value})
            with self.subTest(name=name, value=value), self.assertRaises(short.Stop):
                short._evaluate(row, lambda *args: self.fail("invalid quantity reached simulator"))

    def test_unknown_mark_and_price_do_not_become_zero(self):
        for field in ("mark", "price"):
            row = copy.deepcopy(self.source[0])
            row["order_status"], row["reference_check"] = "UNKNOWN", "NOT_COMPARABLE"
            if field == "mark":
                row["mark_status"], row["mark_usd"], row["limit_cents"] = "UNKNOWN", "", ""
            else:
                row["price_status"], row["close_usd"] = "UNKNOWN", ""
            out = short._evaluate(row, lambda *args: self.fail("unknown price reached simulator"))
            self.assertEqual((out["check"], out["integer_residual"], out["continuous_residual"], out["position_effect"]),
                             ("UNKNOWN", "", "", "UNKNOWN"))
            row["order_status"] = "FULL"
            with self.subTest(field=field), self.assertRaises(short.Stop):
                short._evaluate(row, lambda *args: self.fail("contradiction reached simulator"))

    def test_unknown_close_with_value_is_rejected(self):
        row = dict(self.source[0], price_status="UNKNOWN", order_status="UNKNOWN", reference_check="NOT_COMPARABLE")
        with self.assertRaisesRegex(short.Stop, "UNKNOWN close has value"):
            short._evaluate(row, lambda *args: self.fail("contradiction reached simulator"))

    def test_incomplete_or_wrong_simulator_output_is_rejected(self):
        row = self.source[0]
        invalid = ({}, {"status": "CONDITIONAL", "integer_residual": -1},
                   {"status": "CONDITIONAL", "integer_residual": 1, "continuous_residual": "0",
                    "eligible_opportunities": 1})
        for response in invalid:
            with self.subTest(response=response), self.assertRaises(short.Stop):
                short._evaluate(row, lambda *args: response)

    def test_invalid_scope_is_rejected(self):
        for key, value in (("scope", "LIVE"), ("authorization", "GRANTED"), ("order_status", "INVALID")):
            with self.subTest(key=key), self.assertRaises(short.Stop):
                short._evaluate(dict(self.source[0], **{key: value}), lambda *args: self.fail("invalid scope reached simulator"))

    def test_isolated_import_ignores_foreign_residual(self):
        script = r'''
import importlib.util
import sys
import types
from pathlib import Path
root = Path(sys.argv[1])
foreign = types.ModuleType("residual")
foreign.sentinel = object()
sys.modules["residual"] = foreign
path = root / "research/hq_reviews/r32/results/terra_a/short_check.py"
spec = importlib.util.spec_from_file_location("isolated_short_check", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
rows = module.build(lambda rel: (root / rel).read_bytes())
assert len(rows) == 14 and all(row["check"] == "PASS" for row in rows)
assert sys.modules["residual"] is foreign
'''
        result = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(ROOT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
