"""Авторские проверки предложений цены и синтетического стыка с оценкой"""

import csv
from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import unittest

from adapter import propose, validate_packet


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
SIGNAL = "2020-01-02"
SESSION = "2020-01-03"
ISSUE = "SYNTHETIC.AAA"
SCENARIO = "PLAN_CLOSE_3"


def canonical_hash(row):
    encoded = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def synthetic_request(path="nominal"):
    original = {
        "signal": SIGNAL,
        "date": SESSION,
        "security_id": ISSUE,
        "source_rows": "1",
        "source_status": "conditional_nominal_vendor_close",
        "source_close_usd": "53.6",
        "share_factor_from_anchor": "1.0",
        "cash_failure": "true",
        "basis_failure": "false",
        "unit": "USD",
        "unit_evidence": "nominal_close_candidate_usd",
        "admissible": "UNKNOWN",
        "admissible_close_usd": "",
        "reason": "CASH_FAILURE",
    }
    assumption = {
        "scenario": SCENARIO,
        "scope": "SCENARIO_ONLY",
        "authorization": "NOT_GRANTED",
        "signal": SIGNAL,
        "date": SESSION,
        "security_id": ISSUE,
        "v1_security_id": "SYNTHETIC.V1.AAA",
        "symbol": "AAA",
        "currency": "USD",
        "security_class": "COMMON",
        "historical_share_usd": "0.61",
        "nominal_close_usd": "53.6",
        "scheduled": "2020-01-11",
        "close_sha256": canonical_hash(original),
        "event_sha256": canonical_hash({"synthetic": "event"}),
        "terms_row_sha256": canonical_hash({"synthetic": "terms"}),
    }
    return {
        "scenario": SCENARIO,
        "path": path,
        "signal": SIGNAL,
        "date": SESSION,
        "security_id": ISSUE,
        "original": original,
        "assumption": assumption,
    }


def synthetic_market_request(closing_row):
    return {
        "op": "close",
        "model": "H",
        "signal": SIGNAL,
        "date": SESSION,
        "days": [SESSION],
        "account": {
            "model": "H",
            "date": SIGNAL,
            "cash_micro": 100_000_000,
            "nav_micro": 201_000_000,
            "stock": {ISSUE: 2},
            "marks_cents": {ISSUE: 5050},
            "rights": [],
            "unsettled": [],
        },
        "orders": [],
        "closes": [closing_row],
        "execution": [],
        "settlement": [],
    }


def load_market_close():
    spec = importlib.util.spec_from_file_location(
        "r61_test_pinned_close", REPO / "research/hq_reviews/r58/results/sol_4/adapter.py",
    )
    if spec is None or spec.loader is None:
        raise AssertionError("Не найден закрепленный адаптер закрытия")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.process


def market_packet():
    root = REPO / "research/hq_reviews"
    scenario = json.loads((root / "r61/scenario.json").read_text(encoding="utf-8"))
    columns = ("signal", "date", "security_id")
    wanted = {tuple(row[name] for name in columns) for row in scenario["rows"]}
    originals = {}
    with (root / "r25/results/terra_a/closes.csv").open(newline="", encoding="utf-8") as file:
        reader = csv.reader(file)
        header = next(reader)
        indexes = tuple(header.index(name) for name in columns)
        for values in reader:
            key = tuple(values[index] for index in indexes)
            if key in wanted:
                if key in originals:
                    raise AssertionError("Повтор целевого закрытия в описи")
                originals[key] = dict(zip(header, values, strict=True))
    if originals.keys() != wanted:
        raise AssertionError("Неполный срез целевых закрытий")
    requests = []
    for path in ("nominal", "zero"):
        for row in scenario["rows"]:
            key = tuple(row[name] for name in columns)
            requests.append({
                "scenario": SCENARIO,
                "path": path,
                **{name: row[name] for name in columns},
                "original": deepcopy(originals[key]),
                "assumption": deepcopy(row),
            })
    return requests


