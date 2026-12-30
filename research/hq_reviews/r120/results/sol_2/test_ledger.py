from csv import DictReader, DictWriter
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import MICRO, ledger, ledger_with_audit
from run import calculate, calendar_only, read, write_result
from study import CANDIDATE, NO_SETTLEMENTS, NO_SETTLEMENTS_CANDIDATE, SOURCE, with_t_candidate


ROOT = Path(__file__).resolve().parents[5]


def sessions(*days, model="H"):
    return [dict(model=model, date=day) for day in days]


def accrual(*, origin="2020-02-06", issue="157", model="H", prior="175", rate="0.39", due="2020-03-01"):
    return dict(model=model, issue=issue, origin=origin, prior=prior, source_rate_usd_per_share=rate, source_due=due)


def payment(*, origin="2020-02-06", issue="157", model="H", day="2020-03-02", amount="68250000"):
    return dict(model=model, issue=issue, origin=origin, date=day, amount_micro=amount)


def patch(field, old, new, *, case="T|2020-10-08", status="DOCUMENTED"):
    return dict(case_id=case, field=field, old=old, new=new, unit="USD/share" if field == "rate_usd" else "date",
                status=status, evidence_id="TEST", known_at="UNKNOWN", scope="RETROSPECTIVE")


class LedgerTests(unittest.TestCase):
    def test_sunday_is_only_a_planned_date(self):
        dates = sessions("2020-03-03", "2020-02-06", "2020-03-02")
        result = ledger([accrual()], [], dates, [])
        self.assertEqual([row["date"] for row in result], ["2020-02-06", "2020-03-02", "2020-03-03"])
        self.assertEqual([row["rights_micro"] for row in result], [68_250_000] * 3)
        self.assertTrue(all(row["paid_micro"] == row["available_from_prior_micro"] == 0 for row in result))

    def test_settlement_is_spendable_only_from_the_following_session(self):
        dates = sessions("2020-02-06", "2020-03-02", "2020-03-03")
        rows, keys, _ = ledger_with_audit([accrual()], [payment()], dates, [])
        self.assertEqual([(row["rights_micro"], row["paid_micro"], row["available_from_prior_micro"]) for row in rows],
                         [(68_250_000, 0, 0), (0, 68_250_000, 0), (0, 0, 68_250_000)])
        self.assertEqual(keys[0]["available_date"], "2020-03-03")

    def test_last_session_closes_right_without_claiming_an_available_date(self):
        rows, keys, _ = ledger_with_audit([accrual()], [payment()], sessions("2020-02-06", "2020-03-02"), [])
        self.assertEqual((rows[-1]["paid_micro"], rows[-1]["rights_micro"], rows[-1]["available_from_prior_micro"]),
                         (68_250_000, 0, 0))
        self.assertEqual((keys[0]["status"], keys[0]["available_date"]), ("SETTLED", None))

    def test_observed_date_is_not_overridden_by_planned_date(self):
        dates = sessions("2020-02-06", "2020-02-28", "2020-03-02")
        result = ledger([accrual()], [payment(day="2020-02-28")], dates, [])
        self.assertEqual(result[-1]["available_from_prior_micro"], 68_250_000)

    def test_known_zero_is_independent_of_missing_terms(self):
        dates = sessions("2020-02-06", "2020-03-02")
        rows, keys, _ = ledger_with_audit([accrual(prior="0", rate="", due="UNKNOWN")], [], dates, [])
        self.assertEqual((keys[0]["accrued_micro"], keys[0]["status"]), (0, "ZERO_RECORDED"))
        self.assertTrue(all(row["unknown_open"] == 0 and row["rights_micro"] == 0 for row in rows))

    def test_reported_payment_cannot_supply_missing_rate_or_quantity(self):
        dates = sessions("2020-02-06", "2020-03-02", "2020-03-03")
        companion = accrual(issue="200", prior="1", rate="2")
        extra = payment(issue="200", amount="2000000")
        for a, status in ((accrual(rate="UNKNOWN"), "UNVERIFIED_RATE"),
                          (accrual(prior="", rate="0.39"), "UNVERIFIED_QUANTITY")):
            with self.subTest(status=status):
                rows, rights, confirmed = ledger_with_audit([a, companion], [payment(), extra], dates, [])
                self.assertIsNone(rows[0]["earned_micro"])
                self.assertIsNone(rows[1]["rights_micro"])
                self.assertIsNone(rows[1]["paid_micro"])
                self.assertEqual(rows[1]["available_from_prior_micro"], 0)
                self.assertIsNone(rows[2]["available_from_prior_micro"])
                self.assertEqual(rows[2]["unknown_open"], 1)
                self.assertEqual(confirmed[2]["known_available_from_prior_micro"], 2 * MICRO)
                key = next(x for x in rights if x["issue"] == "157")
                self.assertEqual(key["status"], status)
                self.assertIsNone(key["posted_micro"])
                self.assertEqual(key["observed_paid_micro"], 68_250_000)

    def test_unquantified_payment_retains_known_nominal(self):
        dates = sessions("2020-02-06", "2020-03-02", "2020-03-03")
        rows, records, _ = ledger_with_audit([accrual()], [payment(amount="UNKNOWN")], dates, [])
        self.assertEqual(rows[-1]["rights_micro"], 68_250_000)
        self.assertEqual(rows[-1]["unknown_open"], 0)
        self.assertIsNone(rows[-1]["available_from_prior_micro"])
        self.assertEqual(records[0]["status"], "UNKNOWN_SETTLEMENT_AMOUNT")

    def test_subsequent_zero_shares_do_not_cancel_the_earlier_right(self):
        dates = sessions("2020-02-06", "2020-02-28", "2020-03-02", "2020-03-03")
        zero_after_sale = accrual(origin="2020-02-28", prior="0")
        rows, rights, _ = ledger_with_audit([accrual(), zero_after_sale], [payment()], dates, [])
        self.assertEqual((rows[1]["earned_micro"], rows[1]["rights_micro"]), (0, 68_250_000))
        self.assertEqual(rows[3]["available_from_prior_micro"], 68_250_000)
        self.assertEqual({row["status"] for row in rights}, {"SETTLED", "ZERO_RECORDED"})

    def test_duplicate_or_inconsistent_accounting_is_an_explicit_conflict(self):
        dates = sessions("2020-02-06", "2020-03-02")
        failures = [
            ([accrual(), accrual()], [], "Двойное начисление"),
            ([accrual()], [payment(), payment()], "Повторное погашение"),
            ([accrual()], [payment(amount="68250001")], "расходится с номиналом"),
            ([accrual()], [payment(issue="200")], "без ранее возникшего права"),
            ([accrual()], [payment(day="2020-03-01")], "вне календаря"),
        ]
        for accrued, paid, reason in failures:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                ledger(accrued, paid, dates, [])

    def test_documented_patch_updates_exact_key_and_date_without_actual_cash(self):
        a = accrual(issue="3", origin="2020-10-08", prior="166", rate="UNKNOWN", due="UNKNOWN")
        other = accrual(issue="3", origin="2020-10-09", prior="1", rate="0.40", due="2020-11-02")
        dates = sessions("2020-10-08", "2020-10-09", "2020-11-02", "2020-11-03")
        supplied = [patch("rate_usd", "UNKNOWN", "13/25"), patch("due_date", "UNKNOWN", "2020-11-02"),
                    patch("issuer_paid_date", "UNKNOWN", "2020-11-02")]
        without, keys, _ = ledger_with_audit([a, other], [], dates, supplied)
        first = next(row for row in keys if row["origin"] == "2020-10-08")
        self.assertEqual((first["source_rate"], first["rate"], first["due"], first["rate_status"]),
                         (None, Fraction(13, 25), "2020-11-02", "DOCUMENTED"))
        self.assertEqual(without[-1]["rights_micro"], 86_720_000)
        self.assertEqual(without[-1]["available_from_prior_micro"], 0)
        dated = payment(issue="3", origin=a["origin"], day="2020-11-02", amount="86320000")
        recorded = ledger([a, other], [dated], dates, supplied)
        self.assertEqual((recorded[2]["available_from_prior_micro"], recorded[-1]["available_from_prior_micro"]),
                         (0, 86_320_000))

    def test_due_only_or_conflict_cannot_impute_a_rate(self):
        a = accrual(issue="3", origin="2020-10-08", rate="UNKNOWN", due="UNKNOWN")
        dates = sessions("2020-10-08")
        rows, keys, _ = ledger_with_audit([a], [], dates, [patch("due_date", "UNKNOWN", "2020-11-02"),
                                                           patch("rate_usd", "UNKNOWN", "UNKNOWN", status="CONFLICT")])
        self.assertIsNone(rows[0]["earned_micro"])
        self.assertEqual((keys[0]["rate_status"], keys[0]["due"]), ("CONFLICT", "2020-11-02"))
        with self.assertRaisesRegex(ValueError, "Прежнее значение"):
            ledger([a], [], dates, [patch("rate_usd", "0.39", "0.52")])
        with self.assertRaisesRegex(ValueError, "Дубликат поправки"):
            duplicate = patch("due_date", "UNKNOWN", "2020-11-02")
            ledger([a], [], dates, [duplicate, duplicate])
        with self.assertRaisesRegex(ValueError, "Недопустимый статус"):
            ledger([a], [], dates, [patch("rate_usd", "UNKNOWN", "0.52", status="CANDIDATE_ONLY")])


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.summary = calculate(ROOT)

    def test_reconciles_every_reference_field_known_under_candidate(self):
        self.assertEqual(self.summary["input_counts"], dict(accruals=420, observed_settlements=379, calendar_dates=759))
        source = self.summary["comparison"][SOURCE]
        candidate = self.summary["comparison"][CANDIDATE]
        self.assertEqual(source["statuses_by_right"]["SETTLED"], 376)
        self.assertEqual(source["statuses_by_right"]["UNVERIFIED_RATE"], 3)
        self.assertEqual(source["statuses_by_field"]["rights_micro"], {"MATCH": 585, "ACCOUNT_UNKNOWN": 174})
        self.assertEqual(candidate["statuses_by_right"]["SETTLED"], 379)
        self.assertEqual(candidate["statuses_by_field"]["rights_micro"], {"MATCH": 759})
        self.assertEqual(candidate["statuses_by_field"]["paid_micro"], {"MATCH": 756, "REFERENCE_UNKNOWN": 3})
        self.assertEqual(candidate["statuses_by_field"]["earned_micro"], {"MATCH": 756, "REFERENCE_UNKNOWN": 3})

    def test_r43_and_r68_fe_stay_independent(self):
        for row in self.result["strict_fe"]:
            self.assertEqual((row["paid_micro"], row["available_from_prior_micro"], row["original_status"]), (0, 0, "STOP"))
            self.assertEqual(row["rights_micro"], {"H": 68_250_000, "B": 0, "M": 64_350_000}[row["model"]])
        fe = {row["model"]: row for row in self.result["event_effect"] if row["symbol"] == "FE"}
        self.assertEqual((fe["H"]["source_posted_micro"], fe["H"]["source_available_date"]), (68_250_000, "2020-03-03"))

    def test_hypothesis_preserves_status_and_no_payout_case(self):
        events = {row["model"]: row for row in self.result["event_effect"] if row["symbol"] == "T"}
        for model, result in events.items():
            cents = {"B": 10816, "H": 8632, "M": 8684}[model]
            self.assertEqual((result["source_rate"], result["source_due"], result["terms_status"], result["admission"]),
                             (None, None, "CANDIDATE_ONLY", "NOT_GRANTED"))
            self.assertEqual((result["candidate_posted_micro"], result["remaining_without_settlement_micro"]),
                             (cents * 10_000, cents * 10_000))
            self.assertEqual(result["candidate_available_date"], "2020-11-03")
        for mode in (NO_SETTLEMENTS, NO_SETTLEMENTS_CANDIDATE):
            no_payment = [row for row in self.result["r68_daily"] if row["mode"] == mode]
            self.assertTrue(all(row["paid_micro"] == row["available_from_prior_micro"] == 0 for row in no_payment))
        conditional = [row for row in self.result["r68_keys"]
                       if row["mode"] == CANDIDATE and row["case_id"] == "T|2020-10-08"]
        self.assertTrue(all(row["source_rate"] is None and row["rate_status"] == "CANDIDATE_ONLY" for row in conditional))

    def test_actual_prefix_file_physically_lacks_future_settlement_records(self):
        cut = "2020-10-30"
        fields = ("model", "issue", "origin", "date", "amount_micro")
        full_payments = read(ROOT, "settlements")
        old = [row for row in full_payments if row["date"] <= cut]
        self.assertLess(len(old), len(full_payments))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "prefix.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(old)
            with path.open(encoding="utf-8", newline="") as stream:
                physical = list(DictReader(stream))
        self.assertFalse(any(row["issue"] == "3" and row["origin"] == "2020-10-08" for row in physical))
        dates = [row for row in calendar_only(ROOT) if row["date"] <= cut]
        inputs = [row for row in read(ROOT, "accruals") if row["origin"] <= cut]
        tape = ledger(inputs, physical, dates, [])
        fields = ("model", "date", "earned_micro", "paid_micro", "rights_micro", "available_from_prior_micro", "unknown_open")
        expected = [{name: row[name] for name in fields} for row in self.result["r68_daily"]
                    if row["mode"] == SOURCE and row["date"] <= cut]
        self.assertEqual(tape, expected)
        self.assertEqual(self.summary["prefix_pass"], 24)

    def test_cannot_lift_candidate_status_by_copying_wrong_identity(self):
        source = read(ROOT, "accruals")
        candidate = read(ROOT, "candidate")
        self.assertEqual(candidate[0]["ex_scope"], "OTHER_VENUE_SAME_ISIN")
        with self.assertRaisesRegex(ValueError, "другому выпуску"):
            with_t_candidate(source, [dict(candidate[0], issue="157")], read(ROOT, "needs"))
        with self.assertRaisesRegex(ValueError, "доказательный статус"):
            with_t_candidate(source, [dict(candidate[0], status="DOCUMENTED")], read(ROOT, "needs"))

    def test_standard_patch_schema_reaches_each_real_t_key_in_an_author_fixture(self):
        source = read(ROOT, "accruals")
        candidate = read(ROOT, "candidate")[0]
        self.assertEqual(candidate["status"], "CANDIDATE_ONLY")
        # Искусственное свидетельство проверяет интерфейс и не входит в опубликованные поправки
        supplied = [
            patch("rate_usd", "UNKNOWN", candidate["gross_per_historical_share"]),
            patch("due_date", "UNKNOWN", candidate["scheduled_pay_date"]),
        ]
        rows, keys, _ = ledger_with_audit(source, read(ROOT, "settlements"), calendar_only(ROOT), supplied)
        published = [row for row in self.result["r68_daily"] if row["mode"] == CANDIDATE]
        self.assertEqual(rows, [{f: row[f] for f in rows[0]} for row in published])
        derived = [row for row in keys if row["case_id"] == "T|2020-10-08"]
        self.assertEqual({row["model"] for row in derived}, {"B", "H", "M"})
        self.assertTrue(all(row["rate_status"] == row["due_status"] == "DOCUMENTED" for row in derived))
        self.assertTrue(all(row["rate_evidence"] == row["due_evidence"] == "TEST" for row in derived))

    def test_public_artifacts_preserve_stop_and_unknown(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            write_result(ROOT, output)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["restrictions"]["original_R43"], "STOP")
            self.assertEqual(summary["restrictions"]["T_rate_and_due_documented"], "UNKNOWN")
