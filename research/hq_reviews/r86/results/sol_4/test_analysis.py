import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from analysis import StudyStop, close_runs, gap_rows, key, paired_observations, quote_index
from run import HUB, read_csv, run


ROOT = Path(__file__).resolve().parents[5]
DATE = "2021-08-31"
OLD = "2021-07-30"


def row(phase, code, price, *, date=DATE, signal=OLD, year="2021", ordinal="1"):
    record = {"year": year, "signal": signal if phase == "CLOSE" else date, "security_id": code, "ordinal": ordinal,
              "rows": "1" if price is not None else "0", "status": "CONDITIONAL" if price is not None else "UNKNOWN",
              "reason": "OK" if price is not None else "ABSENT", "cents": str(price) if price is not None else ""}
    if phase == "CLOSE":
        record.update(date=date, event_rows="0")
    return record


def recovered(phase, code, price, **fields):
    return {"year": "2021", "signal": OLD if phase == "CLOSE" else DATE, "date": DATE, "security_id": code,
            "kind": phase, "reason": "ABSENT", "focus": "0", "candidate_cents": str(price) if price is not None else "",
            "conditional_cents": "", "source_status": "conditional_nominal_vendor_close", "cash_failure": "1",
            "basis_failure": "0", "factor": "1.0", "result": "UNKNOWN", **fields}


class DatedEvidenceTests(unittest.TestCase):
    def test_exact_on_one_date_preserves_each_signals_origin(self):
        closes = quote_index([row("CLOSE", "A", None)], "CLOSE")
        marks = quote_index([row("MARK", "A", 2000)], "MARK")
        got, = gap_rows([recovered("CLOSE", "A", 2000)], closes, marks)
        self.assertEqual((got["date"], got["signal"], got["other_signal"], got["other_phase"]), (DATE, OLD, DATE, "MARK"))
        self.assertEqual((got["comparison"], got["candidate_minus_other_bp"], got["scale_evidence"], got["independent_close"]),
                         ("EXACT", Fraction(0), "UNKNOWN", "UNKNOWN"))

    def test_other_issue_or_later_date_supplies_no_price(self):
        closes = quote_index([row("CLOSE", "A", None)], "CLOSE")
        marks = quote_index([row("MARK", "B", 2000), row("MARK", "A", 2000, date="2021-09-30")], "MARK")
        got, = gap_rows([recovered("CLOSE", "A", 2000)], closes, marks)
        self.assertEqual((got["comparison"], got["other_phase_cents"], got["other_reason"], got["candidate_minus_other_bp"]),
                         ("NO_OTHER", None, "OTHER_SECURITY_NOT_LISTED", None))

    def test_both_missing_and_other_only_dont_substitute_cents(self):
        closes = quote_index([row("CLOSE", "A", None), row("CLOSE", "B", 1300)], "CLOSE")
        marks = quote_index([row("MARK", "A", None), row("MARK", "B", None)], "MARK")
        no_other, other_only = gap_rows([recovered("CLOSE", "A", 2000), recovered("MARK", "B", None)], closes, marks)
        self.assertEqual((no_other["comparison"], no_other["other_status"], no_other["other_reason"]), ("NO_OTHER", "UNKNOWN", "ABSENT"))
        self.assertEqual((other_only["comparison"], other_only["other_phase_cents"], other_only["candidate_cents"], other_only["other_signal"]),
                         ("OTHER_ONLY", 1300, None, OLD))
        self.assertTrue(all(result["candidate_minus_other_bp"] is None for result in (no_other, other_only)))

    def test_one_cent_and_doubled_price_conflicts_use_other_phase_denominator(self):
        closes = quote_index([row("CLOSE", "A", None), row("CLOSE", "B", None)], "CLOSE")
        marks = quote_index([row("MARK", "A", 5555), row("MARK", "B", 1000)], "MARK")
        cent, doubled = gap_rows([recovered("CLOSE", "A", 5554), recovered("CLOSE", "B", 2000)], closes, marks)
        self.assertEqual((cent["comparison"], cent["candidate_minus_other_cents"], cent["candidate_minus_other_bp"]),
                         ("CONFLICT", -1, Fraction(-10000, 5555)))
        self.assertEqual((doubled["comparison"], doubled["candidate_minus_other_bp"], doubled["scale_evidence"]),
                         ("CONFLICT", Fraction(10000), "UNKNOWN"))
        factor, = gap_rows([recovered("CLOSE", "B", None, factor="2.0", basis_failure="1")], closes, marks)
        self.assertEqual((factor["comparison"], factor["scale_evidence"], factor["independent_close"]),
                         ("OTHER_ONLY", "S04_BASIS_FLAG", "UNKNOWN"))

    def test_shared_key_and_new_membership_have_separate_denominators(self):
        closes = quote_index([row("CLOSE", "A", 100), row("CLOSE", "B", 199, ordinal="")], "CLOSE")
        marks = quote_index([row("MARK", "A", 100, ordinal=""), row("MARK", "B", 200), row("MARK", "C", 300)], "MARK")
        paired, denominator, dates = paired_observations(closes, marks)
        self.assertEqual(dates, {("2021", DATE)})
        self.assertEqual([(got["security_id"], got["group"], got["comparison"], got["close_minus_mark_bp"]) for got in paired],
                         [("A", "EXIT", "EXACT", Fraction(0)), ("B", "NEW", "CONFLICT", Fraction(-50))])
        self.assertEqual(dict(denominator["2021", "NEW"]), {"union_keys": 2, "paired_keys": 1, "mark_only_keys": 1})

    def test_duplicate_phase_key_and_foreign_signal_raise_stop(self):
        a = row("CLOSE", "A", None)
        with self.assertRaisesRegex(StudyStop, "DUPLICATE_PHASE_DATE_SECURITY"):
            quote_index([a, dict(a, signal="2021-06-30")], "CLOSE")
        with self.assertRaisesRegex(StudyStop, "GAP_KEY_OUTSIDE_PHASE"):
            gap_rows([recovered("CLOSE", "A", 1000, signal="2021-06-30")], quote_index([a], "CLOSE"), {})

    def test_runs_break_at_quote_or_gap_in_security_universe(self):
        dates = ["2021-01-04", "2021-01-05", "2021-01-06", "2021-01-07", "2021-01-08", "2021-01-11"]
        earlier = "2020-12-31"
        history = [row("CLOSE", "A", None, date=dates[i], signal=earlier) for i in (0, 1, 3, 5)]
        history.append(row("CLOSE", "A", 100, date=dates[4], signal=earlier))
        history.append(row("CLOSE", "B", None, date=dates[2], signal=earlier))
        prior_date = "2019-12-31"
        history.append(row("CLOSE", "A", None, date=prior_date, signal="2019-11-29", year="2019"))
        index = quote_index(history, "CLOSE")
        focus = {key(dict(history[0]), "CLOSE")}
        series = close_runs(index, {"2019": [prior_date], "2021": dates}, focus)
        self.assertEqual([(part["year"], part["security_id"], part["date"], part["sessions"]) for part in series],
                         [("2019", "A", prior_date, 1), ("2021", "A", dates[0], 2), ("2021", "A", dates[3], 1),
                          ("2021", "A", dates[5], 1), ("2021", "B", dates[2], 1)])
        self.assertEqual(sum(part["focus_keys"] for part in series), 1)


class DeliverableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        cls.output = Path(cls.work.name) / "out"
        status = run(ROOT, cls.output)
        cls.summary = json.loads((cls.output / "summary.json").read_bytes())
        if status != "OK":
            raise AssertionError(cls.summary)

    def test_denominators_by_year_and_ordered_csv(self):
        expected = {"2019": (389, 358, 354), "2021": (435, 394, 375)}
        for year, counts in expected.items():
            data = self.summary["starts"][year]
            self.assertEqual(data["paired_dates"], 11)
            metrics = data["price_pairs"]
            self.assertEqual(tuple(metrics[name] for name in ("union_keys", "paired_keys", "both_known")), counts)
            self.assertEqual(metrics["cents_difference_distribution"], {"0": counts[2]})
        for name in ("pairs.csv", "gaps.csv", "independent_queue.csv", "close_runs.csv"):
            rows = read_csv(self.output / name)
            self.assertEqual(list(rows[0])[:4], ["year", "signal", "date", "security_id"])
            keys = [key(row, row["phase"]) for row in rows]
            self.assertEqual(keys, sorted(set(keys)))

    def test_all_gaps_and_queue_preserve_unknown_admission(self):
        gaps = read_csv(self.output / "gaps.csv")
        self.assertEqual(list(gaps[0])[4:8], ["phase", "other_phase_cents", "candidate_cents", "comparison"])
        stats = self.summary["gaps"]
        self.assertEqual((len(gaps), stats["with_candidate"], stats["known_other"]), (424, 36, 11))
        self.assertEqual(stats["outcomes"], {"CONFLICT": 0, "EXACT": 7, "NO_OTHER": 413, "OTHER_ONLY": 4})
        self.assertTrue(all(row["candidate_minus_other_bp"] == "" for row in gaps if row["comparison"] in ("OTHER_ONLY", "NO_OTHER")))
        queue = read_csv(self.output / "independent_queue.csv")
        approved = [row for row in read_csv(ROOT / HUB / "r86/queue.csv") if row["focus"] == "1" and row["kind"] in ("CLOSE", "MARK")]
        self.assertEqual({key(row, row["phase"]) for row in queue}, {key(row, row["kind"]) for row in approved})
        self.assertEqual(sum(row["recovery"] == "CASH_ONLY" for row in queue), 4)
        self.assertEqual(sum(row["comparison"] == "EXACT" and row["recovery"] == "UNKNOWN" for row in queue), 4)
        self.assertTrue(all(row["independent_close"] == "UNKNOWN" for row in queue))
        self.assertEqual(self.summary["spans"]["gap_keys"], 408)
        self.assertEqual(self.summary["spans"]["max_sessions"], 148)

    def test_rejected_input_produces_a_stop_summary_without_tables(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = root / HUB / "r86/sol_4.sha256"
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(b"incorrect manifest\n")
            output = root / "out"
            self.assertEqual(run(root, output), "STOP")
            self.assertEqual([path.name for path in output.iterdir()], ["summary.json"])
            self.assertEqual(json.loads((output / "summary.json").read_bytes())["reason"], "MANIFEST_CHANGED")


if __name__ == "__main__":
    unittest.main()
