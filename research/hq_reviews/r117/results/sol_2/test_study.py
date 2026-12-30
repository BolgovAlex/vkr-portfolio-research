from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import need, need_fresh_entry
from run import load_tables, write_result
from study import analyze, phase


ROOT = Path(__file__).resolve().parents[5]


def session(**updates):
    return dict({"date": "2020-06-02", "paths": "1", "reason": "PATH", "main": "10",
                 "cta_first": "10", "segment_start": "2020-06-01", "first_unknown": "",
                 "split": "1", "after": "1"}, **updates)


class NeedTests(unittest.TestCase):
    def test_zero_and_unknown_are_distinct(self):
        self.assertEqual(need(0, {}), dict(needed=False, main_ready=True, cta_ready=True, reason="NO_POSITION"))
        self.assertEqual(need(None, {}), dict(needed=None, main_ready=None, cta_ready=None,
                                             reason="QUANTITY_UNKNOWN"))

    def test_missing_path_does_not_assert_unknown_price_in_book(self):
        row = session(paths="0", reason="OUTSIDE", main="", cta_first="", segment_start="", split="", after="")
        self.assertEqual(need(4, row), dict(needed=True, main_ready=None, cta_ready=None, reason="OUTSIDE"))

    def test_hypotheses_remain_separate(self):
        row = session(paths="2", reason="PATH_CONFLICT", main="", cta_first="9.93")
        result = need(4, row)
        self.assertIsNone(result["main_ready"])
        self.assertIs(result["cta_ready"], True)
        self.assertEqual(result["reason"], "PATH_CONFLICT")

    def test_price_does_not_reset_unresolved_unit(self):
        for row in (session(first_unknown="2020-06-01"), session(after=""), session(split="UNKNOWN")):
            with self.subTest(row=row):
                self.assertEqual(need(4, row), dict(needed=True, main_ready=None,
                                                    cta_ready=None, reason="UNIT_UNKNOWN"))
                self.assertIsNone(need_fresh_entry(4, row)["main_ready"])
        self.assertIs(need(4, session(first_unknown="2020-06-03"))["main_ready"], True)

    def test_segment_start_requires_fresh_entry_proof(self):
        row = session(segment_start="2020-06-02")
        self.assertEqual(need(4, row)["reason"], "SEGMENT_START")
        self.assertIsNone(need(4, row)["cta_ready"])
        self.assertEqual(need_fresh_entry(4, row),
                         dict(needed=True, main_ready=True, cta_ready=True, reason="READY"))

    def test_structure_is_validated(self):
        for qty, row in ((-1, session()), (True, session()), (4, session(main="0")),
                         (4, session(paths=1.0)), (4, session(paths="0")), (4, session(date="2020-6-2"))):
            with self.subTest(qty=qty, row=row), self.assertRaises(ValueError):
                need(qty, row)

    def test_all_phases(self):
        self.assertEqual([phase(a, b) for a, b in ((2, 1), (0, 1), (1, 0), (0, 0), (None, 0))],
                         ["HELD", "ENTRY", "EXIT", "ZERO", "UNKNOWN"])


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = load_tables(ROOT)
        cls.result = analyze(cls.tables)

    def change(self, table, selector, **updates):
        rows = self.tables[table]
        picked = [i for i, row in enumerate(rows) if all(row[k] == v for k, v in selector.items())]
        self.assertEqual(len(picked), 1)
        clone = list(rows)
        if updates:
            clone[picked[0]] = dict(clone[picked[0]], **updates)
        else:
            del clone[picked[0]]
        return dict(self.tables, **{table: clone})

    def test_r68_reconciles_every_value_and_position_transition(self):
        dates = self.result["r68_dates"]
        self.assertEqual(len(dates), 759)
        self.assertTrue(all(row["stock_micro"] == row["reconstructed_micro"] ==
                            row["main_stock_micro"] == row["cta_stock_micro"] for row in dates))
        self.assertTrue(all(row["quantity_status"] == "OK" for row in dates))
        self.assertEqual(Counter(row["phase"] for row in self.result["r68_positions"]),
                         dict(HELD=7579, ENTRY=157, EXIT=126, ZERO=14))
        joint = {row["scenario"]: row for row in self.result["coverage"]
                 if row["group"] == "ALL" and row["version"] == "R68"}
        self.assertEqual((joint["MAIN"]["prefix"], joint["MAIN"]["prefix_end"]), (253, "2020-12-30"))
        self.assertEqual((joint["MAIN_WITHOUT_ENTRY_PROOF"]["prefix"],
                          joint["MAIN_WITHOUT_ENTRY_PROOF"]["first_limit"]), (169, "2020-09-01"))
        self.assertEqual({(row["model"], row["date"], row["issue"], row["quantity"]) for row in self.result["fresh_entries"]},
                         {("B", "2020-09-01", "41", 96), ("H", "2020-10-01", "258", 80),
                          ("B", "2020-10-01", "258", 103), ("M", "2020-10-01", "258", 80)})

    def test_r70_is_only_signals_and_outside_has_no_prior_positions(self):
        rows = self.result["r70_signals"]
        self.assertEqual(len(rows), 108)
        self.assertTrue(all(row["composition_status"] == row["main_status"] == row["cta_status"] == "OK" for row in rows))
        self.assertEqual(sum(row["own_status"] == "UNKNOWN" for row in rows), 99)
        outside = self.result["outside_signals"]
        self.assertEqual(Counter(row["version"] for row in outside), dict(R68=6, R70=18))
        self.assertEqual(len({(row["issue"], row["signal"]) for row in outside}), 6)
        self.assertTrue(all(row["prior_position"] == 0 and row["needed"] is False
                            and row["saved_signal_price"] == "UNKNOWN" for row in outside))

    def test_signal_count_gap_blocks_coverage_without_turning_it_into_zero(self):
        tables = self.change("r70_positions", dict(year="2019", model="H", signal="2019-01-31", issue="81"))
        result = analyze(tables)
        row = next(row for row in result["r70_signals"]
                   if (row["year"], row["model"], row["signal"]) == ("2019", "H", "2019-01-31"))
        self.assertEqual(row["observed_positive"] + 1, row["expected_positive"])
        self.assertEqual(row["composition_status"], "UNKNOWN")
        self.assertEqual(row["main_status"], "UNKNOWN")
        joint = next(row for row in result["coverage"]
                     if (row["version"], row["year"], row["group"], row["scenario"]) == ("R70", "2019", "ALL", "MAIN"))
        self.assertEqual((joint["first_limit"], joint["prefix"]), ("2019-01-31", 1))

    def test_outside_on_positive_synthetic_snapshot_stays_unknown(self):
        tables = self.change("r70_daily", dict(year="2019", model="H", date="2019-10-31"),
                             position_count=str(1 + int(next(
                                 row["position_count"] for row in self.tables["r70_daily"]
                                 if (row["year"], row["model"], row["date"]) == ("2019", "H", "2019-10-31")
                             ))))
        tables["r70_positions"] = tables["r70_positions"] + [
            dict(year="2019", model="H", signal="2019-10-31", issue="22", position="2"),
        ]
        result = analyze(tables)
        row = next(row for row in result["outside_signals"]
                   if (row["version"], row["model"], row["issue"]) == ("R70", "H", "22"))
        self.assertEqual((row["prior_position"], row["needed"], row["saved_signal_price"]), (2, True, "UNKNOWN"))
        failure = next(row for row in result["first_limits"] if
                       (row["version"], row["group"], row["scenario"], row["issue"]) == ("R70", "H", "MAIN", "22"))
        self.assertEqual((failure["date"], failure["reason"]), ("2019-10-31", "OUTSIDE"))

    def test_unexplained_carry_is_stop_despite_matching_stock(self):
        target = dict(model="H", date="2020-01-03", issue="99")
        tables = self.change("r68_lots", target, prior="82")
        result = analyze(tables)
        row = next(row for row in result["r68_dates"] if (row["model"], row["date"]) == ("H", "2020-01-03"))
        self.assertEqual((row["quantity_status"], row["stock_status"]), ("STOP", "OK"))
        self.assertEqual(row["reconstructed_micro"], row["stock_micro"])
        issue = next(row for row in result["first_limits"] if
                     (row["version"], row["group"], row["scenario"]) == ("R68", "H", "MAIN"))
        self.assertEqual((issue["date"], issue["issue"], issue["saved_price"], issue["reason"], issue["status"]),
                         ("2020-01-03", "99", "KNOWN", "UNEXPLAINED_CARRY", "STOP"))

    def test_unit_gap_persists_past_next_price_for_a_carried_position(self):
        tables = self.change("session", dict(issue="99", date="2020-01-03"), segment_start="2020-01-03")
        result = analyze(tables)
        affected = {row["date"]: row for row in result["r68_positions"] if (row["issue"], row["model"]) == ("99", "H")}
        self.assertEqual(affected["2020-01-03"]["quote_reason"], "SEGMENT_START")
        self.assertEqual(affected["2020-01-06"]["quote_reason"], "UNIT_CARRY_UNKNOWN")
        self.assertIsNone(affected["2020-01-06"]["main_ready"])

    def test_price_hypothesis_restores_only_that_scenario(self):
        tables = self.change("session", dict(issue="99", date="2020-01-03"), main="", reason="PATH_CONFLICT")
        result = analyze(tables)
        row = next(row for row in result["r68_dates"] if (row["model"], row["date"]) == ("H", "2020-01-03"))
        self.assertEqual((row["main_status"], row["cta_status"], row["stock_status"]), ("UNKNOWN", "OK", "OK"))
        self.assertEqual(row["cta_stock_micro"], row["stock_micro"])

    def test_missing_lookup_or_duplicate_batch_is_structural(self):
        tables = self.change("session", dict(issue="99", date="2020-01-02"))
        with self.assertRaisesRegex(ValueError, "обязательного ключа"):
            analyze(tables)
        tables = dict(self.tables, r68_batches=[*self.tables["r68_batches"], self.tables["r68_batches"][0]])
        with self.assertRaisesRegex(ValueError, "Дубликат"):
            analyze(tables)

    def test_writes_stop_and_unknown_in_normal_output(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "output"
            write_result(ROOT, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["restrictions"]["strict_FE_calendar"], "STOP")
            self.assertEqual(summary["restrictions"]["r70_daily_holdings"], "UNKNOWN")
            self.assertEqual(summary["r68"]["main_equals_own"], 759)
            section = (out / "section.md").read_text(encoding="utf-8")
            self.assertIn("9353,28 USD", section)
            self.assertIn("2020-08-31", section)
