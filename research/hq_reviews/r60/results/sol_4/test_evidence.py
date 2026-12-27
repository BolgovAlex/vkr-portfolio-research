import unittest

from evidence import evidence_tables


SIGNAL = "2020-05-29"
DAY = "2020-06-12"
ISSUE = "SYNTH.TEST"
EMPTY_REFERENCE = {"locators": []}


def fixture():
    key = {"signal": SIGNAL, "date": DAY, "security_id": ISSUE}
    cause = "CASH_FAILURE"
    gap = {
        **key,
        "cohort": "ACTIVE",
        "status": "UNKNOWN",
        "close_issue": cause,
        "execution_issue": "",
        "signal_mark_issue": "",
        "r25_event_rows": "1",
    }
    reach = {**gap, "symbol": "TEST", "applicability": "NEEDED_IF_HELD", "requires_source_if_held": "YES"}
    close = {
        **key,
        "admissible": "UNKNOWN",
        "reason": cause,
        "source_rows": "1",
        "source_close_usd": "77.31",
        "admissible_close_usd": "",
        "source_status": "conditional_nominal_vendor_close",
        "unit": "USD",
        "unit_evidence": "nominal_close_candidate_usd",
        "share_factor_from_anchor": "1.0",
        "cash_failure": "true",
        "basis_failure": "false",
    }
    event = {
        **key,
        "event_type": "dividends",
        "source_symbol": "TEST",
        "v1_security_id": "SYNTH.ORIGINAL",
        "source_status": "unresolved_cash_amount_or_payment",
        "usability": "STOP",
        "cash_per_share_usd": "",
        "scheduled_date": "",
    }
    locator = {
        "expected_id": ISSUE,
        "symbol": "TEST",
        "ex": DAY,
        "source": "D20",
        "match": "ID_DATE",
        "source_status": "LOCATOR_ONLY",
        "admission": "NOT_GRANTED",
        "id_fields": ["symbol", "security_id"],
        "date_fields": ["ex_date"],
        "row_number": 1,
        "row_sha256": "synthetic",
        "candidates": {"scheduled_pay_date": "2020-07-07"},
    }
    return gap, reach, close, event, locator


class EvidenceTests(unittest.TestCase):
    def test_exact_join_retains_price_and_event_status(self):
        gap, reach, close, event, locator = fixture()
        tables = evidence_tables([gap], [reach], [close], [], [], [event], {"locators": [locator]}, EMPTY_REFERENCE)
        price = tables["price_evidence.csv"][0]
        active = tables["active_price_evidence.csv"][0]
        self.assertEqual(price["price_cause"], "CASH_EVENT_UNRESOLVED")
        self.assertEqual(price["source_close_present"], "YES")
        self.assertNotIn(close["source_close_usd"], price.values())
        self.assertEqual(active["nominal_close_status"], "UNKNOWN")
        self.assertEqual(active["event_usability"], "STOP")
        self.assertEqual(active["cash_per_historical_share_status"], "UNKNOWN")
        self.assertEqual(active["d20_scheduled_pay_date_candidate"], "2020-07-07")
        self.assertEqual(active["d20_status"], "LOCATOR_ONLY")
        self.assertEqual(active["d21_match"], "NO_EXACT_LOCATOR_IN_REFERENCE")

    def test_symbol_and_date_do_not_substitute_security_id(self):
        gap, reach, close, event, locator = fixture()
        locator["expected_id"] = "SYNTH.DIFFERENT"
        tables = evidence_tables([gap], [reach], [close], [], [], [event], {"locators": [locator]}, EMPTY_REFERENCE)
        active = tables["active_price_evidence.csv"][0]
        self.assertEqual(active["d20_match"], "NO_EXACT_LOCATOR_IN_REFERENCE")
        self.assertEqual(active["d20_scheduled_pay_date_candidate"], "")
        self.assertEqual(active["cash_per_historical_share_status"], "UNKNOWN")

    def test_old_event_with_same_date_is_outside_full_key(self):
        gap, reach, close, event, _ = fixture()
        event["signal"] = "2020-04-30"
        with self.assertRaisesRegex(ValueError, "не совпало число событий"):
            evidence_tables([gap], [reach], [close], [], [], [event], EMPTY_REFERENCE, EMPTY_REFERENCE)

    def test_duplicate_close_and_inconsistent_source_status_stop(self):
        gap, reach, close, event, _ = fixture()
        with self.assertRaisesRegex(ValueError, "повтор ключа"):
            evidence_tables([gap], [reach], [close, close], [], [], [event], EMPTY_REFERENCE, EMPTY_REFERENCE)
        close["admissible"] = "OK"
        with self.assertRaisesRegex(ValueError, "статус расходятся"):
            evidence_tables([gap], [reach], [close], [], [], [event], EMPTY_REFERENCE, EMPTY_REFERENCE)

    def test_located_but_unauthorized_metadata_cannot_change_admission(self):
        gap, reach, close, event, locator = fixture()
        locator["admission"] = "GRANTED"
        with self.assertRaisesRegex(ValueError, "не имеет ожидаемого статуса"):
            evidence_tables([gap], [reach], [close], [], [], [event], {"locators": [locator]}, EMPTY_REFERENCE)

    def test_missing_source_keeps_separate_execution_and_signal_mark(self):
        gap, reach, close, _, _ = fixture()
        gap.update(cohort="OLD", close_issue="SOURCE_MISSING", execution_issue="SOURCE_MISSING",
                   signal_mark_issue="insufficient_published_nominal_anchors", r25_event_rows="0")
        reach.update(cohort="OLD", applicability="ZERO_AFTER_EXIT", requires_source_if_held="NO")
        close.update(reason="SOURCE_MISSING", source_rows="0", source_close_usd="", cash_failure="")
        mark = {
            "signal": SIGNAL, "security_id": ISSUE, "admission": "UNKNOWN",
            "mark_status": "insufficient_published_nominal_anchors",
        }
        tables = evidence_tables([gap], [reach], [close], [close], [mark], [], EMPTY_REFERENCE, EMPTY_REFERENCE)
        price = tables["price_evidence.csv"][0]
        self.assertEqual(price["price_cause"], "MISSING_SOURCE_ROW")
        self.assertEqual(price["source_close_present"], "NO")
        self.assertEqual(price["execution_status"], "UNKNOWN")
        self.assertEqual(price["signal_mark_admission"], "UNKNOWN")
        self.assertEqual(tables["active_price_evidence.csv"], [])


if __name__ == "__main__":
    unittest.main()
