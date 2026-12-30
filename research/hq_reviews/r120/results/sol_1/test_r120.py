import csv
import json
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from api import apply_conversion, convert, patches_known_by, resolve_terms
from run import BASE, BOUNDS, CONVERSIONS, _read, calculate, verify_inputs, write_result


ROOT = Path(__file__).resolve().parents[5]


class ConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = ROOT / BASE / "shared"
        cls.terms = _read(source / "conversions.csv", CONVERSIONS)
        cls.bounds = _read(source / "bounds.csv", BOUNDS)

    def case(self, symbol):
        term = next(row for row in self.terms.values() if row["issue"].startswith(symbol + "-"))
        return term, self.bounds[term["event_id"]]

    def patch(self, term, field, old, new, **metadata):
        raw = dict(
            case_id=term["event_id"], field=field, old=old, new=new, unit="date", status="DOCUMENTED",
            evidence_id="TEST-SYNTHETIC", known_at="UNKNOWN", scope="RETROSPECTIVE",
        )
        return raw | metadata

    def account(self, term, quantity=1):
        return dict(positions={term["issue"]: quantity}, available={}, free_cash=Fraction("100"))

    def test_before_does_not_infer_old_trading_availability(self):
        twx, bounds = self.case("TWX")
        before = convert(twx, bounds, "2001-01-10", 1, None, [])
        self.assertEqual((before["state"], before["cash_claim"], before["fraction_claim"]), ("BEFORE", 0, 0))
        self.assertIsNone(before["old_available"])
        self.assertEqual(convert(twx, bounds, "2001-01-10", 0, None, [])["old_available"], 0)

    def test_halt_and_close_patch_leave_historical_economic_boundary(self):
        het, bounds = self.case("HET")
        start = het["gap"]
        patches = [
            self.patch(het, "inactive_from", "UNKNOWN", start),
            self.patch(het, "gap_close_usd", "UNKNOWN", "85.01", unit="USD per old share"),
        ]
        result = convert(het, bounds, start, 1, None, patches)
        self.assertEqual((result["state"], result["old_available"], result["free_cash_delta"]), ("PENDING", 0, 0))
        self.assertIsNone(result["cash_claim"])
        self.assertEqual(convert(het, bounds, "2008-01-29", 1, None, patches)["cash_claim"], 90)

    def test_cash_right_is_independent_of_stock_delivery_and_free_cash(self):
        imnx, bounds = self.case("IMNX")
        effect = convert(imnx, bounds, imnx["gap"], 3, None, [])
        self.assertEqual((effect["cash_claim"], effect["whole_claim"], effect["fraction_claim"]),
                         (Fraction("13.50"), 1, Fraction("0.32")))
        self.assertEqual((effect["old_available"], effect["successor_available_delta"], effect["free_cash_delta"]),
                         (0, 0, 0))
        twx, bounds = self.case("TWX")
        whole = convert(twx, bounds, twx["gap"], 2, None, [])
        self.assertEqual((whole["whole_claim"], whole["fraction_claim"], whole["successor_available_delta"]),
                         (3, 0, 0))

    def test_special_cmx_uses_only_record_quantity(self):
        cmx, bounds = self.case("CMX")
        effect = convert(cmx, bounds, cmx["gap"], 2, 1, [])
        self.assertEqual((effect["whole_claim"], effect["fraction_claim"], effect["special_claim"]),
                         (3, Fraction("0.34"), Fraction("7.50")))
        self.assertIsNone(effect["cash_claim"])
        self.assertIsNone(convert(cmx, bounds, cmx["gap"], 1, None, [])["special_claim"])
        no_old = convert(cmx, bounds, cmx["gap"], 0, 2, [])
        self.assertEqual((no_old["cash_claim"], no_old["whole_claim"], no_old["special_claim"]), (0, 0, 15))

    def test_unknown_position_does_not_turn_positive_right_into_zero(self):
        ral, bounds = self.case("RAL")
        unknown = convert(ral, bounds, ral["gap"], None, None, [])
        self.assertIsNone(unknown["cash_claim"])
        self.assertEqual(unknown["whole_claim"], 0)
        self.assertEqual(convert(ral, bounds, ral["gap"], 0, None, [])["cash_claim"], 0)

    def test_patches_change_only_the_documented_field_and_event(self):
        agc, bounds = self.case("AGC")
        het, _ = self.case("HET")
        patches = [
            self.patch(agc, "economic_from", "2001-08-30", "2001-08-29"),
            self.patch(agc, "ratio", "579/1000", "0.60", unit="shares per old share"),
            self.patch(agc, "successor_cusip", "UNKNOWN", "TESTCUSIP", unit="CUSIP"),
            self.patch(agc, "fraction_rule", "UNKNOWN", "CASH_IN_LIEU", unit="rule"),
            self.patch(het, "cash", "90.00", "111.00", unit="USD/share"),
        ]
        effect = convert(agc, bounds, agc["gap"], 1, None, patches)
        self.assertEqual((effect["state"], effect["cash_claim"], effect["fraction_claim"],
                          effect["successor_available_delta"]), ("REPLACED", 0, Fraction("0.60"), 0))
        facts = resolve_terms(agc, bounds, patches)
        self.assertEqual((facts["successor_cusip"], facts["fraction_rule"]), ("TESTCUSIP", "CASH_IN_LIEU"))
        self.assertIsNone(facts["inactive_from"])

    def test_conflicting_patch_set_units_prior_values_and_dates(self):
        agc, bounds = self.case("AGC")
        patch = self.patch(agc, "economic_from", "2001-08-30", "2001-08-29")
        self.assertEqual(convert(agc, bounds, agc["gap"], 1, None, [patch, patch])["state"], "REPLACED")
        cases = [
            [patch, patch | {"new": "2001-08-30"}],
            [patch | {"old": "2001-08-28"}],
            [patch | {"new": "2001-08-31"}],
            [patch | {"new": "2001-08-28"}],
            [self.patch(agc, "cash", "0", "5", unit="US cents per old share")],
            [self.patch(agc, "ratio", "0.579", "0.60", unit="USD")],
        ]
        for patches in cases:
            with self.subTest(patches=patches), self.assertRaises(ValueError):
                convert(agc, bounds, agc["gap"], 1, None, patches)

    def test_no_overwrite_from_unknown_or_conflict_status(self):
        het, bounds = self.case("HET")
        for status in ("UNKNOWN", "CONFLICT"):
            patch = self.patch(het, "cash", "90", "UNKNOWN", unit="USD", status=status)
            with self.subTest(status=status):
                self.assertEqual(convert(het, bounds, "2008-01-29", 1, None, [patch])["cash_claim"], 90)

    def test_only_timestamp_before_opening_is_usable_on_signal(self):
        agc, _ = self.case("AGC")
        patch = self.patch(agc, "economic_from", "2001-08-30", "2001-08-29", scope="KNOWN_BY_SIGNAL")
        before = patch | {"known_at": "2001-08-29T13:29:59+00:00"}
        at_opening = patch | {"known_at": "2001-08-29T13:30:00Z"}
        retro = before | {"scope": "RETROSPECTIVE"}
        self.assertEqual(patches_known_by([patch, before, at_opening, retro], "2001-08-29T09:30:00-04:00"),
                         [before])
        with self.assertRaisesRegex(ValueError, "Часовой пояс"):
            patches_known_by([before], "2001-08-29T09:30:00")

    def test_pending_preserves_old_position_and_replacement_applies_once(self):
        agc, bounds = self.case("AGC")
        old, successor = agc["issue"], agc["successor"]
        initial = dict(positions={old: 1, successor: 9}, available={old: 1, successor: 7}, free_cash=Fraction(50))
        unchanged = deepcopy(initial)
        pending, effect = apply_conversion(initial, agc, bounds, agc["gap"], None, [])
        self.assertEqual(pending["positions"], initial["positions"])
        self.assertEqual(pending["available"], {old: 0, successor: 7})
        self.assertIsNone(pending["conversions"][agc["event_id"]]["claims"])
        self.assertEqual(effect["state"], "PENDING")
        posted, _ = apply_conversion(pending, agc, bounds, "2001-08-30", None, [])
        self.assertEqual(posted["positions"], {successor: 9})
        self.assertEqual(posted["available"], {old: 0, successor: 7})
        self.assertEqual(posted["free_cash"], 50)
        self.assertEqual(apply_conversion(posted, agc, bounds, "2001-08-30", None, [])[0], posted)
        self.assertEqual(initial, unchanged)

    def test_new_document_fills_claim_without_second_removal(self):
        cmx, bounds = self.case("CMX")
        day = cmx["gap"]
        posted, _ = apply_conversion(self.account(cmx), cmx, bounds, day, None, [])
        cash = self.patch(cmx, "cash", "UNKNOWN", "0.25", unit="USD/old_share")
        revised, effect = apply_conversion(posted, cmx, bounds, day, 1, [cash])
        self.assertEqual((effect["cash_claim"], effect["special_claim"]), (Fraction("0.25"), Fraction("7.50")))
        self.assertEqual((revised["positions"], revised["free_cash"], len(revised["conversions"])), ({}, 100, 1))
        self.assertEqual(apply_conversion(revised, cmx, bounds, day, 1, [])[0], revised)
        for rec, patches in ((2, []), (1, [cash | {"new": "0.50"}])):
            with self.subTest(rec=rec, patches=patches), self.assertRaisesRegex(ValueError, "конфликт"):
                apply_conversion(revised, cmx, bounds, day, rec, patches)
        with self.assertRaisesRegex(ValueError, "сним|исходные"):
            apply_conversion(revised, cmx | {"ratio": "1.80"}, bounds, day, 1, [])

    def test_invalid_key_temporal_order_and_quantity_are_rejected(self):
        twx, bounds = self.case("TWX")
        posted, _ = apply_conversion(self.account(twx), twx, bounds, twx["gap"], None, [])
        with self.assertRaisesRegex(ValueError, "порядок"):
            apply_conversion(posted, twx, bounds, "2001-01-11", None, [])
        with self.assertRaisesRegex(ValueError, "появился"):
            apply_conversion(posted | {"positions": {twx["issue"]: 1}}, twx, bounds, twx["gap"], None, [])
        with self.assertRaisesRegex(ValueError, "одной конверсии"):
            convert(twx, bounds | {"issue": "OTHER"}, twx["gap"], 1, None, [])
        with self.assertRaisesRegex(ValueError, "quantity"):
            convert(twx, bounds, twx["gap"], True, None, [])
        with self.assertRaisesRegex(ValueError, "дата вне"):
            convert(twx, bounds, "2022-01-03", 1, None, [])


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (cls.cases, cls.obstacles), cls.receipt = calculate(ROOT)

    def test_all_ten_at_gap_and_first_proven_open(self):
        gap = [row for row in self.cases if row["phase"] == "GAP"]
        first = [row for row in self.cases if row["phase"] == "FIRST_PROVEN_OPEN"]
        waiting = {row["issue"]: row["held_after"] for row in gap if row["state"] == "PENDING"}
        self.assertEqual((len(gap), len(first)), (10, 10))
        self.assertEqual(waiting, {"AGC-200108": 1, "HET-200801": 1, "CBE-201211": 1})
        self.assertTrue(all(row["state"] == "REPLACED" and row["held_after"] == 0 for row in first))
        self.assertEqual(sum(row["removed_now"] for row in self.cases), 10)
        self.assertTrue(all(row["free_cash_delta"] == 0 and row["successor_available_delta"] == 0
                            for row in self.cases))

    def test_open_gap_cases_are_isolated_by_field(self):
        timing = {row["issue"] for row in self.obstacles if row["field"] == "economic_open_at_gap"}
        cash = {row["issue"] for row in self.obstacles if row["field"] == "cash"}
        self.assertEqual(timing, {"AGC-200108", "HET-200801", "CBE-201211"})
        self.assertEqual(cash, {"CMX-200703"})

    def test_published_output_retains_unknown_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            write_result(ROOT, output)
            with (output / "applications.csv").open(newline="", encoding="utf-8") as file:
                cmx, = (r for r in csv.DictReader(file) if r["issue"] == "CMX-200703" and r["phase"] == "GAP")
            self.assertEqual((cmx["cash_claim"], cmx["special_claim"]), ("UNKNOWN", "15/2"))
            receipt = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["limits"]["execution_before_delivery"], "STOP")
            self.assertEqual(receipt["limits"]["nav_change"], "UNKNOWN")

    def test_tampered_manifest_stops_before_input_lookup(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(root)


if __name__ == "__main__":
    unittest.main()
