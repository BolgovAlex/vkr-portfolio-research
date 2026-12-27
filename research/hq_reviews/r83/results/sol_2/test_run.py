"""Авторские проверки однодневной выдачи и непрерывности книг."""

from copy import deepcopy
import csv
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from adapter import process
from experiment import SEC, analyze as samples, compare, empty_account, request as day_request
from feed import select
from prefix import CALENDARS, MODELS, common_prefix
from run import run
from static import SCHEDULE, analyze, digest, index_rows, load, physical_prefix, request


class Prepared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {}
        cls.calendars, cls.schedule, cls.keys = load(REPO, cls.hashes)
        cls.cover, cls.tables = analyze(cls.calendars, cls.schedule, cls.keys)
        cls.synth, cls.synth_tables, cls.histories = samples(cls.calendars)
        cls.window = next(row for row in cls.schedule if row["year"] == "2021" and row["end"] == "2021-08-31")
        cls.index = index_rows(cls.keys["2021"])
        cls.query = request(cls.window, "2021-08-31", cls.index)

    def test_slices_counts_and_canonical_digest(self):
        rows = self.tables["slices.csv"]
        self.assertEqual(len(rows), 504)
        self.assertEqual(len({(r["year"], r["signal"], r["date"]) for r in rows}), 504)
        self.assertEqual({r["stream"] for r in rows}, {"keys"})
        response = select(self.query)
        self.assertEqual(set(response), {"status", "year", "signal", "date", "active", "payload"})
        self.assertEqual(set(response["payload"]), {"ids", "coverage"})
        self.assertEqual(response["payload"]["ids"], sorted(response["payload"]["coverage"]))
        self.assertTrue(all(type(value) is int for value in response["payload"]["coverage"].values()))
        saved = next(r for r in rows if (r["year"], r["date"]) == ("2021", "2021-08-31"))
        self.assertEqual(saved["active_sha256"], digest(response["active"]))
        self.assertEqual(saved["payload_sha256"], digest(response["payload"]))

    def test_old_close_rejects_corrected_august_roster(self):
        later = next(row for row in self.schedule if row["year"] == "2021" and row["signal"] == "2021-08-31")
        other = request(later, "2021-09-01", self.index)
        check = select(self.query | {"active": other["active"]})
        self.assertEqual(check["status"], "STOP")
        self.assertEqual(check["issues"][0]["key"], "active")
        self.assertEqual(len(set(other["active"]) - set(self.query["active"])), 7)
        self.assertEqual(select(self.query)["signal"], "2021-07-30")
        self.assertEqual(select(other)["signal"], "2021-08-31")

    def test_future_foreign_row_stale_date_and_duplicate_reject_atomically(self):
        future = next(row for row in self.keys["2021"] if row["date"] == "2021-09-01")
        base = self.query
        for query in (
            base | {"rows": [*base["rows"], future]},
            base | {"date": "2021-09-01"},
            base | {"year": "2019"},
            base | {"rows": [*base["rows"], base["rows"][0]]},
        ):
            response = select(query)
            self.assertEqual(set(response), {"status", "issues"})
            self.assertEqual(response["status"], "STOP")

    def test_explicit_zero_event_count_and_no_extra_field(self):
        answer = select(self.query)
        self.assertIn(0, answer["payload"]["coverage"].values())
        for fields in ({"event_rows": ""}, {"event_rows": True}, {"extra_field": "invalid"}):
            first, *rest = self.query["rows"]
            query = self.query | {"rows": [first | fields, *rest]}
            self.assertEqual(select(query)["status"], "STOP")

    def test_feed_select_is_io_free_and_matches_physical_prefix(self):
        prefix = physical_prefix(self.keys["2021"], "2021-08-31")
        self.assertLess(len(prefix), len(self.keys["2021"]))
        filtered = request(self.window, "2021-08-31", index_rows(prefix))
        with patch("builtins.open", side_effect=AssertionError("feed cannot read files")):
            self.assertEqual(select(filtered), select(self.query))
        self.assertEqual(self.cover["reordered_matches"], 504)
        self.assertEqual(self.cover["physical_prefix_matches"], 48)
        self.assertEqual(self.cover["changed_membership"], 22)
        self.assertEqual(self.cover["changed_cumulative_ids"], 22)
        self.assertEqual(self.cover["august_2021_boundary"]["premature_cumulative_additions"], 4)

    def test_same_missing_quote_stops_only_dependent_history(self):
        for year, blocked, failed_date in (
            ("2019", "H", "2019-01-04"), ("2021", "B", "2021-01-06"),
        ):
            paths = self.histories[year]["paths"]
            self.assertEqual(paths[blocked][-1], {"date": failed_date, "status": "UNKNOWN", "nav_micro": None})
            other = ["H", "B", "M"]
            other.remove(blocked)
            for model in other:
                row = next(r for r in paths[model] if r["date"] == failed_date)
                self.assertEqual(row["status"], "OK")
                self.assertGreater(paths[model][-1]["date"], failed_date)
            self.assertEqual(self.histories[year]["last_confirmed_accounts"][blocked]["date"], paths[blocked][-2]["date"])

    def test_common_prefix_pair_diagnostics_and_real_number_reversal(self):
        for year, cutoff, longer in (("2019", "2019-01-03", "B-M"), ("2021", "2021-01-05", "H-M")):
            paths = self.histories[year]["paths"]
            boundaries = common_prefix(paths)
            self.assertEqual(boundaries["H-B-M"], {"last_date": cutoff, "transitions": 2})
            self.assertEqual(boundaries[longer], {"last_date": f"{year}-01-08", "transitions": 5})
            records = [row for row in self.synth_tables["comparison.csv"] if row["year"] == year]
            self.assertEqual(len(records), 3)
            self.assertTrue(all(row["last_date"] == cutoff and row["transitions"] == 2 for row in records))
        rank = self.synth["years"]["2019"]
        self.assertEqual(rank["common_order"], ["H", "B", "M"])
        self.assertEqual(rank["naive_incomparable_order"], ["B", "M", "H"])
        self.assertLess(Decimal(rank["naive_mismatched_H_B_bp"]), 0)

    def test_known_refusal_preserves_closes_but_blocks_next_decision(self):
        result = self.synth["mandatory_exit_gate_example"]
        self.assertEqual(result["next_decision"], "STOP")
        self.assertEqual(result["confirmed_close"], "2019-02-28")
        self.assertGreater(result["additional_confirmed_sessions"], 1)
        self.assertEqual(result["unresolved"], [SEC["H"]])
        rows = [r for r in self.synth_tables["boundaries.csv"] if r["case"] == "mandatory_exit"]
        self.assertEqual([r["status"] for r in rows], ["OK", "UNKNOWN", "OK"])

    def test_close_payment_does_not_increase_signal_cash(self):
        result = self.synth["dividend_access_example"]
        self.assertEqual(result["payment_date"], "2019-09-30")
        self.assertEqual(result["available_open"], "2019-10-01")
        self.assertEqual(result["cash_at_close_micro"] - result["cash_for_decision_micro"], result["paid_micro"])

    def test_operation_rejects_nonsynthetic_and_outside_fixture_code(self):
        one = day_request("2019", self.calendars["2019"], empty_account("2019", "H"),
                          "2018-12-31", "2019-01-02", {})
        self.assertEqual(process(one)["status"], "OK")
        detected = process(one | {"synthetic": False})
        self.assertEqual(detected["issues"][0]["key"], "synthetic")
        bogus = deepcopy(one)
        bogus["close"]["prices_cents"]["CUSIP.ZZ0000018"] = 1000
        self.assertEqual(process(bogus)["issues"][0]["key"], "close/prices_cents/security_id")

    def test_pinned_input_byte_repeat_and_stop_on_modified_schedule(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            self.assertEqual(run(path, first), "OK")
            self.assertEqual(run(path, second), "OK")
            data = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(data, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = data["section.md"].decode()
            self.assertIn(r"\ln\left", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            self.assertEqual(len(list(csv.DictReader(data["comparison.csv"].decode().splitlines()))), 6)
            self.assertEqual(len(list(csv.DictReader(data["slices.csv"].decode().splitlines()))), 504)
            (path / SCHEDULE).write_bytes(b"corrupted")
            stopped = path / "stopped"
            self.assertEqual(run(path, stopped), "STOP")
            issue = json.loads((stopped / "summary.json").read_bytes())["issue"]
            self.assertEqual(issue["key"], SCHEDULE)


class PrefixTests(unittest.TestCase):
    def histories(self):
        dates = CALENDARS["2019"][:4]
        return {model: [{"date": date, "status": "OK", "nav_micro": 100 + i}
                        for i, date in enumerate(dates)] for model in MODELS}

    def test_failure_after_start_and_zero_transitions_are_unknown_for_money(self):
        paths = self.histories()
        paths["H"] = paths["H"][:2]
        paths["H"][1].update(status="STOP", nav_micro=None)
        result = common_prefix(paths)
        self.assertEqual(result["H-B-M"], {"last_date": "2018-12-31", "transitions": 0})
        self.assertEqual(result["B-M"]["transitions"], 3)
        main, _, _ = compare("2019", paths, {"H": ("2019-01-02", "STOP", "close")})
        self.assertTrue(all(row["status"] == "UNKNOWN" and row["log_diff_bp"] is None for row in main))

    def test_own_initial_nav_denominator_even_when_nominal_values_differ(self):
        paths = {model: [
            {"date": "2018-12-31", "status": "OK", "nav_micro": start},
            {"date": "2019-01-02", "status": "OK", "nav_micro": end},
        ] for model, (start, end) in zip(MODELS, ((200, 220), (100, 110), (100, 100)), strict=True)}
        rows, _, _ = compare("2019", paths, {})
        pair = next(row for row in rows if row["pair"] == "H-B")
        self.assertEqual(pair["log_diff_bp"], "0.000000000000")

    def test_duplicate_shared_skip_mismatch_and_resume_all_fail(self):
        for case in ("duplicate", "shared_skip", "wrong_calendar", "resume", "zero", "boolean", "closed_failure"):
            with self.subTest(case=case):
                paths = self.histories()
                if case == "duplicate":
                    paths["B"][2]["date"] = paths["B"][1]["date"]
                elif case == "shared_skip":
                    for model in MODELS:
                        del paths[model][1]
                elif case == "wrong_calendar":
                    paths["M"][0]["date"] = "2020-12-31"
                elif case == "resume":
                    paths["M"][1].update(status="UNKNOWN", nav_micro=None)
                elif case == "zero":
                    paths["H"][3]["nav_micro"] = 0
                elif case == "boolean":
                    paths["H"][3]["nav_micro"] = True
                else:
                    paths["H"][3].update(status="STOP", nav_micro=1)
                with self.assertRaises(ValueError):
                    common_prefix(paths)

    def test_unequal_truncated_successful_paths_are_valid(self):
        paths = self.histories()
        paths["M"] = paths["M"][:2]
        self.assertEqual(common_prefix(paths)["H-B-M"]["transitions"], 1)
        self.assertEqual(common_prefix(paths)["H-B"]["transitions"], 3)


if __name__ == "__main__":
    unittest.main()
