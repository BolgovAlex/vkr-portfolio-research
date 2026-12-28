import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from analysis import UNKNOWN, exit_limit, select
from run import SWITCH_DATE, apply, cut_inputs, load_year, queries, read_csv, run


ROOT = Path(__file__).resolve().parents[5]


def sample(phase, date):
    keep = [f"KEEP.{i:02}" for i in range(13)]
    new = [f"NEW.{i}" for i in range(3)]
    retired = [f"EXIT.{i}" for i in range(3)]
    active = keep + new
    previous = keep + retired
    history = previous + ["OLD.0", "NEW.1"]
    signal = "2019-01-31"
    schedule = {"year": "2019", "signal": signal, "next_session": "2019-02-01", "end": "2019-02-28",
                "slot": "2", "replaced": "0"}
    ordinal = {code: str(i) for i, code in enumerate(active, 1)}
    rows = []
    for code in sorted(set(active + history)):
        row = {"year": "2019", "signal": signal, "security_id": code, "ordinal": ordinal.get(code, ""),
               "rows": "1", "status": "CONDITIONAL", "reason": "OK", "cents": "1234"}
        if phase == "close":
            row.update(date=date, event_rows="0")
        rows.append(row)
    return {"year": "2019", "signal": signal, "date": date, "phase": phase, "schedule": schedule, "active": active,
            "previous_active": previous, "previously_seen": history, "rows": rows}


def flags(row):
    return tuple(row[name] for name in ("incoming_possible", "order_possible", "price_possible", "mandatory_active_mark"))


