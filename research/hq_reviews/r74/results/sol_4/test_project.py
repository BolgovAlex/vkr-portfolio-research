"""Авторские проверки передачи отдельно принятой цены и исходного слоя"""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from adapter import process
from source_checks import SOURCE, projection, request_for, synthetic_checks


class ProjectTests(TestCase):
    def test_selects_all_phases_without_rewriting_source(self):
        for phase in ("signal", "close", "execution"):
            call = request_for(projection(phase), 200)
            before = deepcopy(call)
            with self.subTest(phase=phase):
                self.assertEqual(process(call), {
                    "status": "OK", "nominal_cents": 200, "cents": 240, "quote_usd": "2.40",
                })
                self.assertEqual(call, before)
        self.assertEqual(process(request_for(projection("close"), 200, "source", "1")), {
            "status": "OK", "nominal_cents": 200, "cents": 200, "quote_usd": "2.00",
        })

    def test_source_binds_to_nominal_and_variant_is_never_used_as_input(self):
        row = projection("close")
        self.assertEqual(process(request_for(row, 240)),
                         {"status": "STOP", "reason": "NOMINAL_CENTS_CONFLICT"})
        self.assertEqual(process(request_for({**row, "source_cents": "240"}, 200)),
                         {"status": "STOP", "reason": "NOMINAL_CENTS_CONFLICT"})
        self.assertEqual(process(request_for({**row, "m0_cents": "288"}, 200)),
                         {"status": "STOP", "reason": "DERIVED_PRICE_CONFLICT"})

    def test_zero_rounding_stops_and_half_rounds_to_even_cent(self):
        row = {**projection("close"), "source_cents": "5", "m0_cents": "2"}
        self.assertEqual(process(request_for(row, 5, scale="1/2")), {
            "status": "OK", "nominal_cents": 5, "cents": 2, "quote_usd": "0.02",
        })
        row["source_cents"] = "1"
        self.assertEqual(process(request_for(row, 1, scale="1/2")),
                         {"status": "STOP", "reason": "ROUNDED_PRICE_NOT_POSITIVE"})

    def test_unknown_preserves_all_empty_fields(self):
        row = projection("close", "UNKNOWN")
        self.assertEqual(process(request_for(row, None)), {"status": "UNKNOWN", "reason": "SOURCE_PRICE_UNKNOWN"})
        self.assertEqual(process(request_for(row, 200)), {"status": "STOP", "reason": "UNKNOWN_PROJECTION_HAS_PRICE"})
        self.assertEqual(process(request_for({**row, "m1_cents": "200"}, None))["status"], "STOP")
        self.assertEqual(process(request_for(projection("close"), None))["status"], "STOP")

    def test_wrong_role_future_date_and_mixed_state_are_refused(self):
        base = request_for(projection("close"), 200)
        for replacement in ({"date": "2030-01-05"}, {"phase": "execution"},
                            {"date": base["signal"]}, {"security_id": "SYNTHETIC.TWO"},
                            {"quantity": 0}, {"regime": 0}, {"regime": True}, {"scale": "1/0"},
                            {"nominal_cents": True}, {"nominal_cents": 200.0}, {"scale": "0"}):
            with self.subTest(replacement=replacement):
                self.assertEqual(process({**base, **replacement})["status"], "STOP")
        conditional = {**projection("conditional_close"), "status": "SCENARIO_ONLY"}
        self.assertEqual(process(request_for(conditional, 200)),
                         {"status": "STOP", "reason": "CONDITIONAL_REQUIRES_JOINT_ADMISSION"})
        self.assertEqual(process({**base, "row": [{"quantity": 0}]})["status"], "STOP")
        self.assertEqual(process({**base, "regime": "source"})["reason"], "SOURCE_REQUIRES_UNIT_SCALE")

    def test_same_cents_under_nonunit_scale_do_not_prove_origin(self):
        request = request_for({**projection("close"), "m0_cents": "200"}, 200, scale="1001/1000")
        answer = process(request)
        self.assertEqual(answer, {"status": "OK", "nominal_cents": 200, "cents": 200, "quote_usd": "2.00"})

    def test_absolute_import_and_json_exchange(self):
        spec = importlib.util.spec_from_file_location(
            "r74_project_absolute", Path(__file__).with_name("adapter.py").resolve()
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        data = json.loads(json.dumps(request_for(projection("execution"), 200)))
        self.assertEqual(module.process(data), process(data))


class SourceCheckTests(TestCase):
    def test_r59_takes_original_fields_first_and_unchanged(self):
        root = Path(__file__).resolve().parents[5]
        audited = synthetic_checks(root / SOURCE)
        rows = {row["case"]: row for row in audited["rows"]["synthetic_source_checks.csv"]}
        close = rows["VERIFIED_CLOSE"]
        self.assertEqual((close["raw_source_close_usd"], close["raw_admissible_close_usd"]), ("2.00", "2.00"))
        self.assertEqual(close["consumer_quote_usd"], "2.40")
        self.assertEqual(close["admitted_nominal_cents"], 200)
        self.assertEqual(close["raw_sha256_before"], close["raw_sha256_after"])
        raw_conflict = rows["SOURCE_PAIR_CONFLICT"]
        self.assertEqual((raw_conflict["source_status"], raw_conflict["source_reason"], raw_conflict["project_stage"]),
                         ("STOP", "CLOSE_VALUE_CONFLICT", "NOT_REACHED"))
        self.assertEqual(rows["PROJECTED_PRICE_AS_NOMINAL"]["project_reason"], "NOMINAL_CENTS_CONFLICT")
        self.assertEqual(rows["DOUBLE_TRANSFORMED_PROJECTION"]["project_reason"], "DERIVED_PRICE_CONFLICT")
        self.assertEqual(rows["SOURCE_UNKNOWN"]["project_stage"], "UNKNOWN")
        self.assertTrue(audited["summary"]["source_unchanged"])
