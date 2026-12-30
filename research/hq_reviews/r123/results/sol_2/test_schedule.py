from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import AFTER_WINDOW, FIELDS, apply_resolved, schedule, schedule_details
from run import TASK, write_result
from study import calculate, read


ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / TASK / "shared"


def session(day, *, year="2019", model="H"):
    return dict(year=year, model=model, date=day)


def claim(day, issue, amount, due, *, year="2019", model="H", prior="15", rate="UNKNOWN"):
    return dict(session(day, year=year, model=model), issue=issue, amount=amount, due=due,
                prior=prior, rate=rate, corrected="0")


def verified(issue="274", day="2019-05-31", *, rate="1/2", due="2019-06-07", match="EX", refs="sol_1-test"):
    return dict(issue=issue, date=day, rate=rate, due=due, match=match, refs=refs, reason="AUTHOR_FIXTURE")


class ScheduleTests(unittest.TestCase):
    def test_exact_string_api_and_no_mutation(self):
        dates = [session("2019-03-04"), session("2019-03-01")]
        rights = [claim("2019-03-01", "A", "1/3", "2019-03-04")]
        pristine = deepcopy((dates, rights))
        rows = schedule(dates, rights)
        self.assertEqual((dates, rights), pristine)
        self.assertEqual(list(rows[0]), list(FIELDS))
        self.assertTrue(all(isinstance(value, str) for row in rows for value in row.values()))
        self.assertEqual([x["date"] for x in rows], ["2019-03-04", "2019-03-01"])
        self.assertEqual([x["open_total"] for x in rows], ["1/3", "1/3"])
        self.assertEqual([x["due_total"] for x in rows], ["1/3", "0"])

    def test_weekend_counts_only_at_passed_closure_without_payment(self):
        dates = [session(day) for day in ("2019-03-01", "2019-03-04", "2019-03-05")]
        detail = schedule_details(dates, [claim("2019-03-01", "A", "105.56", "2019-03-03")])
        self.assertEqual([x["known_due"] for x in detail], ["0", "2639/25", "2639/25"])
        self.assertEqual([x["known_open"] for x in detail], ["2639/25"] * 3)
        self.assertEqual([x["available_for_purchases"] for x in detail], ["0"] * 3)

    def test_unknown_amount_with_future_known_date_does_not_spoil_due(self):
        dates = [session(day) for day in ("2019-03-01", "2019-03-04")]
        rights = [claim("2019-03-01", "A", "UNKNOWN", "2019-03-04"),
                  claim("2019-03-01", "B", "5/2", "2019-03-01")]
        early, late = schedule(dates, rights)
        self.assertEqual((early["known_open"], early["open_total"], early["known_due"], early["due_total"]),
                         ("5/2", "UNKNOWN", "5/2", "5/2"))
        self.assertEqual((late["known_due"], late["due_total"], late["unknown_dates"]), ("5/2", "UNKNOWN", "0"))

    def test_known_nominal_with_unknown_date_is_separate(self):
        dates = [session("2019-03-01")]
        row = schedule_details(dates, [claim("2019-03-01", "A", "7.20", "UNKNOWN")])[0]
        self.assertEqual((row["known_open"], row["open_total"], row["known_undated"]), ("36/5", "36/5", "36/5"))
        self.assertEqual((row["known_due"], row["due_total"], row["unknown_amounts"], row["unknown_dates"]),
                         ("0", "UNKNOWN", "0", "1"))

    def test_after_window_and_zero_are_distinct_from_unknown_date_amount(self):
        dates = [session("2019-12-31")]
        rows = [claim("2019-12-31", "A", "9", AFTER_WINDOW),
                claim("2019-12-31", "B", "UNKNOWN", AFTER_WINDOW),
                claim("2019-12-31", "C", "0", "UNKNOWN")]
        right = schedule_details(dates, rows)[0]
        self.assertEqual((right["known_open"], right["open_total"], right["known_not_due"], right["not_due_total"]),
                         ("9", "UNKNOWN", "9", "UNKNOWN"))
        self.assertEqual((right["known_due"], right["due_total"], right["unknown_amounts"], right["unknown_dates"]),
                         ("0", "0", "1", "1"))

    def test_books_do_not_carry_rights_on_same_calendar_date(self):
        d = "2019-12-31"
        dates = [session(d, year="2020"), session(d, model="M"), session(d)]
        result = schedule(dates, [claim(d, "A", "10.07", "2020-01-02")])
        self.assertEqual([row["open_total"] for row in result], ["0", "0", "1007/100"])
        self.assertEqual([row["due_total"] for row in result], ["0", "0", "0"])

    def test_prior_due_does_not_appear_before_the_right(self):
        dates = [session("2019-02-28"), session("2019-03-01")]
        result = schedule(dates, [claim("2019-03-01", "A", "8/3", "2019-02-28")])
        self.assertEqual([row["due_total"] for row in result], ["0", "8/3"])

    def test_invalid_key_date_amount_and_duplicates_raise(self):
        d = "2019-03-01"
        row = claim(d, "A", "5", d)
        cases = [
            ([session(d), session(d)], [row], "calendar.*дубликат"),
            ([session(d)], [row, row], "claims.*дубликат"),
            ([session(d)], [dict(row, year="2020")], "claims.*вне"),
            ([session(d)], [dict(row, date="2019-03-04")], "claims.*вне"),
            ([session(d)], [dict(row, due="2019-02-29")], "claims.*дата"),
            ([session(d)], [dict(row, amount="1/0")], "claims.*число"),
            ([session(d)], [dict(row, amount="-1")], "claims.*отрицательный"),
            ([session(d)], [{field: val for field, val in row.items() if field != "amount"}], "claims.*поле"),
        ]
        for calendar, claims, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                schedule(calendar, claims)