class PriceProposalTests(unittest.TestCase):
    def assert_refusal(self, result, status):
        self.assertEqual(result["status"], status)
        self.assertNotIn("changes", result)
        self.assertNotIn("proposals", result)
        self.assertTrue(result["issues"])
        for issue in result["issues"]:
            self.assertTrue(issue["key"])
            self.assertTrue(issue["reason"])

    def test_exact_changes_hashes_and_immutability_for_both_paths(self):
        for path in ("nominal", "zero"):
            with self.subTest(path=path):
                request = synthetic_request(path)
                before = deepcopy(request)
                result = propose(request)
                self.assertEqual(request, before)
                self.assertEqual(result, {
                    "status": "OK",
                    "scope": "SCENARIO_ONLY",
                    "authorization": "NOT_GRANTED",
                    "key": f"{SIGNAL}/{SESSION}/{ISSUE}",
                    "original_sha256": canonical_hash(before["original"]),
                    "assumption_sha256": canonical_hash(before["assumption"]),
                    "changes": {
                        "cash_failure": "false",
                        "admissible": "OK",
                        "admissible_close_usd": "53.6",
                        "reason": "",
                    },
                })

    def test_original_and_assumption_conflicts_stop(self):
        for edits in (
            {"basis_failure": "true"},
            {"share_factor_from_anchor": "2.0"},
            {"unit": "EUR"},
            {"source_status": "adjusted_close"},
            {"source_rows": "2"},
            {"source_close_usd": "53.61"},
            {"admissible": "OK"},
        ):
            with self.subTest(edits=edits):
                request = synthetic_request()
                request["original"].update(edits)
                request["assumption"]["close_sha256"] = canonical_hash(request["original"])
                self.assert_refusal(propose(request), "STOP")

        for edits in (
            {"close_sha256": "0" * 64},
            {"scheduled": "2020-01-01"},
            {"security_id": "SYNTHETIC.DIFFERENT"},
            {"currency": "EUR"},
        ):
            with self.subTest(edits=edits):
                request = synthetic_request()
                request["assumption"].update(edits)
                self.assert_refusal(propose(request), "STOP")

    def test_market_packet_is_complete_and_preserves_receipts_in_both_paths(self):
        requests = market_packet()
        before = deepcopy(requests)
        result = validate_packet(requests)
        self.assertEqual(requests, before)
        self.assertEqual(
            (result["status"], result["scope"], result["authorization"]),
            ("OK", "SCENARIO_ONLY", "NOT_GRANTED"),
        )
        expected = {
            (request["path"], "/".join(request[name] for name in ("signal", "date", "security_id"))): request
            for request in before
        }
        prepared = {(item["path"], item["proposal"]["key"]): item["proposal"] for item in result["proposals"]}
        self.assertEqual(len(result["proposals"]), 6)
        self.assertEqual(prepared.keys(), expected.keys())
        for key, proposal in prepared.items():
            request = expected[key]
            self.assertEqual(proposal["authorization"], "NOT_GRANTED")
            self.assertEqual(proposal["original_sha256"], canonical_hash(request["original"]))
            self.assertEqual(proposal["assumption_sha256"], canonical_hash(request["assumption"]))
            self.assertEqual(proposal["changes"]["admissible_close_usd"], request["original"]["source_close_usd"])
            self.assertEqual(set(proposal["changes"]), {"cash_failure", "admissible", "admissible_close_usd", "reason"})

    def test_missing_duplicate_and_conflicting_market_packet_are_refused(self):
        requests = market_packet()
        self.assert_refusal(validate_packet(requests[:-1]), "UNKNOWN")
        self.assert_refusal(validate_packet([*requests, deepcopy(requests[0])]), "STOP")

        changed = deepcopy(requests)
        changed[-1]["assumption"]["scheduled"] = "2021-01-11"
        self.assert_refusal(validate_packet(changed), "STOP")

    def test_self_consistent_repricing_of_both_market_paths_is_refused(self):
        requests = market_packet()
        issue = requests[0]["security_id"]
        date = requests[0]["date"]
        for request in requests:
            if request["security_id"] == issue and request["date"] == date:
                request["original"]["source_close_usd"] = "51.25"
                request["assumption"]["nominal_close_usd"] = "51.25"
                request["assumption"]["close_sha256"] = canonical_hash(request["original"])
        self.assert_refusal(validate_packet(requests), "STOP")

    def test_live_close_accepts_synthetic_nominal_basis_only(self):
        market_close = load_market_close()
        request = synthetic_request()
        original = request["original"]
        before = deepcopy(request)
        self.assertEqual(market_close(synthetic_market_request(original))["status"], "UNKNOWN")

        proposal = propose(request)
        self.assertEqual(proposal["status"], "OK")
        patched = {**original, **proposal["changes"]}
        accepted = market_close(synthetic_market_request(patched))
        self.assertEqual(accepted["status"], "OK")
        self.assertEqual(accepted["prices_cents"], {ISSUE: 5360})
        self.assertEqual(accepted["fills"], [])

        damaged = {**patched, "share_factor_from_anchor": "2"}
        result = market_close(synthetic_market_request(damaged))
        self.assertEqual(result["status"], "STOP")
        self.assertNotIn("prices_cents", result)
        self.assertTrue(result["issues"])
        self.assertEqual(request, before)


if __name__ == "__main__":
    unittest.main()
