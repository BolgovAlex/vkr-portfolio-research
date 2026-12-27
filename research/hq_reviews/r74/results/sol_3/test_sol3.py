"""Авторские проверки без соединения реальных ключей со счетом"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from projection import REGIMES
from run import analyze, verify_inputs
from synthetic import MAIN_KEY, TAIL_KEY, ZERO_KEY, bind, canonical_sha256, fixture


ROOT = HERE.parents[4]


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.rows = fixture()
        self.event, self.closing = self.rows[MAIN_KEY]
        self.request, self.result = bind(self.registry, MAIN_KEY, "1", 20, self.event, self.closing)

    def test_exact_canonical_hash_and_distinct_sides(self):
        known = sha256('{"a":"б","z":1}'.encode("utf-8")).hexdigest()
        self.assertEqual(canonical_sha256({"z": 1, "a": "б"}), known)
        self.assertNotEqual(self.request["event_sha256"], self.request["close_sha256"])
        self.assertEqual(self.request["event_sha256"], self.request["pinned_event_sha256"])
        self.assertEqual(self.request["close_sha256"], self.request["pinned_close_sha256"])

    def test_positive_right_does_not_scale_with_price(self):
        saved = deepcopy((self.event, self.closing))
        replies = [bind(self.registry, MAIN_KEY, regime, 20, self.event, self.closing)[1] for regime in REGIMES]
        self.assertEqual([r["mark_cents"] for r in replies], [5_000, 10_000, 15_000])
        self.assertTrue(all(r["used"] and r["claim_micro"] == 11_000_000 and r["planned"] == "2030-01-09" for r in replies))
        self.assertEqual((self.event, self.closing), saved)

    def test_zero_quantity_and_zero_amount_have_different_outputs(self):
        empty = process(dict(self.request, quantity=0))
        self.assertEqual(empty, dict(status="OK", used=False, claim_micro=None, mark_cents=None, planned=None))
        _, zero = bind(self.registry, ZERO_KEY, "1", 20, *self.rows[ZERO_KEY])
        self.assertEqual(zero, dict(status="OK", used=True, claim_micro=0, mark_cents=10_000, planned="2030-01-11"))

    def test_changed_fingerprint_on_either_side_fails_even_with_zero_quantity(self):
        for side in ("event", "close"):
            other = "0" * 64
            for field in (f"{side}_sha256", f"pinned_{side}_sha256"):
                result = process(dict(self.request, **{field: other}, quantity=0, per_share_micro=None))
                self.assertEqual(result, dict(status="STOP", reason="SOURCE_FINGERPRINT_MISMATCH", side=side))
        unchanged_price = dict(self.closing, source_label="Иной отпечаток")
        _, result = bind(self.registry, MAIN_KEY, "1", 20, self.event, unchanged_price)
        self.assertEqual(result, dict(status="STOP", reason="SOURCE_FINGERPRINT_MISMATCH", side="close"))

    def test_foreign_pair_and_changed_day_cannot_borrow_pins(self):
        other_event, other_close = self.rows[TAIL_KEY]
        self.assertEqual(other_close["source_cents"], self.closing["source_cents"])
        self.assertEqual(self.registry[MAIN_KEY].marks, self.registry[TAIL_KEY].marks)
        self.assertEqual(bind(self.registry, MAIN_KEY, "1", 20, other_event, other_close)[1],
                         dict(status="STOP", reason="SOURCE_KEY_MISMATCH", side="event"))
        self.assertEqual(bind(self.registry, MAIN_KEY, "1", 20, self.event, other_close)[1]["side"], "close")
        altered = dict(self.event, date="2030-01-08")
        self.assertEqual(bind(self.registry, MAIN_KEY, "1", 20, altered, self.closing)[1]["reason"], "SOURCE_KEY_MISMATCH")
        shifted_key = (MAIN_KEY[0], "2030-01-08", MAIN_KEY[2])
        self.assertEqual(bind(self.registry, shifted_key, "1", 0, self.event, self.closing)[1]["reason"], "PAIR_KEY_NOT_PINNED")

    def test_missing_and_invalid_shape_are_distinct(self):
        result = bind(self.registry, MAIN_KEY, "1", 0, self.event, None)[1]
        self.assertEqual(result, dict(status="UNKNOWN", reason="MISSING_PAIRED_INPUT", fields=["close_sha256"]))
        variants = dict(quantity=True, per_share_micro=-1, cents=0, event_sha256="ABC", execution_day=0, date="20300104")
        for field, value in variants.items():
            with self.subTest(field=field):
                answer = process(dict(self.request, **{field: value}))
                self.assertEqual(answer["status"], "STOP")
                self.assertEqual(answer.get("field", field), field)
        self.assertEqual(process(dict(self.request, date=self.request["signal"]))["reason"], "PAIR_DATE_ORDER_CONFLICT")
        self.assertEqual(process(dict(self.request, scheduled="2030-01-03"))["reason"], "PAIR_DATE_ORDER_CONFLICT")
        self.assertEqual(process(dict(self.request, execution_day=True))["reason"], "PAIR_ON_EXECUTION_DAY")

    def test_import_by_path_without_opening_source_files(self):
        code = """
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