class DatedTests(unittest.TestCase):
    def test_phase_flags_and_returning_issue(self):
        cases = (
            ("mark", "2019-01-31", ((1, 1, 1, 1), (0, 1, 1, 1), (1, 1, 1, 0), (0, 0, 0, 0))),
            ("close", "2019-02-01", ((1, 1, 1, 0), (0, 1, 1, 0), (1, 1, 1, 0), (0, 0, 0, 0))),
            ("close", "2019-02-28", ((1, 0, 1, 0), (1, 0, 1, 0), (1, 0, 1, 0), (0, 0, 0, 0))),
        )
        for phase, date, expected in cases:
            with self.subTest(phase=phase, date=date):
                query = sample(phase, date)
                self.assertIn("NEW.1", query["previously_seen"])
                self.assertNotIn("NEW.1", query["previous_active"])
                result = select(query)
                self.assertEqual(result["status"], "OK")
                rows = {row["security_id"]: row for row in result["coverage"]}
                actual = [rows[code] for code in ("KEEP.00", "NEW.1", "EXIT.0", "OLD.0")]
                self.assertEqual([row["group"] for row in actual], ["KEEP", "NEW", "EXIT", "OLD"])
                self.assertEqual(tuple(map(flags, actual)), expected)
                self.assertTrue(all(row["first"] == int(date == "2019-02-01") for row in actual))
                self.assertEqual([row["security_id"] for row in result["coverage"]], sorted(rows))

    def test_empty_start_and_no_holdings_before_first_close(self):
        source = load_year(ROOT, "2021")
        frames = list(queries(source))[:3]
        mark, first, later = [select(frame)["coverage"] for frame in frames]
        self.assertEqual({row["group"] for row in mark}, {"NEW"})
        self.assertEqual({flags(row) for row in mark}, {(0, 1, 1, 1)})
        self.assertEqual({flags(row) for row in first}, {(0, 1, 1, 0)})
        self.assertEqual({flags(row) for row in later}, {(1, 0, 1, 0)})

    def test_unknown_price_row_retains_reason_and_structural_class(self):
        query = sample("close", "2019-02-01")
        for row in query["rows"]:
            if row["security_id"] == "NEW.1":
                row.update(rows="0", status="UNKNOWN", reason="ABSENT", cents="")
            if row["security_id"] == "OLD.0":
                row.update(status="STOP", reason="BASIS", cents="")
        result = select(query)
        rows = {row["security_id"]: row for row in result["coverage"]}
        for code, possible, reason, status in (("NEW.1", 1, "ABSENT", "UNKNOWN"), ("OLD.0", 0, "BASIS", "STOP")):
            row = rows[code]
            self.assertEqual((row["missing"], row["price_possible"], row["reason"], row["source_status"]), (1, possible, reason, status))
            self.assertNotIn(code, result["cents"])

    def test_omissions_substitution_and_permutation(self):
        query = sample("close", "2019-02-01")
        baseline = select(query)
        self.assertEqual(select(query | {"rows": list(reversed(query["rows"]))}), baseline)
        modified = deepcopy(query)
        modified["active"][0], modified["active"][1] = modified["active"][1], modified["active"][0]
        self.assertEqual(select(modified)["issues"][0]["reason"], "ORDINAL_MISMATCH")
        modified = query | {"rows": [row for row in query["rows"] if row["security_id"] != "OLD.0"]}
        self.assertEqual(select(modified), {"status": "STOP", "issues": [{"key": "OLD.0", "reason": "MISSING_CUMULATIVE_KEY"}]})
        modified = deepcopy(query)
        modified["rows"][0]["date"] = "2019-02-04"
        self.assertEqual(select(modified)["issues"][0]["reason"], "ROW_KEY_MISMATCH")
        new_row = query["rows"][-1] | {"security_id": "UNEXPECTED.0", "ordinal": ""}
        self.assertEqual(select(query | {"rows": query["rows"] + [new_row]})["issues"][0]["reason"], "EXTRA_CUMULATIVE_KEY")

    def test_exit_limit_exactly_on_then_one_tick_below(self):
        match = exit_limit(1001, 951)
        miss = exit_limit(1001, 950)
        self.assertEqual((match["price_test"], match["limit_cents"], match["gap_bp"], match["first_adverse_cents"]), ("INSIDE", 951, "0", 1))
        self.assertEqual((match["first_refused_price_cents"], match["one_cent_bp"], match["first_refusal_bp"]), (950, "10000/951", "10000/951"))
        self.assertEqual((miss["price_test"], miss["gap_bp"], miss["first_adverse_cents"]), ("OUTSIDE", "-200/19", 0))
        at_root = exit_limit(21471, 20902)
        self.assertEqual(at_root["first_refusal_bp"], "2525000/10451")

    def test_exit_limit_preserves_unknown_and_positive_price_domain(self):
        missing_mark, missing_close = exit_limit(None, 1000), exit_limit(1000, None)
        self.assertEqual((missing_mark["price_test"], missing_mark["limit_cents"], missing_mark["one_cent_bp"]), (UNKNOWN, UNKNOWN, "10"))
        self.assertEqual((missing_close["price_test"], missing_close["limit_cents"], missing_close["gap_bp"]), (UNKNOWN, 950, UNKNOWN))
        one = exit_limit(1, 1)
        self.assertEqual((one["price_test"], one["first_refusal_bp"], one["refusal_step_status"]),
                         ("INSIDE", UNKNOWN, "NO_POSITIVE_PRICE_BELOW_LIMIT"))
        for bad in (0, True, 2.5):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exit_limit(1000, bad)

    def test_price_and_history_cut_before_august_mark(self):
        source = load_year(ROOT, "2021")
        full = apply(queries(source))
        with tempfile.TemporaryDirectory() as work:
            cut = cut_inputs(source, SWITCH_DATE, Path(work), mark_on_cutoff=False)
            self.assertTrue(all(row["signal"] < SWITCH_DATE for row in cut.marks))
            self.assertTrue(all(row["date"] <= SWITCH_DATE for row in cut.closes))
            short = apply(queries(cut, SWITCH_DATE, mark_on_cutoff=False))
        key = "CUSIP.760759100"
        seam = [row for row in full.coverage if row["date"] == SWITCH_DATE and row["security_id"] == key]
        old_side = [row for row in short.coverage if row["date"] == SWITCH_DATE and row["security_id"] == key]
        self.assertEqual(old_side, [seam[0]])
        self.assertEqual([(row["phase"], row["signal"], row["group"], row["incoming_possible"]) for row in seam],
                         [("CLOSE", "2021-07-30", "EXIT", 1), ("MARK", "2021-08-31", "NEW", 0)])


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.work.cleanup)
        cls.out = Path(cls.work.name) / "out"
        run(ROOT, cls.out)
        cls.summary = json.loads((cls.out / "summary.json").read_bytes())

    def test_all_424_gaps_and_phase_date_denominators(self):
        report = self.summary
        self.assertEqual((report["coverage_rows"], report["gap_rows"], report["physical_cuts"], report["structural_stop_probes"]),
                         (18941, 424, 51, 4))
        gaps = read_csv(self.out / "gaps.csv")
        self.assertEqual(sum(row["price_possible"] == "0" for row in gaps), 404)
        self.assertEqual(sum(row["mandatory_active_mark"] == "1" for row in gaps), 0)
        for year, keys, possible_dates, raw_pairs in (("2019", 5317, 10, 79), ("2021", 5665, 9, 333)):
            data = report["starts"][year]["sets"]
            self.assertEqual((data["upper"]["keys"], data["upper"]["gap_keys"], data["upper"]["dates_with_gap"]), (keys, 10, possible_dates))
            self.assertEqual(data["cumulative"]["gap_date_security_pairs"], raw_pairs)
        coverage = read_csv(self.out / "coverage.csv")
        order = [(row["year"], row["date"], row["phase"], row["security_id"]) for row in coverage]
        self.assertEqual(order, sorted(set(order)))

    def test_inside_exit_limits_never_remove_followup_dependencies(self):
        report = self.summary
        self.assertEqual((report["exit_pairs"], report["followup_rows"]), (115, 2304))
        for year, expected in (("2019", 50), ("2021", 65)):
            self.assertEqual(report["starts"][year]["exit_price_tests"], {"INSIDE": expected, "OUTSIDE": 0, "UNKNOWN": 0})
        exits = read_csv(self.out / "exits.csv")
        self.assertTrue(all(row["actual_exit"] == UNKNOWN for row in exits))
        followups = read_csv(self.out / "exit_followups.csv")
        self.assertTrue(all(row["exit_test_date"] < row["date"] <= row["window_end"] for row in followups))
        self.assertEqual([(row["date"], row["security_id"], row["first_close_price_test"]) for row in followups if row["missing"] == "1"],
                         [("2019-02-27", "CUSIP.65339F101", "INSIDE"), ("2019-08-28", "CUSIP.65339F101", "INSIDE"),
                          ("2021-06-30", "CUSIP.756109104", "INSIDE")])


if __name__ == "__main__":
    unittest.main()
