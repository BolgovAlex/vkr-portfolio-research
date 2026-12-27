"""Авторские проверки общего Y, полноты, сроков и точных весов"""

import csv
import json
import shutil
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path

from run import FORECASTS, OBS, cash, pins

OB = cash.ROOT / OBS
FC = cash.ROOT / FORECASTS
U = cash.U


class NoMatrices:
    def __getattribute__(self, _):
        raise AssertionError("Матрицы этой роли не передаются")


class PinnedPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = cash.analyze(OB, FC, NoMatrices())
        cls.tables = cls.result["tables"]

    def test_hashes_interface_and_calendar_coverage(self):
        self.assertEqual(len(pins(cash.ROOT)), 64)
        self.assertEqual((self.result["status"], self.result["issues"]), ("OK", []))
        q = self.result["summary"]
        self.assertEqual((q["panel_keys"], q["complete_keys"], q["observed"], q["unknown"], q["incomplete_keys"]),
                         (192, 176, 174, 2, 16))
        self.assertEqual(q["actual_payment"], U)
        self.assertEqual(len(json.loads(json.dumps(self.result))["rows"]), 176)
        self.assertTrue(all(r["signal"] != "2020-11-30" for r in self.result["rows"]))
        for row in self.result["rows"]:
            if row["status"] == "CONDITIONAL":
                self.assertEqual(len({row[x] for x in ("lo_bp", "hi_bp", "tight_lo_bp", "tight_hi_bp")}), 1)

    def test_gap_counts_and_unchanged_shared_close(self):
        self.assertEqual((self.result["summary"]["shared_price_points"], self.result["summary"]["shared_price_conflicts"]), (124, 0))
        missing = [r for r in self.tables["gaps"] if r["status"] != "INCOMPLETE"]
        self.assertEqual({(r["security_id"], r["date"], r["kinds"]) for r in missing},
                         {("CUSIP.58933Y105", "2020-06-12", "CASH|PRICE"), ("CUSIP.00206R102", "2020-10-08", "CASH|PRICE")})
        self.assertTrue(all("CASH_FAILURE" in r["reasons"] and "unresolved_cash_amount_or_payment" in r["reasons"] for r in missing))
        self.assertEqual(sum(r["status"] == "INCOMPLETE" for r in self.tables["gaps"]), 1)

    def test_tight_candidates_use_one_realization_and_nonnegative_terms(self):
        q = cash.source_forecasts(FC, cash.panel_grid(OB))
        for row in self.result["rows"]:
            if row["status"] != U:
                continue
            s, sid = row["signal"], row["security_id"]
            self.assertEqual((row["lo_bp"], row["hi_bp"]), (row["tight_lo_bp"], row["tight_hi_bp"]))
            knots = [v for v in self.tables["extrema"] if (v["signal"], v["security_id"], v["regime"]) == (s, sid, "TIGHT")]
            for flag, side in (("min_witness", "tight_lo_bp"), ("max_witness", "tight_hi_bp")):
                k = next(v for v in knots if v[flag])
                y = F(k["candidate_y"])
                self.assertGreaterEqual(F(k["implied_extra_right_usd"]), 0)
                self.assertGreaterEqual(y, F(row["sharp_lower_y"]))
                self.assertEqual(cash.score(y, q[s, sid, cash.H], q[s, sid, cash.B])[2], F(row[side]))

    def test_denominator_bridge_and_full_sign(self):
        rows = self.result["rows"]
        v = {r["estimate"]: r for r in self.tables["sample_weights"]}
        known = sum(F(r["lo_bp"]) for r in rows if r["status"] == "CONDITIONAL")
        self.assertEqual(F(v["KNOWN_EQUAL_KEYS"]["lo_bp"]), known / 174)
        self.assertEqual(F(v["KNOWN_SUBTOTAL_AT_1_OVER_176"]["lo_bp"]), known / 176)
        self.assertEqual(F(v["WEIGHT_CHANGE_ON_KNOWN_TERMS"]["lo_bp"]), known / 176 - known / 174)
        for side in ("lo_bp", "hi_bp"):
            self.assertEqual(F(v["FULL_UNIVERSAL"][side]), sum(F(r[side]) for r in rows) / 176)
            self.assertEqual(v["FULL_UNIVERSAL"][side], v["FULL_TIGHT"][side])
        self.assertAlmostEqual(float(F(v["FULL_TIGHT"]["lo_bp"])), -6.59588661871054, places=12)
        self.assertAlmostEqual(float(F(v["FULL_TIGHT"]["hi_bp"])), -5.2373184481400274, places=12)

    def test_entitlement_boundaries_and_plan_rule(self):
        ledger = self.tables["right_timing"]
        entry, = [r for r in ledger if r["boundary"] == "ENTRY"]
        self.assertEqual((entry["rate_usd"], entry["known_included_usd"], entry["payment_timing"]),
                         ("0.45", "0", "ENTRY_EXCLUDED"))
        exit_rights = [r for r in ledger if r["boundary"] == "EXIT"]
        self.assertEqual({(F(r["known_included_usd"]), r["payment_timing"]) for r in exit_rights},
                         {(F("0.2125"), "AFTER_EXIT"), (F("10"), "AFTER_EXIT")})
        self.assertEqual(self.result["summary"]["temporal_counts"]["AFTER_EXIT"], 29)
        self.assertEqual(sum(r["payment_timing"] == U for r in ledger), 2)
        sample = next(r for r in self.tables["outcomes"] if (r["signal"], r["security_id"]) ==
                      ("2020-02-28", "CUSIP.494368103"))
        self.assertEqual((sample["entry_usd"], sample["exit_usd"], sample["rights_usd"], sample["plan_usd"]),
                         ("141.1", "125.66", "1.07", "0"))
        self.assertEqual(F(sample["price_delta_bp"]) - F(sample["gross_delta_bp"]), F(107000, 4233))
        self.assertEqual(sample["price_delta_bp"], sample["plan_delta_bp"])

    def test_rights_and_plan_change_one_date_but_not_row_sign(self):
        metrics = self.tables["comparison_means"][0]
        self.assertEqual((metrics["gross_price_keys"], metrics["gross_plan_keys"]), (174, 174))
        for label, expected in (("price_bp", -5.581270606191846), ("gross_bp", -6.128248788842781),
                                ("plan_bp", -5.89830618666705)):
            self.assertAlmostEqual(float(F(metrics[label])), expected, places=12)
        self.assertEqual(sum(F(metrics[f"d{t}_bp"]) for t in ("05", "50", "95")) / 3, F(metrics["gross_bp"]))
        changed = [r for r in self.tables["comparison_by_signal"] if r["price_to_gross"] == "FLIP"]
        self.assertEqual([(r["signal"], r["gross_to_plan"]) for r in changed], [("2020-01-31", "FLIP")])
        self.assertEqual((self.result["summary"]["rights_flips_rows"], self.result["summary"]["plan_flips_rows"]), (0, 0))


