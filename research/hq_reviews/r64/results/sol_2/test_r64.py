import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment
import report
import run


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controls = {}
        cls.rows = []
        for profile in experiment.PROFILES:
            for model in adapter.BOOKS:
                result, fixture = experiment.execute(model, profile)
                cls.controls[model, profile] = (result, fixture)
                cls.rows.extend(report.window_report(fixture))
        cls.e, cls.standard = cls.controls["E", "standard"]
        cls.e_late, cls.delayed = cls.controls["E", "delayed"]
        cls.c, cls.cash = cls.controls["C", "standard"]
        cls.diagnostic = run.invalid_examples(cls.standard, cls.cash)

    def test_calendar_and_journal(self):
        for (model, calendar), (result, fixture) in self.controls.items():
            with self.subTest(model=model, calendar=calendar):
                self.assertEqual((result["status"], result["decisions"], result["transitions"]), ("OK", 12, 252))
                self.assertEqual(result["last_common"], "2020-12-30")
                self.assertEqual(len(fixture.log), 264)
                self.assertEqual(fixture.log[-1]["sha256"], result["journal_sha256"])
                self.assertEqual({row["request"]["account"]["model"] for row in fixture.log}, {model})

    def test_cash_book_all_days(self):
        for calendar in experiment.PROFILES:
            result, fixture = self.controls["C", calendar]
            for row in [x for x in fixture.log if x["kind"] == "session"]:
                account = row["response"]["advance"]["account"]
                self.assertEqual((account["cash_micro"], account["nav_micro"]), (100_000_000_000,) * 2)
                self.assertEqual((account["stock"], account["unsettled"]), ({}, []))
                self.assertTrue(all(x["amount_micro"] == 0 for x in account["rights"]))
            self.assertEqual(result["account"]["rights"][0]["amount_micro"], 0)

    def test_same_terminal_prices_exact_components(self):
        self.assertEqual([self.standard.example.price(s, self.standard.days[-1]) for s in adapter.practice().IDS],
                         [self.delayed.example.price(s, self.delayed.days[-1]) for s in adapter.practice().IDS])
        self.assertEqual((self.e["account"]["nav_micro"], self.e_late["account"]["nav_micro"]),
                         (100_208_644_603, 100_212_165_237))
        delta = [r for r in report.comparison(self.rows) if r["model"] == "E"]
        self.assertEqual(tuple(sum(r[k] for r in delta) for k in ("delta_price_micro", "delta_earned_micro",
                                                               "fee_effect_micro", "delta_net_micro")),
                         (4_200_000, -1_000_000, 320_634, 3_520_634))
        by_issue = report.exposures(self.standard, self.delayed)
        self.assertEqual(sum(r["price_effect_micro"] for r in by_issue), 4_200_000)

    def test_cash_reserve_cuts(self):
        cuts = [(r["signal"], r["buy_shares_cut"]) for r in self.rows
                if r["model"] == "E" and r["calendar"] == "delayed" and r["buy_shares_cut"]]
        self.assertEqual(cuts, [("2020-04-30", 5), ("2020-11-30", 6)])
        self.assertTrue(all(r["reserve_micro"] <= r["open_cash_micro"] for r in self.rows))

    def test_release_moves_sale_receivable_once(self):
        for fixture in (self.standard, self.delayed):
            sale = experiment.record(fixture, "session", fixture.sale_day)
            fill = next(x for x in sale["response"]["market"]["fills"] if x["filled"] < 0)
            release = fill["release"]
            closed = experiment.record(fixture, "session", release)
            prior = closed["request"]["account"]
            after = closed["response"]["advance"]["account"]
            key = (fill["security_id"], sale["date"])
            before_keys = [(x["security_id"], x["origin"]) for x in prior["unsettled"]]
            after_keys = [(x["security_id"], x["origin"]) for x in after["unsettled"]]
            self.assertEqual(before_keys.count(key), 1)
            self.assertNotIn(key, after_keys)
            self.assertEqual(report.movements(closed)["released"],
                             sum(x["amount_micro"] for x in prior["unsettled"] if x["release"] == release))
        self.assertEqual(sum(x["release"] is None for x in self.e_late["account"]["unsettled"]), 8)

    def test_closed_prefix_and_future_price(self):
        result = run.prefix_report(self.standard)
        self.assertEqual((result["identical_records"], result["last_input_access"]), (87, "2020-04-30"))
        self.assertEqual(result["changed_close_cents"] - result["original_close_cents"], 1)
        self.assertNotEqual(result["changed_day_nav_micro"], result["original_day_nav_micro"])

    def test_source_release_tamper(self):
        self.expect_refusal("source_release", "STOP", "settlement/2020-02-03", "2020-01-31")

    def test_market_release_tamper(self):
        self.expect_refusal("returned_release", "STOP", "settlement/2020-02-03/SYN.004/release", "2020-01-31")

    def test_missing_held_mark(self):
        self.expect_refusal("missing_mark", "UNKNOWN", "request/marks_cents/SYN.015", "2020-01-31")
        self.assertEqual(self.diagnostic["missing_mark"]["last_call"], ["decision", "2020-01-31"])

    def test_terminal_mandatory_exit_keeps_closed_account(self):
        self.expect_refusal("mandatory_exit", "STOP", "2020-02-03/SYN.015", "2020-02-03")
        blocked = self.diagnostic["mandatory_exit"]
        self.assertEqual(blocked["phase"], "continuation")
        self.assertGreater(blocked["account"]["stock"]["SYN.015"], 0)
        self.assertEqual(blocked["last_call"], ["close", "2020-02-03"])

    def test_repeated_dividend(self):
        self.expect_refusal("double_payment", "STOP", "income.paid/SYN.000/2020-01-31", "2020-01-31")

    def test_foreign_book_cash(self):
        self.expect_refusal("foreign_book", "STOP", "E/2020-01-31/decision/request", "2020-01-31")
        own = experiment.record(self.standard, "decision", self.standard.second)["request"]["account"]
        self.assertEqual(self.diagnostic["foreign_book"]["account"], own)
        wrong = experiment.record(self.cash, "decision", self.cash.second)["request"]["account"]
        self.assertNotEqual(wrong["cash_micro"], own["cash_micro"])

    def test_duplicate_sale_credit_and_day_replay(self):
        self.expect_refusal("duplicate_sale_credit", "STOP", "account.unsettled/SYN.004/2020-02-03", "2020-02-05")
        self.expect_refusal("repeated_completed_day", "STOP", "date", "2020-02-06")

    def test_process_matches_core_and_preserves_input(self):
        row = experiment.record(self.standard, "session", self.standard.days[0])
        request = run.advance_request(row, self.standard.days)
        prior = deepcopy(request)
        self.assertEqual(adapter.process(request), row["response"]["advance"])
        self.assertEqual(request, prior)
        request.pop("income")
        self.assertEqual(adapter.process(request)["status"], "UNKNOWN")
        request["income"] = prior["income"]
        request["account"]["model"] = "C"
        self.assertEqual(adapter.process(request)["status"], "STOP")

    def test_rights_refusal_prevents_close_and_advance(self):
        fixture = experiment.Fixture("E")
        days = fixture.example.windows[:1]
        def rights(request):
            fixture.touch("rights", request["date"])
            return adapter.refusal("UNKNOWN", "coverage", "нет строки")
        with patch.object(adapter, "process", side_effect=AssertionError("advance")) as advance:
            blocked = adapter.drive("E", days, fixture.at_signal, fixture.session, fixture.decision,
                                    rights, fixture.close, fixture.save)
        advance.assert_not_called()
        self.assertEqual((blocked["status"], blocked["decisions"], blocked["transitions"]), ("UNKNOWN", 1, 0))
        self.assertEqual(fixture.calls[-1], ("rights", fixture.days[0]))
        self.assertEqual([row["kind"] for row in fixture.log], ["decision", "stop"])

    def test_save_precedes_first_price(self):
        fixture = experiment.Fixture("E")
        def save(row):
            if row["kind"] == "decision":
                raise OSError("журнал недоступен")
            fixture.save(row)
        blocked = adapter.drive("E", fixture.example.windows[:1], fixture.at_signal, fixture.session,
                                fixture.decision, fixture.rights, fixture.close, save)
        self.assertEqual((blocked["status"], blocked["decisions"], blocked["transitions"]), ("STOP", 0, 0))
        self.assertEqual([step for step, _ in fixture.calls], ["at_signal", "decision"])
        self.assertTrue(blocked["issues"][0]["key"].endswith("/save"))

    def test_journal_tamper(self):
        rows = deepcopy(self.standard.log)
        rows[1]["response"]["advance"]["account"]["cash_micro"] += 1
        actual = adapter.walker().verify_journal("E", self.standard.example.windows, rows, self.e["journal_sha256"])
        self.assertEqual(actual["status"], "STOP")

    def test_input_hash_failures(self):
        root = Path(__file__).resolve().parents[5]
        pins, error = run.verify_inputs(root)
        self.assertIsNone(error)
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp)
            key = next(iter(pins))
            self.assertEqual(run.verify_inputs(empty)[1]["status"], "UNKNOWN")
            changed = empty / key
            changed.parent.mkdir(parents=True)
            changed.write_bytes(b"bad")
            self.assertEqual(run.verify_inputs(empty)[1]["status"], "STOP")

    def expect_refusal(self, name, status, key, date):
        result = self.diagnostic[name]
        self.assertEqual((result["status"], result["issues"][0]["key"], result["last_common"]),
                         (status, key, date))
        self.assertEqual(result["account"]["date"], date)


if __name__ == "__main__":
    unittest.main()