path, bytes_json = sys.argv[1:]
where = Path.cwd()
spec = importlib.util.spec_from_file_location('r74_test_paired_use', path)
module = importlib.util.module_from_spec(spec)
with patch('builtins.open', side_effect=AssertionError('unexpected open')), \
     patch('pathlib.Path.open', side_effect=AssertionError('unexpected Path.open')):
    spec.loader.exec_module(module)
    result = module.process(json.loads(bytes_json))
assert Path.cwd() == where
print(json.dumps(result))
"""
        with TemporaryDirectory() as workdir:
            child = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE / "adapter.py"),
                                    json.dumps(self.request)], cwd=workdir, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(child.stdout), self.result)


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.report, cls.tables, cls.sample = analyze(ROOT)

    def test_static_scope_and_nine_keys_without_positions(self):
        self.assertEqual((self.report["slots"], self.report["prefix_slots"], self.report["year_slots"],
                          self.report["sessions"], self.report["annual_admission"]), (126, 18, 108, 252, "NOT_GRANTED"))
        pairs = self.tables["pairs"]
        self.assertEqual(len(pairs), 9)
        for row in pairs:
            self.assertEqual((row["ordinary_status"], row["event_source_status"], row["proposal_status"]),
                             ("UNKNOWN", "STOP", "SCENARIO_ONLY"))
            self.assertEqual((row["prefix_uses_event"], row["annual_admission"], row["raw_fingerprints_status"]),
                             (False, "NOT_GRANTED", "UNKNOWN"))
            self.assertTrue({"quantity", "claim_micro", "cash_micro", "per_share_micro"}.isdisjoint(row))
        expect = {"2020-06-12": ([7585, 8058, 8438], "2020-07-07"),
                  "2020-10-08": ([1639, 2524, 3012], "2020-11-02"),
                  "2020-12-14": ([4503, 6819, 8088], None)}
        for day, (prices, payment) in expect.items():
            group = [r for r in pairs if r["event_date"] == day]
            self.assertEqual([r["proposed_cents"] for r in group], prices)
            self.assertTrue(all(r["model_payment_close"] == payment for r in group))

    def test_cross_window_payment_tail_and_repeat_are_kept_separate(self):
        sample = self.tables["synthetic_pairs"]
        origin = next(r for r in sample if r["case"] == "POSITIVE_RIGHT")
        tail = next(r for r in sample if r["case"] == "PAYMENT_AFTER_HORIZON")
        self.assertEqual((origin["timing"], origin["model_payment_close"], origin["claim_micro"]),
                         ("NEXT_WINDOW", "2030-01-09", 11_000_000))
        self.assertEqual((tail["timing"], tail["model_payment_close"], tail["planned"], tail["claim_micro"]),
                         ("AFTER_HORIZON", None, "2030-01-17", 11_000_000))
        self.assertEqual([(r["new_distinct_origin"], r["distinct_origins"]) for r in self.tables["repeated_reads"]],
                         [(True, 1), (False, 1)])

    def test_reachable_nav_and_cash_errors(self):
        errors = self.tables["nav_errors"]
        self.assertEqual(len(errors), 12)
        table = {(r["error"], r["regime"]): r for r in errors}
        self.assertEqual([table["SCALED_DIVIDEND", j]["nav_error_micro"] for j in REGIMES], [-5_500_000, 0, 5_500_000])
        self.assertEqual([table["PRICE_WITHOUT_RIGHT", j]["nav_error_micro"] for j in REGIMES], [-11_000_000] * 3)
        for j in REGIMES:
            move = table["PREMATURE_TRANSFER", j]
            self.assertEqual((move["nav_error_micro"], move["claim_error_micro"], move["cash_error_micro"]),
                             (0, -11_000_000, 11_000_000))
            self.assertEqual((move["reference_covers_threshold"], move["faulty_covers_threshold"]), (False, True))
            double = table["PREMATURE_CREDIT_AND_RETAINED_RIGHT", j]
            self.assertEqual((double["nav_error_micro"], double["nav_error_over_initial"]), (11_000_000, "11/100000"))


if __name__ == "__main__":
    unittest.main()
