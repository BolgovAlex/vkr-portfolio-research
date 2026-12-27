from copy import deepcopy
from decimal import Decimal
import unittest

from adapter import process


SESSION = "2020-05-01"
SYNTHETIC_ISSUE = "SYNTHETIC.PRICE"
NOMINAL_BASIS = "NOMINAL_HISTORICAL_SHARE"


def request_for(security_id=SYNTHETIC_ISSUE):
    key = {"date": SESSION, "security_id": security_id}
    return {
        "op": "close",
        **key,
        "original": {
            **key,
            "signal": "2020-04-30",
            "source_rows": "1",
            "source_close_usd": "10.25",
            "source_status": "conditional_nominal_vendor_close",
            "share_factor_from_anchor": "1.0",
            "unit": "USD",
            "cash_failure": "true",
            "basis_failure": "false",
            "admissible": "UNKNOWN",
            "admissible_close_usd": "",
            "reason": "CASH_FAILURE",
        },
        "evidence": {
            "scope": "SYNTHETIC_ONLY",
            "quote": {
                **key,
                "field": "Close",
                "currency": "USD",
                "basis": NOMINAL_BASIS,
                "share_factor": "1",
                "value_usd": "10.25",
                "source_ref": "fixture/nominal-close",
            },
            "cash_event": {
                **key,
                "event_type": "dividends",
                "currency": "USD",
                "basis": NOMINAL_BASIS,
                "amount_per_share_usd": "0.255",
                "scheduled_date": "2020-06-02",
                "source_ref": "fixture/dividend-per-historical-share",
            },
        },
    }


class PriceCandidateTests(unittest.TestCase):
    def assert_rejected(self, request, status=None):
        saved = deepcopy(request)
        response = process(request)
        self.assertEqual(request, saved)
        if status is None:
            self.assertIn(response.get("status"), {"STOP", "UNKNOWN"})
        else:
            self.assertEqual(response.get("status"), status, response)
        self.assertNotIn("candidate", response)
        self.assertIn("issues", response)
        issues = response["issues"]
        self.assertIsInstance(issues, list)
        self.assertTrue(issues)
        for issue in issues:
            for field in ("key", "reason"):
                self.assertIsInstance(issue.get(field), str)
                self.assertTrue(issue[field])

    def assert_admitted(self, request, value):
        saved = deepcopy(request)
        response = process(request)
        self.assertEqual(request, saved)
        self.assertEqual(response.get("status"), "OK", response)
        candidate = response["candidate"]
        self.assertIsNot(candidate, request["original"])
        self.assertEqual(candidate["date"], request["date"])
        self.assertEqual(candidate["security_id"], request["security_id"])
        self.assertEqual(candidate["admissible"], "OK")
        for field in ("source_close_usd", "admissible_close_usd"):
            self.assertEqual(Decimal(candidate[field]), Decimal(value))

    def test_cash_event_confirms_original_nominal_price(self):
        self.assert_admitted(request_for(), "10.25")

    def test_unchanged_price_stays_unknown_without_cash_event(self):
        request = request_for()
        del request["evidence"]["cash_event"]
        self.assert_rejected(request, "UNKNOWN")

    def test_price_change_without_confirmed_cash_event_stops(self):
        request = request_for()
        request["evidence"]["quote"].update(value_usd="10.26", revision_ref="fixture/revision")
        del request["evidence"]["cash_event"]
        self.assert_rejected(request, "STOP")

    def test_price_change_without_revision_evidence_stops(self):
        request = request_for()
        request["evidence"]["quote"]["value_usd"] = "10.26"
        self.assert_rejected(request, "STOP")

    def test_price_change_with_cash_event_and_revision_evidence(self):
        request = request_for()
        request["evidence"]["quote"].update(value_usd="10.26", revision_ref="fixture/revision")
        self.assert_admitted(request, "10.26")

    def test_adjusted_basis_wrong_quote_class_and_currency_stop(self):
        for field, value in (
            ("basis", "ADJUSTED_SHARE"),
            ("field", "Adj Close"),
            ("currency", "EUR"),
            ("share_factor", "2"),
        ):
            with self.subTest(field=field):
                request = request_for()
                request["evidence"]["quote"][field] = value
                self.assert_rejected(request, "STOP")

    def test_original_price_absence_stays_unknown_with_candidate_quote(self):
        request = request_for()
        request["original"].update(source_rows="0", source_close_usd="", reason="SOURCE_MISSING")
        self.assert_rejected(request, "UNKNOWN")

    def test_date_or_security_conflict_stops(self):
        for section in ("original", "quote", "cash_event"):
            for field, value in (("date", "2020-05-04"), ("security_id", "SYNTHETIC.OTHER")):
                with self.subTest(section=section, field=field):
                    request = request_for()
                    target = request["original"] if section == "original" else request["evidence"][section]
                    target[field] = value
                    self.assert_rejected(request, "STOP")

    def test_basis_failure_requires_separate_matching_evidence(self):
        request = request_for()
        request["original"].update(basis_failure="true", reason="CASH_FAILURE|BASIS_FAILURE")
        self.assert_rejected(request, "UNKNOWN")
        request["evidence"]["basis_event"] = {
            "date": SESSION,
            "security_id": SYNTHETIC_ISSUE,
            "basis": NOMINAL_BASIS,
            "share_factor": "1",
            "source_ref": "fixture/basis-confirmation",
        }
        self.assert_admitted(request, "10.25")

    def test_market_key_never_yields_candidate(self):
        request = request_for("CUSIP.58933Y105")
        self.assert_rejected(request)
        request["evidence"] = {}
        self.assert_rejected(request)


if __name__ == "__main__":
    unittest.main()