class ExactExamples(unittest.TestCase):
    def test_extrema_include_floor_and_plateau(self):
        h = (F(-1, 5), F(0), F(1, 5))
        b = tuple(q + F(1, 10) for q in h)
        a, z, knots = cash.extrema(h, b, F(-1))
        self.assertEqual((a[1], z[1]), (-500, 500))
        self.assertEqual(z[0], -1)
        self.assertEqual(cash.score(F(50), h, b)[2], a[1])
        a, z, knots = cash.extrema(h, b, F(3, 5))
        self.assertEqual(a, (F(3, 5), F(-500)))
        self.assertEqual((a, z, knots), (a, a, [a]))

    def test_same_event_at_shared_close_counts_once(self):
        old = dict(signal="2020-01-31", security_id="SYNTH", date="2020-03-02", boundary="EXIT",
                   event_type="dividends", usability="CONDITIONAL", rate_usd="1.25", scheduled="2020-03-06")
        left = dict(signal="2020-01-31", security_id="SYNTH", entry="2020-02-03", exit="2020-03-02", known_rights_usd="1.25")
        right = dict(left, signal="2020-02-28", entry="2020-03-02", exit="2020-04-01", known_rights_usd="0")
        a, aa, _, _ = cash.rights_for_pair(left, [old])
        b, bb, _, _ = cash.rights_for_pair(right, [dict(old, signal=right["signal"], boundary="ENTRY")])
        self.assertEqual((a, aa, b, bb, a + b), (F("1.25"), 0, 0, 0, F("1.25")))

    def test_ambiguous_basis_and_interior_price_do_not_get_tight_bound(self):
        active = [(dict(event_type="dividends", date="2020-02-03"), None, U)]
        basis = [dict(kind="BASIS", date="2020-02-03", reason="CHANGE_OF_UNIT")]
        cash_only = [dict(kind="CASH", date="2020-02-03", reason="unresolved_cash_amount_or_payment")]
        price = [dict(kind="PRICE", date="2020-02-03", reason="CASH_FAILURE")]
        self.assertIsNone(cash.allowed_lower(F(100), F(85), F(1), active, basis))
        self.assertIsNone(cash.allowed_lower(F(100), F(85), F(1), active, price))
        self.assertEqual(cash.allowed_lower(F(100), F(85), F(1), active, price + cash_only), F(-7, 50))


class DamagedInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.folder, self.forecasts = base / "observations", base / "forecasts.csv"
        shutil.copytree(OB, self.folder)
        shutil.copyfile(FC, self.forecasts)

    def change(self, file, transform):
        with file.open(encoding="utf-8", newline="") as src:
            reader = csv.DictReader(src)
            fields, rows = reader.fieldnames, list(reader)
        with file.open("w", encoding="utf-8", newline="") as dest:
            writer = csv.DictWriter(dest, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(transform(rows))

    def test_duplicate_and_missing_gap_are_integrity_stops(self):
        self.change(self.folder / "panel.csv", lambda rows: rows + [rows[0]])
        result = cash.analyze(self.folder, self.forecasts, None)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["reason"], "EMPTY_OR_DUPLICATE_KEY")
        shutil.copyfile(OB / "panel.csv", self.folder / "panel.csv")
        self.change(self.folder / "gaps.csv", lambda rows: rows[1:])
        result = cash.analyze(self.folder, self.forecasts, None)
        self.assertEqual((result["status"], result["issues"][0]["reason"]), ("STOP", "GAPS_AND_PANEL_FLAGS_CONFLICT"))

    def test_conflicting_shared_close_stays_unknown_without_overwrite(self):
        sid = "CUSIP.018802108"
        self.change(self.folder / "panel.csv", lambda rows: [dict(r, entry_usd="59.53")
                    if (r["signal"], r["security_id"]) == ("2020-01-31", sid) else r for r in rows])
        result = cash.analyze(self.folder, self.forecasts, None)
        self.assertEqual((result["status"], result["summary"]["shared_price_conflicts"]), ("OK", 1))
        affected = [r for r in result["rows"] if "PRICE_VERSION_CONFLICT" in r["missing"]]
        self.assertEqual({(r["signal"], r["security_id"], r["status"], r["refinement"]) for r in affected},
                         {("2020-01-31", sid, U, "UNIVERSAL_ONLY"), ("2019-12-31", sid, U, "UNIVERSAL_ONLY")})

    def test_unknown_scheduled_date_keeps_gross_without_coded_delay(self):
        self.change(self.folder / "events.csv", lambda rows: [dict(r, scheduled=U)
                    if (r["signal"], r["security_id"], r["date"]) == ("2020-02-28", "CUSIP.494368103", "2020-03-05") else r for r in rows])
        result = cash.analyze(self.folder, self.forecasts, None)
        self.assertEqual((result["status"], result["summary"]["observed"]), ("OK", 174))
        self.assertEqual(result["tables"]["comparison_means"][0]["gross_plan_keys"], 173)
        pair = next(r for r in result["tables"]["outcomes"] if (r["signal"], r["security_id"]) ==
                    ("2020-02-28", "CUSIP.494368103"))
        self.assertEqual((pair["plan_y"], pair["rights_usd"]), (U, "1.07"))
        self.assertNotEqual(pair["gross_y"], U)

    def test_forecast_last_training_outcome_must_precede_signal(self):
        self.change(self.forecasts, lambda rows: [dict(rows[0], last_train_exit=rows[0]["signal"]), *rows[1:]])
        result = cash.analyze(self.folder, self.forecasts, None)
        self.assertEqual((result["status"], result["issues"][0]["reason"]), ("STOP", "FORECAST_PROVENANCE_OR_ORDINAL"))


if __name__ == "__main__":
    unittest.main()
