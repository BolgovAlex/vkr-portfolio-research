from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import COVERAGE_FIELDS, classify, process
from run import dated_requests, load_years, phase_counts, phase_summary, premature_roster, verify_inputs


ROOT = Path(__file__).resolve().parents[5]


class AvailableSlices(dict):
    def __init__(self, rows, phase, limit, accesses):
        super().__init__(rows)
        self.phase = phase
        self.limit = limit
        self.accesses = accesses

    def get(self, when, default=None):
        key = (when, self.phase)
        if key > self.limit:
            raise AssertionError(f"Доступ к будущей фазе {key}")
        self.accesses.append(key)
        return super().get(when, default)


class CoverageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.inputs = {year: (plan, marks, closes) for year, plan, marks, closes in load_years(ROOT)}
        cls.requests = {
            (year, request["date"], request["phase"]): request
            for year, inputs in cls.inputs.items()
            for request in dated_requests(*inputs)
        }
        cls.phases = {}
        for key, request in cls.requests.items():
            reply = process(request)
            if reply["status"] != "OK":
                raise AssertionError(reply)
            cls.phases[key] = reply["coverage"]

    def test_structural_flags_by_phase_and_group(self):
        active, previous = {"KEEP", "NEW"}, {"KEEP", "EXIT"}
        expected = {
            ("MARK", False): {"KEEP": (1, 1, 1), "NEW": (0, 1, 1), "EXIT": (1, 1, 1), "OLD": (0, 0, 0)},
            ("CLOSE", True): {"KEEP": (1, 1, 1), "NEW": (0, 1, 1), "EXIT": (1, 1, 1), "OLD": (0, 0, 0)},
            ("CLOSE", False): {"KEEP": (1, 0, 1), "NEW": (1, 0, 1), "EXIT": (1, 0, 1), "OLD": (0, 0, 0)},
        }
        for (phase, first), groups in expected.items():
            for code, flags in groups.items():
                with self.subTest(phase=phase, first=first, code=code):
                    row = classify(phase, first, active, previous, code)
                    self.assertEqual(row["group"], code)
                    self.assertEqual(row["first"], int(first))
                    self.assertEqual(tuple(row[name] for name in
                                           ("incoming_possible", "order_possible", "price_possible")), flags)

    def test_empty_start_and_year_isolation(self):
        for year, (plan, _, _) in self.inputs.items():
            window, days = plan[0]
            for label, when in (("MARK", window["signal"]), ("CLOSE", days[0])):
                with self.subTest(year=year, phase=label):
                    key = (year, when, label)
                    self.assertIsNone(self.requests[key]["previous"])
                    self.assertEqual(self.requests[key]["seen_before"], [])
                    rows = self.phases[key]
                    self.assertEqual(len(rows), 16)
                    self.assertTrue(all(row["group"] == "NEW" and row["incoming_possible"] == 0
                                        and row["order_possible"] == row["price_possible"] == 1 for row in rows))
            next_close = self.phases[year, days[1], "CLOSE"]
            self.assertTrue(all(row["incoming_possible"] == 1 and row["order_possible"] == 0
                                for row in next_close))

    def test_complete_denominators_and_groups(self):
        expected = {
            ("2019", "MARK"): (405, 66, 126, 50, 163, 242),
            ("2019", "CLOSE"): (8536, 1379, 2653, 1043, 3461, 5075),
            ("2021", "MARK"): (451, 81, 111, 65, 194, 257),
            ("2021", "CLOSE"): (9549, 1680, 2352, 1376, 4141, 5408),
        }
        self.assertEqual(list(self.phases), sorted(self.phases))
        for (year, phase), value in expected.items():
            with self.subTest(year=year, phase=phase):
                blocks = [rows for (yyyy, _, key), rows in self.phases.items() if (yyyy, key) == (year, phase)]
                self.assertEqual(len(blocks), 12 if phase == "MARK" else 252)
                for rows in blocks:
                    self.assertEqual(list(rows[0]), list(COVERAGE_FIELDS))
                    keys = [row["security_id"] for row in rows]
                    self.assertEqual(keys, sorted(set(keys)))
                stats = phase_summary([phase_counts(rows) for rows in blocks])
                self.assertEqual(tuple(stats[key] for key in ("cumulative", "new", "keep", "exit", "old",
                                                              "price_possible")), value)
                self.assertEqual(stats["price_possible"], stats["cumulative"] - stats["old"])
                self.assertEqual(stats["new"] + stats["keep"], 16 * len(blocks))

    def test_old_close_then_new_mark_and_reentry(self):
        old = {row["security_id"]: row for row in self.phases["2021", "2021-08-31", "CLOSE"]}
        mark = {row["security_id"]: row for row in self.phases["2021", "2021-08-31", "MARK"]}
        first = {row["security_id"]: row for row in self.phases["2021", "2021-09-01", "CLOSE"]}
        later = {row["security_id"]: row for row in self.phases["2021", "2021-09-02", "CLOSE"]}
        held_after_failure = "CUSIP.071813109"
        returning = "CUSIP.760759100"
        new = "CUSIP.00206R102"
        self.assertEqual((old[held_after_failure]["group"], old[held_after_failure]["incoming_possible"]),
                         ("EXIT", 1))
        self.assertEqual((mark[held_after_failure]["group"], mark[held_after_failure]["price_possible"]),
                         ("OLD", 0))
        self.assertEqual(old[returning]["group"], "EXIT")
        self.assertEqual((mark[returning]["group"], mark[returning]["incoming_possible"]), ("NEW", 0))
        self.assertEqual((first[returning]["incoming_possible"], first[returning]["order_possible"]), (0, 1))
        self.assertEqual((later[returning]["incoming_possible"], later[returning]["order_possible"]), (1, 0))
        self.assertEqual((old[new]["group"], old[new]["price_possible"]), ("OLD", 0))
        self.assertEqual((mark[new]["group"], mark[new]["order_possible"]), ("NEW", 1))

    def test_roster_cannot_move_ahead_of_its_signal(self):
        request = self.requests["2021", "2021-09-01", "CLOSE"]
        reply = process(dict(request, date="2021-08-31"))
        self.assertEqual(reply["status"], "STOP")
        self.assertEqual(reply["issues"][0]["key"], "date")

    def test_closing_envelope_keeps_possible_failed_exit(self):
        for year, (plan, _, _) in self.inputs.items():
            window, days = plan[1]
            close = self.requests[year, days[0], "CLOSE"]
            upper = set(close["active"]) | set(close["previous"]["active"])
            reply = process(close)
            self.assertEqual(reply["closing_possible"], sorted(upper))
            self.assertEqual(upper, {row["security_id"] for row in reply["coverage"] if row["price_possible"]})
            mark = self.requests[year, window["signal"], "MARK"]
            self.assertIsNone(process(mark)["closing_possible"])

    def test_permutation_and_duplicate_stop_before_coverage(self):
        for year, (plan, _, _) in self.inputs.items():
            day = plan[0][1][0]
            request = self.requests[year, day, "CLOSE"]
            left, right, *rest = request["rows"]
            altered = [dict(left, ordinal=right["ordinal"]), dict(right, ordinal=left["ordinal"]), *rest]
            for rows in ([left, *request["rows"]], altered):
                with self.subTest(year=year, rows=len(rows)):
                    reply = process(dict(request, rows=rows))
                    self.assertEqual(reply["status"], "STOP")
                    self.assertEqual(reply["coverage"], [])
                    self.assertTrue(reply["issues"][0]["key"].startswith(f"{year}/{day}/CLOSE/"))

    def test_missing_cumulative_key_stays_unknown(self):
        for year, (plan, _, _) in self.inputs.items():
            day = plan[-1][1][-1]
            scope = (year, day, "CLOSE")
            request = self.requests[scope]
            observed = {row["group"]: row["security_id"] for row in self.phases[scope]}
            for group in ("OLD", "EXIT", "NEW"):
                with self.subTest(year=year, group=group):
                    code = observed[group]
                    rows = [row for row in request["rows"] if row["security_id"] != code]
                    reply = process(dict(request, rows=rows))
                    self.assertEqual(reply["status"], "UNKNOWN")
                    self.assertEqual(reply["coverage"], [])
                    self.assertEqual(reply["issues"][0]["key"], f"{year}/{day}/CLOSE/{code}")

    def test_previous_windows_cannot_be_mixed(self):
        current = self.requests["2021", "2021-09-01", "CLOSE"]
        future = self.requests["2021", "2021-10-01", "CLOSE"]
        other_year = self.requests["2019", "2019-10-01", "CLOSE"]
        for previous in (future["previous"], other_year["previous"]):
            self.assertEqual(process(dict(current, previous=previous))["status"], "STOP")
        self.assertEqual(process(dict(current, previous=None))["status"], "UNKNOWN")

    def test_physical_prefix_preserves_known_dates_and_no_future_reads(self):
        for year, (plan, marks, closes) in self.inputs.items():
            junction = plan[8][0]["signal"]
            for phase in ("CLOSE", "MARK"):
                with self.subTest(year=year, through=(junction, phase)):
                    limit = (junction, phase)
                    expected = [request for (yyyy, day, label), request in self.requests.items()
                                if yyyy == year and (day, label) <= limit]
                    accesses = []
                    full = list(dated_requests(plan, AvailableSlices(marks, "MARK", limit, accesses),
                                               AvailableSlices(closes, "CLOSE", limit, accesses), limit))
                    physical_marks = {when: rows for when, rows in marks.items() if (when, "MARK") <= limit}
                    physical_closes = {when: rows for when, rows in closes.items() if (when, "CLOSE") <= limit}
                    physical = list(dated_requests(plan, physical_marks, physical_closes, limit))
                    self.assertEqual(full, expected)
                    self.assertEqual(physical, expected)
                    self.assertEqual(accesses, [(r["date"], r["phase"]) for r in expected])
                    self.assertEqual(accesses[-1], limit)

    def test_premature_roster_counts_both_directions(self):
        changes, summary = premature_roster(self.phases)
        expected = {"2019": (38, 44, 88), "2021": (50, 53, 115)}
        for year, (omitted, extra, active_only) in expected.items():
            stats = summary[year]["EARLY_WINDOW"]
            self.assertEqual((stats["junction_dates"], stats["false_exclusions"], stats["extra_requests"]),
                             (11, omitted, extra))
            self.assertEqual(summary[year]["EARLY_ACTIVE_ONLY"]["false_exclusions"], active_only)
        focus = [row for row in changes if row["date"] == "2021-08-31" and row["rule"] == "EARLY_WINDOW"]
        self.assertEqual(sum(row["error"] == "FALSE_EXCLUSION" for row in focus), 6)
        self.assertEqual(sum(row["error"] == "EXTRA_REQUEST" for row in focus), 6)


if __name__ == "__main__":
    unittest.main()
