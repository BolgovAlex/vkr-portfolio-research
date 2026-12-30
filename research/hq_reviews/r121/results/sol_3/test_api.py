from copy import deepcopy
from pathlib import Path
from unittest import TestCase

from api import ORIGIN, T, UNKNOWN, accepted_releases, terms
from run import load_inputs


REPO = Path(__file__).resolve().parents[5]


def fictional_release(**changes):
    # Проверяется ветка приема фактов, эта строка не является историческим источником
    return dict(
        case_id=T, issue="3", model_origin=ORIGIN, issuer="AT&T Inc.",
        instrument="COMMON", status="DOCUMENTED", channel="FULL_SYNDICATION",
        evidence_id="TEST_ONLY_T_RELEASE", url="https://wire.example.invalid/att/test",
        document_date="2020-09-25", locator="Тестовый абзац",
        fact="Вымышленные факты для пробы перехода",
        sha256=UNKNOWN, known_at=UNKNOWN, unit="USD_per_historical_share",
        rate_usd="0.52", record_date="2020-10-12", due_date="2020-11-02",
    ) | changes


class TermsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous = load_inputs(REPO)["patches"]

    def test_no_evidence_preserves_previous_exactly_and_without_aliases(self):
        saved = deepcopy(self.previous)
        self.assertEqual(terms(self.previous, []), saved)
        result = terms(self.previous, None)
        self.assertEqual(result, saved)
        result[0]["new"] = "modified"
        self.assertEqual(self.previous, saved)

    def test_only_three_t_fields_change_for_complete_verified_release(self):
        evidence = fictional_release(ex_primary="2020-10-08", issuer_paid_date="2020-11-02")
        updated = terms(self.previous, [evidence])
        diff = [new for old, new in zip(self.previous, updated, strict=True) if old != new]
        self.assertEqual({row["field"] for row in diff}, {"rate_usd", "record_date", "due_date"})
        self.assertTrue(all(row["case_id"] == T and row["scope"] == "RETROSPECTIVE" for row in diff))
        self.assertEqual({row["field"]: row["new"] for row in diff},
                         dict(rate_usd="0.52", record_date="2020-10-12", due_date="2020-11-02"))
        self.assertTrue(all(row["evidence_id"] == evidence["evidence_id"] for row in diff))

    def test_wrong_date_class_case_or_candidate_does_not_upgrade(self):
        for changes in ({"instrument": "PREFERRED"}, {"document_date": "2021-09-25"},
                        {"model_origin": "2020-10-09"}, {"issue": "157"},
                        {"record_date": "2020-10-07"}, {"due_date": "2020-12-01"},
                        {"status": "CANDIDATE_ONLY"}, {"record_date": UNKNOWN},
                        {"due_date": UNKNOWN}, {"unit": "USD_per_depositary_share"},
                        {"channel": "PERIOD_REPORT"}, {"channel": "BUSINESS_WIRE"}):
            with self.subTest(changes=changes):
                self.assertEqual(terms(self.previous, [fictional_release(**changes)]), self.previous)

    def test_structural_errors_and_conflicting_releases_fail_explicitly(self):
        wrong = fictional_release()
        del wrong["due_date"]
        with self.assertRaisesRegex(ValueError, "MISSING_T_RELEASE_FIELD"):
            terms(self.previous, [wrong])
        with self.assertRaisesRegex(ValueError, "CONFLICTING_T_ISSUER_DECLARATIONS"):
            terms(self.previous, [fictional_release(), fictional_release(
                rate_usd="0.53", evidence_id="TEST_CONFLICT"
            )])
        with self.assertRaisesRegex(ValueError, "INVALID_OR_DUPLICATED_PREVIOUS_PATCH"):
            terms(self.previous + [self.previous[0]], [])
        with self.assertRaisesRegex(ValueError, "INVALID_T_WIRE_PUBLICATION_TIME"):
            accepted_releases([fictional_release(known_at="2020-09-25T13:00:00")])

    def test_existing_documented_data_cannot_be_overwritten_by_conflict(self):
        first = terms(self.previous, [fictional_release()])
        with self.assertRaisesRegex(ValueError, "T_RELEASE_CONFLICTS_WITH_PREVIOUS_VALUE"):
            terms(first, [fictional_release(rate_usd="0.51", evidence_id="TEST_CHANGED")])
