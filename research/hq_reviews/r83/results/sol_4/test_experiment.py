import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from adapter import SYNTHETIC_IDS, process
from experiment import ISSUE, QUANTITY, dependencies, expected_release, fake_request, price_movement
from run import CORRECTION, HUB, YEARS, accepted, build_queries, load_year, query_key, read_csv, run, truncate_sources


ROOT = Path(__file__).resolve().parents[5]


class OperationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = load_year(ROOT, "2021")
        cls.calendar = source.calendar
        # Цены рынка и условия событий в запросы не передаются
        cls.signal, cls.day = "2021-01-29", "2021-02-01"

    def base(self, **kwargs):
        return fake_request(self.calendar, self.signal, self.day, "H", **kwargs)

    def test_allowed_codes_equal_pinned_synthetic_examples(self):
        shared = ROOT / HUB / "r82/shared"
        for year in YEARS:
            case = json.loads((shared / f"synthetic_{year}.json").read_bytes())
            ids = {code for session in case["sessions"].values() for code in session["ids"]}
            self.assertEqual(ids, SYNTHETIC_IDS)

    def test_missing_or_unneeded_close(self):
        for held, change in ((0, 0), (QUANTITY, 0), (0, QUANTITY), (QUANTITY, -QUANTITY)):
            with self.subTest(held=held, change=change):
                request = self.base(held=held, change=change)
                expected = process(request)
                request["prices_cents"] = {}
                self.assertEqual(process(request), expected)
                self.assertEqual(expected["status"], "UNKNOWN" if held or change else "OK")
                if held or change:
                    self.assertEqual(expected, {"status": "UNKNOWN", "issues": [
                        {"key": f"prices_cents/{ISSUE}", "reason": "CLOSE_PRICE_MISSING"}]})

    def test_flag_and_allowlist_apply_even_to_unused_prices(self):
        for value in (False, None, 1, "true"):
            request = self.base()
            request["synthetic"] = value
            self.assertEqual(process(request)["issues"][0]["reason"], "SYNTHETIC_INPUT_REQUIRED")
        request = self.base()
        request["prices_cents"]["CUSIP.ZZ0000018"] = 1000
        self.assertEqual(process(request), {"status": "STOP", "issues": [
            {"key": "prices_cents", "reason": "R82_SYNTHETIC_ID_REQUIRED"}]})

    def test_allowlist_in_holdings_orders_and_queues(self):
        extra = "CUSIP.ZZ0000018"
        request = self.base(held=QUANTITY, change=-QUANTITY)
        mutated = deepcopy(request)
        for key in ("stock", "marks_cents"):
            mutated["account"][key][extra] = mutated["account"][key].pop(ISSUE)
        self.assertEqual(process(mutated)["issues"][0]["key"], "account/stock")
        mutated = deepcopy(request)
        mutated["orders"][0]["security_id"] = extra
        self.assertEqual(process(mutated)["issues"][0]["key"], "orders/0/security_id")
        for key, due in (("unsettled", "release"), ("rights", "planned")):
            mutated = deepcopy(request)
            mutated["account"][key] = [{"security_id": extra, "origin": "2021-01-04", due: "OUTSIDE", "amount_micro": 1}]
            self.assertEqual(process(mutated)["issues"][0]["key"], f"account/{key}/0/security_id")

    def test_paid_at_close_requires_exercise_code(self):
        request = self.base(held=0, change=0)
        row = {"security_id": ISSUE, "origin": self.signal, "planned": self.signal, "amount_micro": 1}
        request["account"]["paid_at_close"] = [row]
        self.assertEqual(process(request)["status"], "OK")
        row["security_id"] = "CUSIP.ZZ0000018"
        self.assertEqual(process(request), {"status": "STOP", "issues": [
            {"key": "account/paid_at_close/0/security_id", "reason": "R82_SYNTHETIC_ID_REQUIRED"}]})

    def test_required_exit_refused_yet_next_close_possible(self):
        checks = {(row["case"], row["condition"]): row for row in dependencies(self.calendar, self.signal, self.day, "M")}
        known = checks[("known_outside_limit", "required_exit_with_position")]
        missing = checks[("missing_close", "required_exit_with_position")]
        self.assertEqual((known["status"], known["reason"], known["filled_change"], known["held_after"]),
                         ("OK", "LIMIT_REJECT", 0, QUANTITY))
        self.assertEqual((missing["status"], missing["last_confirmed"], missing["held_after"]), ("UNKNOWN", self.signal, ""))
        continued = checks[("retained_after_required_exit", "next_day_mark_present")]
        missing_after = checks[("retained_after_required_exit", "next_day_mark_missing")]
        self.assertEqual((continued["status"], continued["last_confirmed"], continued["next_decision_blocked_by_exit"]),
                         ("OK", "2021-02-02", 1))
        self.assertEqual((missing_after["status"], missing_after["last_confirmed"]), ("UNKNOWN", self.day))

    def test_ticks_cash_and_fee_exact(self):
        rows, _ = price_movement(self.calendar, self.signal, self.day, "H")
        cases = {(row["reference_cents"], row["side"], row["condition"]): row for row in rows}
        self.assertEqual(expected_release(self.calendar, self.day), "2021-02-04")
        for reference, side, ticks, boundary, cost in (
            (1000, "buy", (1050, 1051), ("500", "510"), "40.012000"),
            (1000, "sell", (950, 949), ("500", "510"), "39.988000"),
            (3725, "buy", (3911, 3912), ("74400/149", "74800/149"), "148.844640"),
            (3725, "sell", (3539, 3538), ("74400/149", "74800/149"), "148.755360"),
        ):
            with self.subTest(reference=reference, side=side):
                allowed = cases[(reference, side, "last_allowed")]
                refused = cases[(reference, side, "first_refused")]
                self.assertEqual((allowed["price_cents"], refused["price_cents"]), ticks)
                self.assertEqual((allowed["adverse_bp_exact"], refused["adverse_bp_exact"]), boundary)
                self.assertEqual((allowed["incremental_cost_usd"], refused["incremental_cost_usd"]), (cost, ""))
                self.assertEqual((allowed["filled_shares"], refused["filled_shares"]), (QUANTITY, 0))
                self.assertEqual(refused["charged_fee_usd"], "0.000000")
                self.assertEqual(allowed["available"], "2021-02-04" if side == "sell" else "")
        self.assertEqual(cases[(3725, "buy", "first_refused")]["omitted_reference_payment_or_receipt_usd"], "2980.894000")
        self.assertEqual(cases[(3725, "sell", "first_refused")]["omitted_reference_payment_or_receipt_usd"], "2979.106000")

    def test_same_synthetic_case_supports_each_book_without_editing_input(self):
        original = self.base(held=QUANTITY, change=-QUANTITY, price=1000)
        result = process(original)
        for model in ("B", "M", "H"):
            request = deepcopy(original)
            request["model"] = request["account"]["model"] = model
            before = deepcopy(request)
            self.assertEqual(process(request), result)
            self.assertEqual(request, before)