class EvidenceContractTests(unittest.TestCase):
    def test_validated_fields_apply_to_each_book_without_paying(self):
        day = "2019-05-31"
        due = "2019-06-07"
        raw = [claim(day, "274", "UNKNOWN", "UNKNOWN", prior="15"),
               claim(day, "274", "UNKNOWN", "UNKNOWN", model="B", prior="4")]
        copy = deepcopy(raw)
        converted = apply_resolved(raw, [verified()])
        self.assertEqual(raw, copy)
        self.assertEqual([r["amount"] for r in converted], ["15/2", "2"])
        self.assertEqual([r["corrected"] for r in converted], ["1", "1"])
        dates = [session(day), session(due), session(day, model="B"), session(due, model="B")]
        rows = schedule_details(dates, converted)
        self.assertEqual([row["due_total"] for row in rows], ["0", "15/2", "0", "2"])
        self.assertTrue(all(row["available_for_purchases"] == "0" for row in rows))

    def test_rate_and_date_are_independent_updates(self):
        day = "2019-05-31"
        law = [claim(day, "274", "UNKNOWN", "UNKNOWN")]
        just_rate = apply_resolved(law, [verified(due="UNKNOWN")])
        just_date = apply_resolved(law, [verified(rate="UNKNOWN")])
        rate_state = schedule([session(day)], just_rate)[0]
        date_state = schedule([session(day)], just_date)[0]
        self.assertEqual((rate_state["open_total"], rate_state["due_total"]), ("15/2", "UNKNOWN"))
        self.assertEqual((date_state["open_total"], date_state["due_total"]), ("UNKNOWN", "0"))

    def test_unverified_or_off_scope_terms_never_fill_fields(self):
        t = claim("2020-10-08", "3", "UNKNOWN", "UNKNOWN", year="2020")
        h = claim("2019-05-31", "274", "UNKNOWN", "UNKNOWN")
        for fact in (verified(match="UNKNOWN"), verified(refs="UNKNOWN"), verified(refs="unverified-doc"),
                     verified(day="2019-05-30"), verified("3", "2020-10-08")):
            with self.subTest(fact=fact):
                self.assertEqual(apply_resolved([t, h], [fact]), [t, h])
        with self.assertRaisesRegex(ValueError, "resolved.*дубликат"):
            apply_resolved([h], [verified(), verified()])

    def test_existing_fields_are_preserved(self):
        h = claim("2019-05-31", "274", "3", "2019-06-10", rate="1/5")
        self.assertEqual(apply_resolved([h], [verified()]), [h])


class PublishedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result, cls.summary = calculate(SHARED)

    def test_all_books_and_cross_year_rights(self):
        s = self.summary
        self.assertEqual((s["dates"], s["books"], s["claim_keys"], s["known_amount_count"]), (2280, 9, 343, 321))
        self.assertEqual((s["amount_unknown_count"], s["due_unknown_count"], s["unknown_target_amounts"],
                          s["unknown_excluded_t_amounts"]), (22, 22, 19, 3))
        self.assertEqual((s["after_window_keys"], s["sentinel_after_window_count"]), (17, 6))
        before, fresh = s["comparison_at_boundary"]
        self.assertEqual(before["date"], fresh["date"])
        self.assertEqual((before["known_not_due"], fresh["known_open"], fresh["known_due"]),
                         ("1007/100", "0", "0"))
        self.assertEqual(s["prefix_checks"], {"MATCH": 5})

    def test_control_b_masks_and_h_unknown_claim(self):
        q = {(row["scenario"], row["date"]): row for row in self.result["sensitivity_b"]}
        self.assertEqual(q["BASE", "2019-03-01"]["focus_amount"], "2639/25")
        self.assertEqual(q["BASE", "2019-03-04"]["focus_stage"], "DUE_UNCONFIRMED")
        self.assertEqual(q["RATE_HIDDEN", "2019-02-28"]["due_total"], "0")
        self.assertEqual(q["RATE_HIDDEN", "2019-03-01"]["due_total"], "UNKNOWN")
        self.assertEqual(q["DUE_HIDDEN", "2019-02-13"]["known_undated"], "2639/25")
        h = next(row for row in self.result["unconfirmed_h"] if row["date"] == "2019-05-31")
        self.assertEqual((h["known_open"], h["known_due"], h["due_total"]), ("169357/200", "246347/400", "UNKNOWN"))

    def test_direct_day_by_day_count_agrees_with_incremental_schedule(self):
        books = defaultdict(list)
        for right in read(SHARED, "claims"):
            books[right["year"], right["model"]].append(right)
        for day in self.result["daily_schedule"]:
            visible = [r for r in books[day["year"], day["model"]] if r["date"] <= day["date"]]
            known_open = sum(Fraction(r["amount"]) for r in visible if r["amount"] != "UNKNOWN")
            due = [r for r in visible if r["due"] not in ("UNKNOWN", AFTER_WINDOW) and r["due"] <= day["date"]]
            known_due = sum(Fraction(r["amount"]) for r in due if r["amount"] != "UNKNOWN")
            self.assertEqual((Fraction(day["known_open"]), Fraction(day["known_due"])), (known_open, known_due))
            self.assertEqual(day["unknown_amounts"], str(sum(r["amount"] == "UNKNOWN" for r in visible)))
            self.assertEqual(day["unknown_dates"], str(sum(r["due"] == "UNKNOWN" for r in visible)))
            unassigned = any(r["due"] == "UNKNOWN" and r["amount"] != "0" for r in visible)
            self.assertEqual(day["due_total"] == "UNKNOWN", unassigned or any(r["amount"] == "UNKNOWN" for r in due))

    def test_writer_preserves_stop_and_unknown_and_no_new_hits(self):
        with TemporaryDirectory() as work:
            output = Path(work) / "output"
            write_result(ROOT, output)
            doc = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["restrictions"]["broker_settlement"], "UNKNOWN")
            self.assertEqual(doc["restrictions"]["new_trading"], "STOP")
            self.assertEqual(doc["restrictions"]["published_documentary_patches_applied"], "0")
            self.assertIn("105,56", (output / "section.md").read_text(encoding="utf-8"))
