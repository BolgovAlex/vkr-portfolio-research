"""Авторские проверки покрытия, кассы, причинности и ограничений R82."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from adapter import START_NAV, Blocked, process
from run import run
from static import EVENTS, Tape, analyze, load, physical_prefix
from synthetic import Fixture, analyze as samples, initial, signal_payment, walk


class Prepared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {}
        cls.inputs, cls.fixtures = load(REPO, cls.hashes)
        cls.cover, cls.tables = analyze(cls.inputs)
        cls.synth, cls.days, cls.snapshots = samples(cls.fixtures, cls.inputs.calendars)
        cls.fixture = Fixture(cls.fixtures["2019"], cls.inputs.calendars["2019"])
        cls.book, cls.trace, cls.requests = walk(cls.fixture, "H")

    def test_exact_grid_and_old_window_on_next_signal(self):
        rows = self.tables["sessions.csv"]
        self.assertEqual(len(rows), 504)
        self.assertEqual(len(self.tables["windows.csv"]), 24)
        self.assertTrue(all(row["active"] == 16 for row in rows))
        year = [row for row in rows if row["year"] == "2019"]
        boundary = next(row for row in year if row["date"] == "2019-01-31")
        self.assertEqual((boundary["signal"], boundary["next_signal"]), ("2018-12-31", "2019-01-31"))
        self.assertEqual(year[-1]["next_signal"], "NO_DECISION")
        self.assertEqual(year[-1]["date"], "2019-12-31")

    def test_static_scope_distinct_keys_and_reason_intersections(self):
        active, all_ = (self.cover["both"][key] for key in ("active", "all"))
        self.assertEqual((active["keys"], all_["keys"]), (8064, 18085))
        self.assertEqual((active["incomplete_sessions"], all_["incomplete_sessions"]), (16, 184))
        self.assertEqual((active["price_only"], active["event_only"], active["both"]), (0, 0, 16))
        self.assertEqual((all_["price_only"], all_["event_only"], all_["both"]), (150, 0, 34))
        self.assertEqual((all_["missing_price_keys"], all_["unsupported_event_keys"], all_["same_key_both"]),
                         (408, 40, 40))
        self.assertEqual(self.cover["2019"]["active"]["first_gap"], "2019-02-13")
        self.assertEqual(self.cover["2021"]["active"]["first_gap"], "2021-03-12")

    def test_physical_cut_keeps_same_current_slice(self):
        trimmed, removed = physical_prefix(self.inputs, "2021", "2021-08-31")
        expected = Tape(self.inputs).daily_slice("2021", "2021-07-30", "2021-08-31")
        self.assertEqual(Tape(trimmed).daily_slice("2021", "2021-07-30", "2021-08-31"), expected)
        self.assertGreater(removed["future_market_rows_removed_in_start"], 0)
        self.assertGreater(removed["future_events_rows_removed_in_start"], 0)
        self.assertEqual(len(self.tables["static_prefix_checks.csv"]), 4)

    def test_stale_and_foreign_static_keys_refused(self):
        tape = Tape(self.inputs)
        for key in (("2019", "2019-01-31", "2019-01-31"), ("2021", "2021-11-30", "2022-01-03")):
            with self.assertRaises(Blocked) as error:
                tape.daily_slice(*key)
            self.assertEqual(error.exception.status, "STOP")

    def test_six_independent_paths_and_contract_totals(self):
        books = self.synth["books"]
        self.assertEqual(len(books), 6)
        self.assertEqual(sum(row["sessions"] for row in books), 1512)
        for book in books:
            self.assertEqual(book["nav_micro"], 100_047_911_000)
            self.assertEqual(book["rights_micro"], 4_000_000)
            self.assertEqual((book["bought"], book["sold"], book["fees_micro"]), (312, 176, 1_464_000))
            self.assertEqual(book["earned_micro"], 49_375_000)
            self.assertEqual(book["zero_grants"], 11)
        for year in ("2019", "2021"):
            transitions = self.days[f"synthetic_days_{year}.csv"]
            for model in ("H", "B", "M"):
                path = [day for day in transitions if day["model"] == model]
                self.assertEqual(path[0]["previous_nav_micro"], START_NAV)
                self.assertEqual(path[-1]["date"], f"{year}-12-31")

    def test_two_nav_formulas_and_open_cash_reconcile_each_day(self):
        for year in ("2019", "2021"):
            rows = self.days[f"synthetic_days_{year}.csv"]
            last_cash = {}
            for row in rows:
                self.assertEqual(
                    row["nav_micro"],
                    row["previous_nav_micro"] + row["price_move_micro"] + row["earned_micro"] - row["fees_micro"],
                )
                self.assertEqual(row["nav_micro"], row["cash_micro"] + row["pending_micro"]
                                 + row["outstanding_rights_micro"] + row["stock_micro"])
                prev = last_cash.get(row["model"], START_NAV)
                self.assertEqual(row["open_cash_micro"], prev + row["released_sale_micro"])
                self.assertEqual(row["cash_micro"], row["open_cash_micro"] - row["buy_with_fee_micro"] + row["paid_micro"])
                last_cash[row["model"]] = row["cash_micro"]

    def test_purchase_day_zero_opening_position_never_creates_right(self):
        for year in ("2019", "2021"):
            start = next(row for row in self.days[f"synthetic_days_{year}.csv"] if row["model"] == "H")
            self.assertEqual(start["ignored_without_position"], "CUSIP.ZZ0000002")
            self.assertEqual(start["earned_micro"], 0)
            self.assertEqual(start["zero_grants"], 0)
        first_req, first_out = self.requests["2019-01-02"]
        self.assertEqual(first_req["actions"]["earned"], [])
        self.assertEqual(first_out["account"]["rights"], [])

    def test_sell_preserves_old_and_new_right_until_their_real_payment(self):
        day, closed = self.requests["2019-02-01"]
        security = "CUSIP.ZZ0000001"
        self.assertNotIn(security, closed["account"]["stock"])
        own = next(record for record in day["actions"]["earned"] if record["security_id"] == security)
        self.assertIn(own, closed["account"]["rights"])
        receivable = next(record for record in closed["account"]["unsettled"] if record["security_id"] == security)
        self.assertEqual(receivable["release"], "2019-02-06")
        release = self.requests["2019-02-06"][1]
        self.assertGreaterEqual(release["released_micro"], receivable["amount_micro"])
        self.assertEqual(self.requests["2019-02-05"][1]["released_micro"], 0)

    def test_sunday_payment_is_excluded_from_monday_signal(self):
        info = signal_payment(self.fixture, self.requests)
        self.assertEqual((info["planned"], info["payment_close"], info["availability_open"]),
                         ("2019-09-29", "2019-09-30", "2019-10-01"))
        self.assertEqual(info["cash_at_close_micro"] - info["cash_at_decision_micro"], info["paid_micro"])
        self.assertEqual(info["released_dividends_at_open_micro"], info["paid_micro"])
        self.assertEqual(info["reserved_with_same_day_payment_test"], "STOP")

    def test_outside_remains_unpaid_and_next_year_does_not_inherit_it(self):
        result = self.requests["2019-12-31"][1]["account"]
        self.assertEqual(result["rights"][0]["planned"], "OUTSIDE")
        self.assertEqual(result["rights"][0]["amount_micro"], 4_000_000)
        different = Fixture(self.fixtures["2021"], self.inputs.calendars["2021"])
        req, _ = different.request(initial("H", different.trading[0]), different.trading[1])
        req["account"] = result
        self.assertNotEqual(process(req)["status"], "OK")

    def test_all_isolated_faults_save_the_last_confirmed_state(self):
        self.assertEqual(self.synth["probes"], 12)
        indexed = {(row["year"], row["case"]): row for row in self.days["synthetic_probes.csv"]}
        for branch in self.snapshots:
            key = branch["year"], branch["case"]
            probe = indexed[key]
            self.assertEqual(probe["last_verified"], branch["last_confirmed_account"]["date"])
            if probe["status"] in ("UNKNOWN", "STOP"):
                self.assertEqual(branch["account_before"], branch["last_confirmed_account"])
                self.assertEqual(set(branch["outcome"]), {"status", "issues"})
        for year in ("2019", "2021"):
            adverse = indexed[year, "mandatory_sale_below_limit"]
            self.assertEqual((adverse["status"], adverse["next_decision"]), ("OK", "STOP"))
            self.assertEqual(indexed[year, "omit_held_mark_without_order"]["status"], "UNKNOWN")
            self.assertEqual(indexed[year, "omit_executable_fill_and_commission"]["status"], "STOP")

    def test_synthetic_guard_on_empty_and_unmarked_code(self):
        req = deepcopy(self.requests["2019-01-02"][0])
        req["synthetic"] = False
        self.assertEqual((process(req)["status"], process(req)["issues"][0]["key"]), ("STOP", "synthetic"))
        req["synthetic"] = True
        req["orders"][0]["security_id"] = "UNMARKED.CASE"
        response = process(req)
        self.assertEqual(response["status"], "STOP")
        self.assertIn("вымышленных", response["issues"][0]["reason"])

    def test_import_of_portable_day_and_no_request_mutation(self):
        spec = importlib.util.spec_from_file_location("r82_portable_day", ROLE / "adapter.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        request, expected = self.requests["2019-02-01"]
        before = json.dumps(request)
        self.assertEqual(module.process(request, work=Path("/not-used")), expected)
        self.assertEqual(before, json.dumps(request))

    def test_repeat_and_provenance_failure_have_no_mixed_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            self.assertEqual(len(self.hashes), 9)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            self.assertEqual(run(path, first), "OK")
            self.assertEqual(run(path, second), "OK")
            a = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(a, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = a["section.md"].decode()
            self.assertIn(r"\sum_j", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            (path / EVENTS).write_bytes(b"corrupted")
            stopped = path / "stopped"
            self.assertEqual(run(path, stopped), "STOP")
            issue = json.loads((stopped / "summary.json").read_bytes())["issue"]
            self.assertEqual(issue["key"], EVENTS)
            self.assertFalse((stopped / "synthetic_days_2019.csv").exists())


if __name__ == "__main__":
    unittest.main()
