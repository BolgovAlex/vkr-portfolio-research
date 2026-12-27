import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import fixture
import run


ROOT = Path(__file__).resolve().parents[5]


def expected_digest(rows):
    data = json.dumps(rows, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
    return sha256(data).hexdigest()


def reversed_keys(value):
    if isinstance(value, dict):
        return {key: reversed_keys(value[key]) for key in reversed(value)}
    if isinstance(value, list):
        return [reversed_keys(item) for item in value]
    return value


class ComparePrefix(unittest.TestCase):
    def test_isolated_import_full_structure_and_hashes(self):
        source = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r75_absolute_test", source)
        module = importlib.util.module_from_spec(spec)
        cwd = Path.cwd()
        spec.loader.exec_module(module)
        self.assertEqual(cwd, Path.cwd())
        call = fixture.request_for()
        call["prefix"]["rows"][0]["payload"]["verification"]["note"] = "вымышленный вход"
        call["year_start"]["rows"][0]["payload"]["verification"]["note"] = "вымышленный вход"
        original = deepcopy(call)
        with patch("builtins.open", side_effect=AssertionError("adapter opened file")):
            answer = module.process(call)
        self.assertEqual(call, original)
        rows = call["prefix"]["rows"]
        self.assertEqual(answer, {"status": "OK", "equal": True, "rows": 24, "january_sha256": expected_digest(rows[:22]),
                                  "through_feb03_sha256": expected_digest(rows)})

    def test_january_boundary_does_not_include_same_date_second_decision(self):
        call = fixture.request_for()
        original = adapter.process(call)
        rows = call["prefix"]["rows"]
        self.assertEqual((rows[21]["date"], rows[21]["kind"], rows[22]["date"], rows[22]["kind"]),
                         ("2020-01-31", "session", "2020-01-31", "decision"))
        for side in ("prefix", "year_start"):
            call[side]["rows"][22]["payload"]["verification"]["extra_confirmed"] = True
        edited = adapter.process(call)
        self.assertEqual(edited["status"], "OK")
        self.assertEqual(original["january_sha256"], edited["january_sha256"])
        self.assertNotEqual(original["through_feb03_sha256"], edited["through_feb03_sha256"])

    def test_sort_only_object_keys_never_orders(self):
        call = fixture.request_for()
        before = adapter.process(call)
        call["year_start"] = reversed_keys(call["year_start"])
        self.assertEqual(adapter.process(call), before)
        call["year_start"]["rows"][0]["payload"]["packet"]["orders"].reverse()
        response = adapter.process(call)
        self.assertEqual((response["status"], response["row_index"]), ("STOP", 0))

    def test_json_numbers_and_non_json_are_distinguished(self):
        for left, right in ((1, 1.0), (False, 0), ("1", 1), (float("nan"), float("nan")), ({1: "x"}, {"1": "x"})):
            with self.subTest(left=left, right=right):
                call = fixture.request_for()
                for side, value in (("prefix", left), ("year_start", right)):
                    call[side]["rows"][10]["payload"]["market"]["unfiltered"] = value
                result = adapter.process(call)
                self.assertEqual((result["status"], result["row_index"]), ("STOP", 10))
                self.assertTrue(result["reason"])

    def test_short_logs_and_tail_are_stopped_at_the_boundary(self):
        call = fixture.request_for()
        for side in ("prefix", "year_start"):
            del call[side]["rows"][-2:]
        result = adapter.process(call)
        self.assertEqual((result["status"], result["row_index"]), ("STOP", 22))
        call = fixture.request_for()
        call["year_start"]["rows"].append(object())
        result = adapter.process(call)
        self.assertEqual((result["status"], result["row_index"]), ("STOP", 24))
        self.assertIn("за границей", result["reason"])
        call = fixture.request_for()
        call["prefix"]["rows"][11]["payload"]["advance"]["earned_micro"] = 1
        del call["year_start"]["rows"][-1]
        result = adapter.process(call)
        self.assertEqual((result["status"], result["row_index"]), ("STOP", 11))

    def test_fixed_calendar_identity_and_exact_row_shapes(self):
        call = fixture.request_for()
        call["dates"][8], call["dates"][9] = call["dates"][9], call["dates"][8]
        result = adapter.process(call)
        self.assertEqual((result["status"], result["key"]), ("STOP", "dates/8"))
        for path, value in (("model", "H"), ("regime", "2"), ("regime", 1), ("stage", "prefix")):
            call = fixture.request_for()
            call["year_start"][path] = value
            self.assertEqual(adapter.process(call)["status"], "STOP")
        call = fixture.request_for()
        rows = call["year_start"]["rows"]
        rows[21], rows[22] = rows[22], rows[21]
        self.assertEqual(adapter.process(call)["row_index"], 21)
        for field, value in (("market", {}), ("orders", {}), ("extra", [])):
            call = fixture.request_for()
            call["year_start"]["rows"][3]["payload"][field] = value
            self.assertEqual(adapter.process(call)["row_index"], 3)
        call = fixture.request_for()
        call["prefix"]["rows"][4]["service_time"] = True
        self.assertEqual(adapter.process(call)["row_index"], 4)


class SyntheticControl(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = fixture.request_for()
        cls.rows = cls.request["prefix"]["rows"]
        cls.effects = fixture.same_nav_examples(fixture.account_from(cls.rows[-1]))
        cls.detections = fixture.detection_checks(cls.request)

    def test_fixture_lines_are_separately_generated_and_balanced(self):
        other = self.request["year_start"]["rows"]
        self.assertEqual(self.rows, other)
        self.assertTrue(all(left is not right for left, right in zip(self.rows, other, strict=True)))
        self.assertTrue(all(fixture.account_from(row)["nav_micro"] == fixture.balance(fixture.account_from(row)) for row in self.rows))
        end = fixture.account_from(self.rows[-1])
        self.assertEqual(end["nav_micro"], 101_049_970_000)
        self.assertEqual(end["rights"][0]["amount_micro"], 180_000_000)
        self.assertEqual(end["unsettled"][0]["amount_micro"], 10_096_970_000)
        refused = self.rows[1]["payload"]["market"]["fills"][1]
        self.assertEqual((refused["filled"], refused["fee_micro"]), (0, 0))

    def test_exact_effect_at_one_next_operation(self):
        evidence = {r["case"]: r for r in self.effects}
        self.assertEqual((evidence["CASH"]["filled_reference"], evidence["CASH"]["filled_alternative"]), (94, 95))
        self.assertEqual(evidence["CASH"]["reserve_requested_micro"], 9_977_992_500)
        self.assertEqual(evidence["CASH"]["payment_flow_delta_micro"], -100_030_000)
        self.assertEqual((evidence["DECISION"]["filled_reference"], evidence["DECISION"]["filled_alternative"]), (10, 0))
        self.assertEqual([(r["nav_delta_micro"], r["nav_delta_fraction_of_initial"]) for r in self.effects],
                         [(-30_000, "-3/10000000"), (-30_000_000, "-3/10000"), (315_000, "63/20000000")])

    def test_matrix_checks_every_row_and_shared_future_limit(self):
        self.assertEqual(len(self.detections), 53)
        for name in ("SINGLE_NAV", "SINGLE_NON_NAV"):
            rows = [r for r in self.detections if r["case"] == name]
            self.assertEqual({r["first_different_row"] for r in rows}, set(range(1, 25)))
            self.assertTrue(all(r["full_status"] == "STOP" for r in rows))
        totals = run.test_counts(self.detections)
        self.assertEqual([tuple(totals[name][k] for k in ("terminal_nav_detected", "nav_series_detected", "full_prefix_detected"))
                          for name in totals], [(1, 24, 24), (0, 0, 24), (0, 1, 4), (0, 0, 0)])
        self.assertEqual(self.detections[-1]["full_status"], "OK")

    def test_byte_repeat_and_published_example(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one", Path(temp) / "two"
            for path in (one, two):
                status = run.run(ROOT, path)
                self.assertEqual((status["status"], status["decision_calls"], status["trading_runs"], status["authorization"]),
                                 ("OK", 0, 0, "NOT_GRANTED"))
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            saved = json.loads((one / "example.json").read_bytes())
            self.assertEqual(adapter.process(saved["request"]), saved["response"])
            with (one / "detections.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 53)

    def test_missing_and_changed_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            path = root / run.INVENTORY
            path.parent.mkdir(parents=True)
            path.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
