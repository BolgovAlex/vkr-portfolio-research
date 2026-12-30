import csv
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from api import DATED_UNIT, PRIMARY_CLOSE, evidence
from audit import QUEUE_FIELDS, _check_signal, analyze, requested_evidence
from observations import Need, _valid_fill
from run import CYCLE, run, summarize


def _session(**changes):
    return {
        "issue": "1", "date": "2020-03-02", "paths": "1", "reason": "PATH",
        "main": "24.37", "after": "1", "segment_start": "2018-01-03", "first_unknown": "",
        **changes,
    }


class EvidenceTests(unittest.TestCase):
    def test_api_import_and_outside_without_asserting_missing_price(self):
        spec = importlib.util.spec_from_file_location("r117_evidence_test", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        record = _session(paths="0", reason="OUTSIDE", main="", after="", segment_start="")
        self.assertEqual(module.evidence(record), {
            "reason": "OUTSIDE", "price_needed": None, "unit_needed": None,
            "outside": True, "distinguishing_fields": [],
        })

    def test_later_positive_price_and_factor_do_not_clear_unit_gap(self):
        for after in ("UNKNOWN", "2"):
            result = evidence(_session(reason="VALUATION", first_unknown="2020-02-28", after=after))
            self.assertIs(result["price_needed"], False)
            self.assertIs(result["unit_needed"], True)
            self.assertEqual(result["distinguishing_fields"], [DATED_UNIT])
        known = evidence(_session())
        self.assertIs(known["price_needed"], False)
        self.assertIs(known["unit_needed"], False)
        self.assertIsNone(evidence(_session(after="UNKNOWN"))["unit_needed"])

    def test_close_conflict_and_dual_gap_remain_distinct(self):
        conflict = evidence(_session(reason="CTA_VS_PATH", main=""))
        self.assertEqual(conflict["distinguishing_fields"], [PRIMARY_CLOSE])
        self.assertIs(conflict["unit_needed"], False)
        dual = evidence(_session(reason="NO_MARK", main="", first_unknown="2020-02-28", after="UNKNOWN"))
        self.assertEqual(dual["distinguishing_fields"], [PRIMARY_CLOSE, DATED_UNIT])

    def test_bad_structure_or_future_root_fails_closed(self):
        for record in (
            _session(main="0"), _session(after="2/0"), _session(date="20200302"),
            _session(reason="PATH_CONFLICT"), _session(first_unknown="2020-03-03"),
            _session(paths="0", reason="OUTSIDE"), _session(paths="3"), {},
        ):
            with self.subTest(record=record), self.assertRaises(ValueError):
                evidence(record)

    def test_signal_support_uses_directional_rounding_and_active_record(self):
        buy = Need("R70", 2020, "H", "ORDER_SIGNAL", 1, "2020-02-28", 8, limit_cents=106)
        sell = Need("R70", 2020, "H", "ORDER_SIGNAL", 1, "2020-02-28", -8, limit_cents=96)
        base = {"rows": "1", "ordinal": "15", "status": "CONDITIONAL", "mark_cents": "101", "compatibility": "MATCH"}
        can_buy = base | {"qty": "8", "limit_cents": "106"}
        can_sell = base | {"qty": "-8", "limit_cents": "96"}
        self.assertEqual(_check_signal(can_buy, buy), ("COMPATIBLE_SIGNAL_ONLY", 101, 106))
        self.assertEqual(_check_signal(can_sell, sell), ("COMPATIBLE_SIGNAL_ONLY", 101, 96))
        self.assertEqual(_check_signal(can_sell | {"rows": "2"}, sell)[0], "SIGNAL_MARK_UNKNOWN")
        self.assertEqual(_check_signal(can_sell | {"ordinal": "17"}, sell)[0], "SIGNAL_MARK_UNKNOWN")
        with self.assertRaises(ValueError):
            _check_signal(can_sell | {"qty": "8"}, sell)

    def test_fill_side_size_and_limit_must_match(self):
        self.assertTrue(_valid_fill(-7, -6, 99, 99))
        self.assertFalse(_valid_fill(-7, -6, 98, 99))
        self.assertFalse(_valid_fill(-7, 6, 99, 99))
        self.assertFalse(_valid_fill(-7, -8, 99, 99))
        self.assertFalse(_valid_fill(7, 7, None, 100))

    def test_queue_keeps_minimum_fields_and_book_links_in_dual_case(self):
        row = _session(reason="NO_MARK", main="", first_unknown="2020-02-28", after="UNKNOWN")
        key = (1, "2020-03-02")
        refs = [
            Need("R70", 2020, model, "POSITION_SIGNAL", *key, 100)
            for model in ("H", "M")
        ]
        existing = Need("R68", 2020, "B", "POSITION_CLOSE", *key, 50, native_cents=800)
        queue, links, earliest, dual = requested_evidence(
            {key: (row, evidence(row))}, {key: [*refs, refs[0], existing]}
        )
        self.assertEqual(len(queue), 2)
        self.assertEqual(len(links), 4)
        self.assertEqual({row["book_phase_links"] for row in queue}, {2})
        self.assertEqual({row["venue"] for row in queue}, {"UNKNOWN"})
        self.assertEqual({row["book"] for row in earliest}, {"H"})
        self.assertEqual({row["missing_field"] for row in earliest}, {DATED_UNIT, PRIMARY_CLOSE})
        self.assertEqual({row["reason_date"] for row in earliest}, {"2020-02-28", "2020-03-02"})
        self.assertEqual(dual, 1)


class PublishedCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = analyze(ROOT / CYCLE / "shared")
        cls.summary = summarize(ROOT, cls.result)

    def test_observed_denominators_stay_separate(self):
        self.assertEqual(self.summary["lookup_pairs"], 4511)
        self.assertEqual(self.summary["confirmed_phase_union_pairs"], 4420)
        self.assertEqual(self.summary["lookup_only_pairs"], 91)
        self.assertEqual(self.summary["lookup_only_zero_prior_origins"], 91)
        self.assertEqual([
            (row["version"], row["year"], row["issue_date_pairs"], row["distinct_field_needs"], row["book_phase_links"])
            for row in self.summary["version_year_needs"]
        ], [
            ("R68", 2020, 3519, 3861, 9116),
            ("R70", 2019, 439, 585, 1607),
            ("R70", 2020, 428, 575, 1710),
            ("R70", 2021, 462, 609, 1904),
        ])
        for row in self.result["phase_coverage"]:
            self.assertFalse(row["version"] == "R70" and row["phase"] in ("POSITION_CLOSE", "EARNED_RIGHT"))

    def test_pareto_no_direct_hits_and_unobserved_positions(self):
        pareto = self.summary["pareto"]
        self.assertEqual((pareto["roots"], pareto["priced_unit_unknown_pairs"]), (79, 298))
        self.assertEqual((pareto["top_groups"], pareto["top_priced_pairs"]), (15, 248))
        self.assertEqual((pareto["direct_priced_pairs"], pareto["top_direct_pairs"]), (0, 0))
        self.assertEqual(pareto["top_direct_root_dates"], 0)
        self.assertEqual(pareto["top_r70_unknown_pairs"], 168)
        unknown = self.summary["r70_positive_count_without_position_composition"]
        self.assertEqual((unknown["obstacle_pairs"], unknown["price_and_unit_if_held"]), (273, 72))
        self.assertTrue(all(row["direct_position_requirement"] == "UNKNOWN" for row in self.result["r70_unknown"]))

    def test_empty_necessary_queue_is_justified_by_phase_evidence(self):
        self.assertEqual(self.summary["price_or_unit_obstacle_pairs"], 1402)
        self.assertEqual(self.summary["observed_price_or_unit_obstacles"], 0)
        self.assertEqual(self.summary["two_fields_required_if_exposed_pairs"], 922)
        self.assertEqual(self.summary["confirmed_two_document_pairs"], 0)
        self.assertEqual(self.summary["observed_right_corrections"], 2)
        self.assertEqual(self.summary["queue"], [])
        self.assertEqual(self.summary["earliest_case_fields"], [])
        self.assertEqual(self.summary["wide_market_run"], "STOP")

    def test_saved_prices_and_r70_fill_linkage(self):
        self.assertEqual(self.summary["r70_link_checks"]["signals_verified"], 108)
        self.assertEqual(self.summary["r70_link_checks"]["verified_fills"], 1387)
        self.assertEqual(self.summary["r70_link_checks"]["full_quantities"], 1387)
        self.assertEqual(self.summary["r70_link_checks"]["orders_without_fill"], 25)
        self.assertEqual(self.summary["r68_link_checks"]["batches"], 36)
        self.assertEqual(self.summary["r68_link_checks"]["verified_fills"], 409)
        self.assertEqual(self.summary["r68_link_checks"]["orders_without_fill"], 22)
        status = {(row["version"], row["phase"]): row for row in self.summary["native_price_checks"]}
        self.assertEqual(status["R68", "POSITION_CLOSE"]["NUMERIC_AGREEMENT"], 7736)
        self.assertEqual(status["R68", "ORDER_CHECK"]["NUMERIC_AGREEMENT"], 431)
        self.assertTrue(all(row["PRIMARY_CHECK_IF_SUBSTITUTING"] == 0 for row in status.values()))

    def test_signal_support_addresses_and_distinct_next_phase(self):
        stats = self.summary["signal_support"]
        self.assertEqual(stats["compatible_issue_date_pairs"], 6)
        self.assertEqual(stats["matches_by_version"], {"R68": 4, "R70": 12})
        for row in self.result["signal_support"]:
            self.assertEqual(row["computed_limit_cents"], row["limit_cents"])
            self.assertGreater(row["next_session"], row["signal"])
            self.assertEqual(row["next_session_s04"], "PATH")
            self.assertEqual(row["execution_use"], "STOP")

    def test_written_outcomes_repeat_and_empty_queue_has_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            second = Path(temp) / "second"
            run(ROOT, first)
            run(ROOT, second)
            self.assertEqual(len(list(first.iterdir())), 12)
            for file in first.iterdir():
                self.assertEqual(file.read_bytes(), (second / file.name).read_bytes())
            with (first / "queue.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(tuple(reader.fieldnames or ()), QUEUE_FIELDS)
                self.assertEqual(list(reader), [])


if __name__ == "__main__":
    unittest.main()