class DeliveryTests(unittest.TestCase):
    def test_physical_truncation_before_corrected_signal(self):
        source = load_year(ROOT, "2021")
        rows = {query_key(query): accepted(query) for query in build_queries(source)}
        with tempfile.TemporaryDirectory() as work:
            truncated = truncate_sources(source, CORRECTION, Path(work), include_mark=False)
            self.assertTrue(all(row["signal"] < CORRECTION for row in truncated.marks))
            self.assertTrue(all(row["date"] <= CORRECTION for row in truncated.closes))
            observed = {query_key(query): accepted(query) for query in build_queries(truncated, CORRECTION, False)}
        self.assertEqual(observed[(CORRECTION, "close")], rows[(CORRECTION, "close")])
        self.assertNotIn((CORRECTION, "mark"), observed)
        self.assertEqual(len(set(rows[(CORRECTION, "close")]["active"]) - set(rows[(CORRECTION, "mark")]["active"])), 7)

    def test_artifacts_and_no_market_documents_enter_operation(self):
        from experiment import process as close

        def isolated(request):
            self.assertIs(type(request["synthetic"]), bool)
            self.assertTrue(set(request["prices_cents"]) <= SYNTHETIC_IDS)
            self.assertTrue(set(request["account"]["stock"]) <= SYNTHETIC_IDS)
            self.assertTrue(all(row["security_id"] in SYNTHETIC_IDS for row in request["orders"]))
            return close(request)

        with tempfile.TemporaryDirectory() as work, patch("experiment.process", side_effect=isolated):
            out = Path(work) / "out"
            run(ROOT, out)
            slices = read_csv(out / "slices.csv")
            self.assertEqual(list(slices[0]), ["year", "signal", "date", "stream", "active_sha256", "payload_sha256"])
            self.assertEqual(len(slices), 528)
            self.assertEqual(sum(row["stream"] == "mark" for row in slices), 24)
            gaps = read_csv(out / "gaps.csv")
            self.assertEqual(len(gaps), 424)
            self.assertTrue(all(row["decision_mark_when"] and not row["trade_price_when"] and not row["revaluation_when"]
                                for row in gaps if row["stream"] == "mark"))
            self.assertTrue(all(not row["decision_mark_when"] and row["revaluation_when"]
                                for row in gaps if row["stream"] == "close"))
            boundaries = read_csv(out / "boundaries.csv")
            self.assertEqual({row["status"] for row in boundaries}, {"OK", "UNKNOWN", "STOP"})
            checks = read_csv(out / "feed_checks.csv")
            self.assertEqual(sum(row["case"].startswith("truncate") for row in checks), 51)
            self.assertEqual(sum(row["status"] == "STOP" for row in checks), 3)


if __name__ == "__main__":
    unittest.main()
