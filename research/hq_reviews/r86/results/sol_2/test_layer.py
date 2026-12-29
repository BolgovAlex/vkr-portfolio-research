from collections import Counter
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from layer import KEY, PRICE_FIELDS, Refusal, apply_row, needs_for_case
from run import author_probes
from study import R86, apply_prefix, load_inputs, run_study, verify_inputs


ROOT = Path(__file__).resolve().parents[5]


def key_for(row):
    return tuple(row[name] for name in (*KEY, "phase"))


def price_key(key):
    return key if key[-1] in ("MARK", "CLOSE") else (*key[:4], "CLOSE")


class GuardedRows(dict):
    def __init__(self, rows, limit):
        super().__init__(rows)
        self.limit = limit

    def check(self, key):
        if price_key(key) > self.limit:
            raise AssertionError(f"Доступ за границу известного префикса: {key}")

    def __getitem__(self, key):
        self.check(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self.check(key)
        return super().__contains__(key)

    def get(self, key, default=None):
        self.check(key)
        return super().get(key, default)


class LayerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.inputs = load_inputs(ROOT)
        cls.result = run_study(cls.inputs)
        cls.prices = {key_for(row): row for row in cls.result["prices"]}
        cls.known = sorted(cls.inputs.coverage)
        cls.cash_key = ("2021", "2021-11-30", "2021-12-02", "CUSIP.713448108", "CLOSE")
        cls.diagnostic_key = ("2019", "2019-01-31", "2019-02-13", "CUSIP.29364G103", "CLOSE")

    def quote(self, key):
        event_key = (*key[:4], "dividends")
        return (self.inputs.originals[key], self.inputs.recoveries[key],
                [self.inputs.events[event_key]], self.inputs.recoveries[event_key])

    def test_exact_key_grid_and_original_values(self):
        self.assertEqual(list(self.prices), self.known)
        self.assertEqual(list(self.result["prices"][0]), list(PRICE_FIELDS))
        self.assertEqual(len(self.prices), 18_941)
        self.assertEqual(self.result["outcomes"], {"CASH_ONLY": 10, "ORIGINAL": 18_517, "UNKNOWN": 414})
        for key, row in self.prices.items():
            raw = self.inputs.originals[key]
            self.assertEqual("" if row["original_cents"] is None else str(row["original_cents"]), raw["cents"])
            self.assertEqual((row["original_status"], row["original_reason"]), (raw["status"], raw["reason"]))
        marks = [row for key, row in self.prices.items() if key[-1] == "MARK"]
        self.assertEqual(len(marks), 856)
        self.assertEqual(sum(row["signal_available"] for row in marks), 840)
        self.assertTrue(all(row["valuation_cents"] is None and not row["execution_available"] for row in marks))

    def test_full_price_queue_preserves_phase_and_focus(self):
        gaps = self.result["gaps"]
        self.assertEqual([key_for(row) for row in gaps],
                         sorted(key for key in self.inputs.queue if key[-1] in ("MARK", "CLOSE")))
        self.assertEqual(Counter((row["phase"], row["reason"]) for row in gaps),
                         {("MARK", "BASIS"): 9, ("MARK", "ABSENT"): 7,
                          ("CLOSE", "BASIS"): 67, ("CLOSE", "ABSENT"): 341})
        self.assertEqual(sum(row["focus"] == "1" for row in gaps), 20)
        self.assertEqual(sum(bool(row["candidate_cents"]) for row in gaps), 36)
        self.assertEqual(sum(bool(row["candidate_cents"]) and row["valuation_cents"] is None for row in gaps), 26)

    def test_cash_only_is_for_valuation_and_keeps_payment_unknown(self):
        original, repair, events, proof = self.quote(self.cash_key)
        reply = apply_row(None, "CLOSE", original, repair, events, proof)
        self.assertEqual(reply["status"], "OK")
        self.assertEqual(reply["row"]["valuation_cents"], 16_062)
        self.assertEqual((reply["row"]["recovery"], reply["row"]["valuation_available"]), ("CASH_ONLY", 1))
        self.assertIsNone(reply["row"]["original_cents"])
        self.assertEqual((reply["row"]["signal_available"], reply["row"]["execution_available"]), (0, 0))
        self.assertEqual((events[0]["status"], events[0]["scheduled"], proof["scheduled"]), ("STOP", "", ""))
        focus = next(row for row in self.result["focus"] if key_for(row) == self.cash_key)
        self.assertEqual((focus["conditional_rate_usd"], focus["payment_date"], focus["payment_model"]),
                         ("1.075", "", "OUTSIDE_DEVELOPMENT"))

    def test_missing_event_evidence_cannot_be_replaced_by_candidate(self):
        original, repair, events, _ = self.quote(self.cash_key)
        cursor = min(self.known)
        reply = apply_row(cursor, "CLOSE", original, repair, events)
        self.assertEqual((reply["status"], reply["cursor"], reply["row"]), ("UNKNOWN", cursor, None))
        no_event = apply_row(cursor, "CLOSE", original, repair, ())
        self.assertEqual((no_event["status"], no_event["cursor"]), ("UNKNOWN", cursor))

    def test_existing_close_is_available_without_payment_context(self):
        key = ("2021", "2020-12-31", "2021-01-04", "CUSIP.256677105", "CLOSE")
        self.assertEqual(self.inputs.originals[key]["event_rows"], "1")
        row = apply_row(None, "CLOSE", self.inputs.originals[key])
        self.assertEqual(row["status"], "OK")
        self.assertEqual((row["row"]["valuation_cents"], row["row"]["execution_available"]), (20_971, 1))

    def test_diagnostic_candidate_and_forged_cash_only_are_refused(self):
        original, repair, events, proof = self.quote(self.diagnostic_key)
        reply = apply_row(None, "CLOSE", original, repair, events, proof)
        self.assertEqual((reply["status"], reply["row"]["recovery"]), ("OK", "UNKNOWN"))
        self.assertIsNone(reply["row"]["valuation_cents"])
        bad = dict(repair, conditional_cents=repair["candidate_cents"])
        for proposed in (bad, dict(bad, result="CASH_ONLY")):
            reply = apply_row(None, "CLOSE", original, proposed, events, proof)
            self.assertEqual((reply["status"], reply["cursor"], reply["row"]), ("STOP", None, None))

    def test_cash_only_checks_scale_day_event_and_payment_fields(self):
        original, repair, events, proof = self.quote(self.cash_key)
        for amended, dividend in (
            (dict(repair, factor="1.0001"), proof),
            (dict(repair, cash_failure="0"), proof),
            (dict(repair, conditional_cents="16061"), proof),
            (repair, dict(proof, date="2021-12-03")),
            (repair, dict(proof, security_id="CUSIP.071813109")),
            (repair, dict(proof, basis_failure="1")),
            (repair, dict(proof, rate_usd="0")),
            (repair, dict(proof, scheduled="2021-12-03")),
        ):
            with self.subTest(amended=amended, dividend=dividend):
                reply = apply_row(None, "CLOSE", original, amended, events, dividend)
                self.assertEqual(reply["status"], "STOP")
                self.assertIsNone(reply["row"])

    def test_conflicting_projection_keys_and_order_preserve_cursor(self):
        original, repair, events, proof = self.quote(self.cash_key)
        for amended in (dict(repair, phase="MARK", kind="MARK"), dict(repair, security_id="CUSIP.071813109")):
            reply = apply_row(min(self.known), "CLOSE", original, amended, events, proof)
            self.assertEqual((reply["status"], reply["cursor"]), ("STOP", min(self.known)))
        for cursor in (self.cash_key, max(self.known)):
            reply = apply_row(cursor, "CLOSE", original, repair, events, proof)
            self.assertEqual((reply["status"], reply["cursor"]), ("STOP", cursor))

    def test_cutoff_full_and_physical_prefix_agree_on_each_year(self):
        for year in ("2019", "2021"):
            keys = [key for key in self.known if key[0] == year]
            mark = next(key for key in keys if key[-1] == "MARK" and key[2][:7] == f"{year}-08")
            limits = (mark, self.cash_key) if year == "2021" else (mark,)
            for limit in limits:
                with self.subTest(year=year, limit=limit):
                    kwargs = {}
                    guarded = {}
                    for name in ("originals", "recoveries", "events"):
                        source = getattr(self.inputs, name)
                        kwargs[name] = {key: value for key, value in source.items() if price_key(key) <= limit}
                        guarded[name] = GuardedRows(source, limit)
                    expected = {key: self.prices[key] for key in keys if key <= limit}
                    truncated = dict(apply_prefix(keys, replace(self.inputs, **kwargs), limit))
                    full_guarded = dict(apply_prefix(keys, replace(self.inputs, **guarded), limit))
                    self.assertEqual(truncated, expected)
                    self.assertEqual(full_guarded, expected)
                    self.assertEqual(list(truncated)[-1], limit)

    def test_cumulative_active_upper_coverage_and_no_trade_promotions(self):
        groups = {(row["year"], row["phase"], row["set"]): row for row in self.result["coverage"]}
        expected = {
            ("2019", "CUMULATIVE"): (8536, 76, 76),
            ("2019", "ACTIVE"): (4032, 8, 8),
            ("2019", "R85_UPPER"): (5075, 10, 10),
            ("2021", "CUMULATIVE"): (9549, 332, 322),
            ("2021", "ACTIVE"): (4032, 9, 5),
            ("2021", "R85_UPPER"): (5408, 10, 6),
        }
        for (year, set_name), counts in expected.items():
            row = groups[year, "CLOSE", set_name]
            self.assertEqual(tuple(row[name] for name in ("rows", "old_gaps", "new_gaps")), counts)
            self.assertEqual(row["execution_available"], row["original_available"])
        self.assertEqual(sum(groups[year, "MARK", "R85_UPPER"]["new_gaps"] for year in ("2019", "2021")), 0)

    def test_focus_all_four_cases_and_first_possible_dates(self):
        cases = self.result["cases"]
        self.assertEqual(len(cases), 80)
        self.assertEqual(Counter((r["before_positive"], r["after_positive"], r["admissible"]) for r in cases),
                         {(0, 0, 1): 20, (0, 1, 0): 20, (1, 0, 0): 20, (1, 1, 1): 20})
        self.assertEqual(sum(row["new_accrual_gap"] == 1 for row in cases), 20)
        self.assertEqual(sum(row["accrual_rate_gap"] == 1 for row in cases), 16)
        self.assertEqual(sum(row["both_gap"] == 1 for row in cases), 16)
        self.assertTrue(all(row["execution_need"] == "NONE" for row in cases if row["admissible"]))
        first = {(row["year"], row["dependence"]): row for row in self.result["first_gaps"]}
        for year, day, valuation, accrual_days in (("2019", "2019-02-13", 10, 10), ("2021", "2021-03-12", 6, 9)):
            for kind, keys in (("VALUATION", valuation), ("BOTH", valuation), ("NEW_ACCRUAL", 10)):
                self.assertEqual((first[year, kind]["date"], first[year, kind]["keys"]), (day, keys))
            self.assertEqual(first[year, "NEW_ACCRUAL"]["dates"], accrual_days)
            self.assertEqual((first[year, "SIGNAL"]["keys"], first[year, "EXECUTION"]["keys"]), (0, 0))

    def test_boundary_of_first_close_and_mark(self):
        active = dict(phase="CLOSE", group="NEW", first="1", incoming_possible="0",
                      price_possible="1", order_possible="1")
        admitted, _ = needs_for_case(active, False, True)
        self.assertEqual(admitted, dict(valuation_needed=1, signal_needed=0,
                                        execution_need="REQUIRED", new_accrual_needed=0))
        later = dict(active, first="0", order_possible="0")
        self.assertIsNone(needs_for_case(later, False, True)[0])
        exit = dict(active, group="EXIT", incoming_possible="1")
        sold, _ = needs_for_case(exit, True, False)
        self.assertEqual((sold["valuation_needed"], sold["execution_need"], sold["new_accrual_needed"]),
                         (0, "REQUIRED", 1))
        still_held, _ = needs_for_case(exit, True, True)
        self.assertEqual(still_held["execution_need"], "REQUIRED")
        mark = dict(active, phase="MARK", first="0")
        self.assertIsNone(needs_for_case(mark, False, True)[0])
        unchanged, _ = needs_for_case(mark, False, False)
        self.assertEqual((unchanged["signal_needed"], unchanged["execution_need"]), (1, "NONE"))

    def test_verified_input_hash_mismatch_is_stop_and_absence_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / R86).mkdir(parents=True)
            manifest = root / R86 / "sol_2.sha256"
            manifest.write_text(f"{'0' * 64}  proof.csv\n", encoding="utf-8")
            with self.assertRaises(Refusal) as absent:
                verify_inputs(root)
            self.assertEqual(absent.exception.status, "UNKNOWN")
            (root / "proof.csv").write_text("different\n", encoding="utf-8")
            with self.assertRaises(Refusal) as wrong:
                verify_inputs(root)
            self.assertEqual(wrong.exception.status, "STOP")

    def test_published_probes(self):
        rows = author_probes(self.inputs, self.result)
        self.assertEqual(Counter(row["status"] for row in rows), {"STOP": 6, "UNKNOWN": 2})


if __name__ == "__main__":
    unittest.main()
