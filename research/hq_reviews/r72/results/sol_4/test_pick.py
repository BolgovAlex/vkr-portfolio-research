"""Авторские проверки чистого выбора и привязки исходной цены"""

import importlib.util
import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from adapter import PRICE_FIELDS, process
from delivery import checked_pick, request_for, synthetic_examples, synthetic_projection
from run import read_pinned


class PickTests(TestCase):
    def setUp(self):
        self.row = synthetic_projection()
        self.query = request_for(self.row, "0", "6/5")

    def test_selects_existing_field_after_one_transform(self):
        snapshot = deepcopy(self.query)
        self.assertEqual(process(self.query), {"status": "OK", "cents": 240})
        self.assertEqual(self.query, snapshot)
        self.assertEqual(process(request_for(self.row, "source", "1")), {"status": "OK", "cents": 200})
        self.assertEqual(process(request_for(self.row, "2", "9/10")), {"status": "OK", "cents": 180})
        self.assertEqual(json.loads(json.dumps(process(self.query))), process(self.query))

    def test_exact_half_is_even_and_rounding_to_zero_stops(self):
        self.query["scale"] = "1/2"
        self.query["row"]["source_cents"] = "3"
        self.query["row"]["m0_cents"] = "2"
        self.assertEqual(process(self.query), {"status": "OK", "cents": 2})
        self.query["row"]["source_cents"] = "1"
        self.assertEqual(process(self.query), {"status": "STOP", "reason": "ROUNDED_PRICE_NOT_POSITIVE"})

    def test_unknown_stays_unknown_in_all_regimes_with_strict_empty_fields(self):
        row = {**self.row, "status": "UNKNOWN", **dict.fromkeys(PRICE_FIELDS, "")}
        for regime, scale in (("source", "1"), ("0", "6/5"), ("1", "1"), ("2", "9/10")):
            answer = process(request_for(row, regime, scale))
            self.assertEqual(answer, {"status": "UNKNOWN", "reason": "SOURCE_PRICE_UNKNOWN"})
        altered = {**row, "m2_cents": "180"}
        self.assertEqual(process(request_for(altered, "0", "1")),
                         {"status": "STOP", "reason": "UNKNOWN_PROJECTION_HAS_PRICE"})

    def test_rejects_bad_schema_calendar_and_fields(self):
        for changes in ({"regime": 0}, {"regime": True}, {"scale": "1/0"}, {"scale": "1.0"},
                        {"scale": "0"}, {"scale": "-1"}, {"date": "2030-02-31"},
                        {"phase": "signal"}, {"date": self.query["signal"]},
                        {"security_id": "SYN.002"}, {"future_close": "300"}):
            self.assertEqual(process({**self.query, **changes})["status"], "STOP")
        self.assertEqual(process({**self.query, "regime": "source"})["reason"], "SOURCE_REQUIRES_UNIT_SCALE")
        for fake in ({"source_close_usd": "2", "admissible_close_usd": "2.4"},
                     {**self.row, "source_cents": 200}, {**self.row, "m1_cents": "0"}):
            self.assertEqual(process({**self.query, "row": fake})["status"], "STOP")
        self.assertEqual(process({**self.query, "row": None})["status"], "UNKNOWN")

    def test_conditional_and_role_selection_are_separate(self):
        changed = {**self.row, "phase": "conditional_close", "status": "SCENARIO_ONLY"}
        rejected = process(request_for(changed, "0", "6/5"))
        self.assertEqual(rejected, {"status": "STOP", "reason": "CONDITIONAL_REQUIRES_SEPARATE_ADMISSION"})
        signal = {**self.row, "phase": "signal", "date": self.row["signal"]}
        self.assertEqual(process(request_for(signal, "0", "6/5"))["status"], "OK")
        self.assertEqual(process({**self.query, "row": signal})["status"], "STOP")

    def test_transformed_source_and_doubled_derived_price_are_rejected(self):
        for field, value in (("source_cents", "240"), ("m0_cents", "288")):
            request = {**self.query, "row": {**self.query["row"], field: value}}
            self.assertEqual(process(request), {"status": "STOP", "reason": "DERIVED_PRICE_CONFLICT"})

    def test_sealed_source_projection_and_scale_reject_local_substitution(self):
        altered = request_for({**self.row, "source_cents": "240"}, "source", "1")
        self.assertEqual(checked_pick(altered, self.row, "1"),
                         {"status": "STOP", "reason": "PINNED_PROJECTION_CONFLICT"})
        self.assertEqual(checked_pick(self.query, self.row, "1"),
                         {"status": "STOP", "reason": "PINNED_SCALE_CONFLICT"})
        self.assertEqual(checked_pick(request_for(self.row, "source", "1"), self.row, "1"),
                         {"status": "OK", "cents": 200})

    def test_file_pin_rejects_replacing_the_source_field(self):
        original = b"source_cents,m0_cents\n200,240\n"
        checksum = sha256(original).hexdigest()
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            relative = Path("hypothetical.csv")
            (root / relative).write_bytes(original)
            self.assertEqual(read_pinned(root, relative, checksum), original)
            (root / relative).write_bytes(b"source_cents,m0_cents\n240,240\n")
            with self.assertRaisesRegex(ValueError, "Хеш закрепленного входа"):
                read_pinned(root, relative, checksum)

    def test_absolute_import_example_and_local_failure_witnesses(self):
        spec = importlib.util.spec_from_file_location(
            "r72_pick_absolute", Path(__file__).with_name("adapter.py").resolve()
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        item, failures = synthetic_examples()
        item = json.loads(json.dumps(item))
        self.assertEqual(module.process(item["request"]), item["response"])
        self.assertEqual({value["unrelated_valid_projection"] for value in failures}, {"OK"})
