import json
import unittest
from copy import deepcopy
from pathlib import Path

from adapter import canonical_digest, process
from run import DAY, ISSUE, SIGNAL, apply_to_close, close_request, fixture_row, handoff, pinned_adapters, quote_request


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r75").is_dir())
MARK = f"closes/{SIGNAL}/{DAY}/{ISSUE}"
EXEC = f"execution/{SIGNAL}/{DAY}/{ISSUE}"


def known_quote():
    return {"nominal_cents": 10_000, "cents": 10_500}


def request_fixture():
    return {"op": "quote_map", "signal": SIGNAL, "date": DAY, "first": True,
            "closes": [fixture_row()], "execution": [fixture_row()],
            "projected": {"closes": {ISSUE: known_quote()}, "execution": {ISSUE: known_quote()}}}


class QuoteMapTests(unittest.TestCase):
    def test_exact_hashes_for_two_price_purposes(self):
        request = request_fixture()
        request["closes"][0]["synthetic_metadata"] = {"вес": 1}
        request["execution"][0]["synthetic_metadata"] = {"вес": 1.0}
        snapshot = deepcopy(request)
        result = process(request)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(set(result["mappings"]), {MARK, EXEC})
        for source, key in [("closes", MARK), ("execution", EXEC)]:
            mapping = result["mappings"][key]
            self.assertEqual(mapping, {**known_quote(), "row_sha256": canonical_digest(request[source][0])})
            self.assertRegex(mapping["row_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(result["mappings"][MARK]["row_sha256"], result["mappings"][EXEC]["row_sha256"])
        self.assertEqual(request, snapshot)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_unknown_phases_independent(self):
        for missing in [("closes",), ("execution",), ("closes", "execution")]:
            with self.subTest(missing=missing):
                request = request_fixture()
                for scope in missing:
                    request[scope][0]["admissible"] = "UNKNOWN"
                    request["projected"][scope][ISSUE] = None
                result = process(request)
                self.assertEqual(result["status"], "OK")
                for scope, key in [("closes", MARK), ("execution", EXEC)]:
                    self.assertEqual(result["mappings"][key] is None, scope in missing)

    def test_detect_backfill_and_missing_projection(self):
        request = request_fixture()
        request["execution"][0]["admissible"] = "UNKNOWN"
        self.assertEqual(process(request)["reason"], "UNKNOWN_SOURCE_HAS_PROJECTION")
        request["execution"][0]["admissible"] = "OK"
        request["projected"]["execution"][ISSUE] = None
        self.assertEqual(process(request)["status"], "UNKNOWN")
        del request["projected"]["execution"][ISSUE]
        self.assertEqual(process(request)["reason"], "PROJECTED_KEYS_CONFLICT")

    def test_check_full_source_before_any_derived_values(self):
        request = request_fixture()
        request["projected"]["closes"][ISSUE] = None
        request["execution"][0]["admissible_close_usd"] = "100.01"
        result = process(request)
        self.assertEqual((result["status"], result["reason"], result["key"]),
                         ("STOP", "SOURCE_NOMINAL_CONFLICT", EXEC))

    def test_parent_and_derived_must_match_each_other_across_phases(self):
        request = request_fixture()
        request["execution"][0].update(source_close_usd="100.01", admissible_close_usd="100.01")
        request["projected"]["execution"][ISSUE]["nominal_cents"] += 1
        self.assertEqual(process(request)["reason"], "NOMINAL_PHASE_CONFLICT")
        request = request_fixture()
        request["projected"]["execution"][ISSUE]["cents"] += 1
        self.assertEqual(process(request)["reason"], "PROJECTED_PHASE_CONFLICT")

    def test_malformed_price_and_non_json_source(self):
        for invalid in [True, "Infinity", "-0.00", "100.001", "", None]:
            with self.subTest(invalid=invalid):
                request = request_fixture()
                request["closes"][0]["source_close_usd"] = invalid
                self.assertEqual(process(request)["status"], "STOP")
        request = request_fixture()
        request["closes"][0]["other"] = float("nan")
        self.assertEqual(process(request)["reason"], "NONCANONICAL_SOURCE_ROW")
        for field in ["nominal_cents", "cents"]:
            request = request_fixture()
            request["closes"][0]["source_close_usd"] = "0.01"
            request["closes"][0]["admissible_close_usd"] = "0.01"
            request["execution"][0] = deepcopy(request["closes"][0])
            request["projected"]["closes"][ISSUE] = {"nominal_cents": 1, "cents": 1}
            request["projected"]["closes"][ISSUE][field] = True
            self.assertEqual(process(request)["status"], "STOP")

    def test_full_scope_first_and_no_execution_after_first(self):
        request = request_fixture()
        request["execution"][0]["security_id"] = "SYNTHETIC_02"
        self.assertEqual(process(request)["reason"], "FIRST_SESSION_KEYS_CONFLICT")
        request = request_fixture()
        request["execution"].append(deepcopy(request["execution"][0]))
        self.assertEqual(process(request)["reason"], "DUPLICATE_SOURCE_KEY")
        request = request_fixture()
        request["first"] = False
        self.assertEqual(process(request)["reason"], "EXECUTION_OUTSIDE_FIRST_SESSION")
        request["execution"].clear()
        request["projected"]["execution"].clear()
        self.assertEqual(set(process(request)["mappings"]), {MARK})
        request["projected"]["execution"][ISSUE] = None
        self.assertEqual(process(request)["reason"], "PROJECTED_KEYS_CONFLICT")
        request["closes"].clear()
        self.assertEqual(process(request)["reason"], "EMPTY_CLOSES")

    def test_request_keys_date_and_flag(self):
        request = request_fixture()
        request["execution"][0]["date"] = "2030-01-05"
        self.assertEqual(process(request)["reason"], "SOURCE_OUTSIDE_REQUESTED_DATE")
        request = request_fixture()
        request["first"] = 1
        self.assertEqual(process(request)["reason"], "EXPECTED_FIRST_FLAG")
        request = request_fixture()
        request["date"] = "2030-1-04"
        self.assertEqual(process(request)["reason"], "INVALID_SESSION_DATE")
        request = request_fixture()
        del request["first"]
        self.assertEqual(process(request)["status"], "UNKNOWN")
        request["positions"] = {}
        self.assertEqual(process(request)["status"], "STOP")


class HandoffTests(unittest.TestCase):
    def test_source_projection_and_receiver_on_single_close(self):
        example, rows, audit = handoff(REPO)
        self.assertEqual(process(example["request"]), example["response"])
        self.assertEqual([row["r58_status"] for row in rows], ["OK", "UNKNOWN", "OK", "STOP"])
        self.assertEqual((rows[0]["mark_cents"], rows[0]["execution_cents"], rows[0]["filled_shares"],
                          rows[0]["fee_micro"]), (10_500, 10_500, 2, 63_000))
        self.assertEqual(rows[1]["map_nulls"], 1)
        self.assertEqual(rows[1]["reason"], "SYNTHETIC_EXECUTION_PRICE_MISSING")
        self.assertEqual((rows[2]["mark_cents"], rows[2]["execution_cents"]), (10_000, 10_000))
        self.assertEqual([row["key"] for row in audit], [MARK, EXEC] * 4)
        self.assertEqual((audit[-1]["status"], audit[-1]["nominal_cents"], audit[-1]["cents"],
                          audit[-1]["reason"]), ("STOP", 10_000, None, "SOURCE_ROW_HASH_CONFLICT"))
        self.assertNotEqual(audit[-1]["expected_sha256"], audit[-1]["actual_sha256"])

    def test_standard_r58_check_first_and_restoration(self):
        with pinned_adapters(REPO) as (r59, r74, r58):
            request = quote_request(r59, r74, "21/20", False)
            mappings = process(request)["mappings"]
            close = close_request(request)
            ordinary = r58.close_cents
            self.assertEqual(r58.process(close)["prices_cents"][ISSUE], 10_000)
            result, _ = apply_to_close(r58, close, mappings)
            self.assertEqual(result["prices_cents"][ISSUE], 10_500)
            self.assertIs(r58.close_cents, ordinary)
            self.assertEqual(r58.process(close)["prices_cents"][ISSUE], 10_000)

            close["execution"][0]["unit"] = "synthetic_wrong_unit"
            result, checks = apply_to_close(r58, close, mappings)
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(checks[-1]["reason"], "CONTRADICTORY_CLOSE_EVIDENCE")
            self.assertIsNone(checks[-1]["nominal_cents"])
            self.assertEqual(checks[-1]["actual_sha256"], "")
            self.assertIs(r58.close_cents, ordinary)

    def test_cannot_bypass_key_or_nominal_between_map_and_receiver(self):
        with pinned_adapters(REPO) as (r59, r74, r58):
            request = quote_request(r59, r74, "21/20", False)
            mappings = process(request)["mappings"]
            close = close_request(request)
            del mappings[EXEC]
            result, _ = apply_to_close(r58, close, mappings)
            self.assertEqual(result["issues"][0], {"key": EXEC, "reason": "PRICE_MAPPING_KEY_CONFLICT"})
            mappings = process(request)["mappings"]
            mappings[EXEC]["nominal_cents"] += 1
            result, _ = apply_to_close(r58, close, mappings)
            self.assertEqual(result["issues"][0], {"key": EXEC, "reason": "SOURCE_NOMINAL_CONFLICT"})


if __name__ == "__main__":
    unittest.main()
