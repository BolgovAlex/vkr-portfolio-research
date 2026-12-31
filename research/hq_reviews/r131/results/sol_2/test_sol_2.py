"""Авторские проверки протокола R131 на вымышленных ответах"""

import sys
import unittest
from copy import deepcopy
from math import fsum
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_2 import driver, query, run
from r131.results.sol_2.api import advance, align


NAMES = tuple(f"TEST_{n}" for n in range(8))
ROOT = Path("unused")
GRID = (
    ("2019-10-31", "2019-11-29"),
    ("2019-11-29", "2019-12-31"),
    ("2019-12-31", "2020-01-31"),
    ("2020-01-31", "2020-02-28"),
    ("2020-02-28", "2020-03-31"),
)
TOY = {"keys": ("TEST_NEW", "TEST_SAME"), "links": {"TEST_NEW": "TEST_OLD"}}
TOY_PRIOR = {"TEST_OLD": 0.1, "TEST_SAME": 0.2, "TEST_GONE": 0.1}


def job(day_end, keys=NAMES, links=None):
    return {"day": day_end[0], "end": day_end[1], "ready": bool(keys),
            "keys": keys, "links": {} if links is None else links}


def packet(row, values):
    return {"start": row["day"], "day": row["end"],
            "rows": {key: {"values": {"snapshot": value}, "leaving": value is None}
                     for key, value in zip(row["keys"], values, strict=True)}}


def series():
    same = {key: key for key in NAMES}
    return [job(GRID[0]), job(GRID[1], links=same), job(GRID[2], ()),
            job(GRID[3]), job(GRID[4], links=same)]


class AccountTests(unittest.TestCase):
    def test_links_rename_and_equal_name_without_link(self):
        c, e = align(TOY, TOY_PRIOR)
        self.assertEqual(c, (0.1, 0.0))
        self.assertAlmostEqual(e, 0.3)

    def test_reject_conflicting_link_and_invalid_position(self):
        for bad in (
            TOY | {"links": {"TEST_NEW": "TEST_OLD", "TEST_SAME": "TEST_OLD"}},
            TOY | {"links": {"TEST_NOT_CURRENT": "TEST_OLD"}},
            TOY | {"keys": ("TEST_NEW", "TEST_NEW")},
        ):
            with self.subTest(job=bad), self.assertRaises(ValueError):
                align(bad, TOY_PRIOR)
        for previous in ({"TEST_OLD": None}, {"TEST_OLD": -0.01}, {"TEST_OLD": float("inf")}, {"TEST_OLD": 1.01}):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                align(TOY, previous)

    def test_public_example_precise_money_and_zero_target(self):
        args = (TOY, 100000, TOY_PRIOR, (0.05, 0.0), (0.2, None))
        before = deepcopy(args)
        result = advance(*args)
        self.assertAlmostEqual(result["nav"], 100989.50)
        self.assertAlmostEqual(result["cash"], 94989.50)
        self.assertAlmostEqual(result["turnover"], 0.35)
        self.assertAlmostEqual(result["fee"] * 100000, 10.50)
        self.assertAlmostEqual(result["positions"]["TEST_NEW"] * result["nav"], 6000)
        self.assertEqual((result["positions"]["TEST_SAME"], result["missing_weight"]), (0.0, 0.0))
        self.assertAlmostEqual(result["nav"] / 100000, result["multiplier"])
        self.assertEqual(args, before)

    def test_full_exit_charges_fee_once_and_keeps_cash(self):
        result = advance({"keys": (), "links": {}}, 10000, TOY_PRIOR, (), ())
        self.assertAlmostEqual(result["turnover"], 0.4)
        self.assertAlmostEqual(result["cash"], 9998.80)
        self.assertEqual(result["cash"], result["nav"])
        self.assertEqual(result["positions"], {})

    def test_any_positive_unpriced_weight_is_missing(self):
        amount = 1e-18
        result = advance(TOY, 100, {}, (amount, 0.0), (None, None))
        self.assertEqual(result["missing_weight"], amount)
        self.assertGreater(result["positions"]["TEST_NEW"], 0)

    def test_complete_loss_and_invalid_return_are_distinct(self):
        result = advance(TOY, 10000, {}, (0.05, 0.0), (-1, None))
        self.assertEqual(result["positions"], {"TEST_NEW": 0.0, "TEST_SAME": 0.0})
        self.assertEqual(result["nav"], result["cash"])
        for value in (float("inf"), float("nan"), -1.00001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                advance(TOY, 10000, {}, (0.05, 0.0), (0, value))

    def test_limits_apply_after_fee_and_contract_checks_shape(self):
        eight = {"keys": NAMES, "links": {}}
        nine = {"keys": NAMES + ("TEST_8",), "links": {}}
        for target_job, goals, returns in (
            (eight, (0.1,) + (0.0,) * 7, (0.0,) * 8),
            (nine, (0.8 / 9,) * 9, (0.0,) * 9),
            (eight, (0.01,) * 8, (0.0,) * 7),
            (eight, (-1e-18,) + (0.0,) * 7, (0.0,) * 8),
        ):
            with self.subTest(goals=goals), self.assertRaises(ValueError):
                advance(target_job, 10000, {}, goals, returns)

    def test_turnover_uses_existing_drift_and_separate_comparator(self):
        j = job(GRID[1], links={key: key for key in NAMES})
        previous_targets = dict.fromkeys(NAMES, 0.1)
        drifted = previous_targets | {NAMES[0]: 0.13, NAMES[1]: 0.07}
        p = driver.plan(j, drifted, previous_targets, True)
        self.assertAlmostEqual(p["turnover"], 0.0600108, places=6)
        self.assertGreater(p["turnover"], p["turnover_from_targets"])
        self.assertAlmostEqual(p["sells"] + p["buys"], p["turnover"])


class PathTests(unittest.TestCase):
    def test_continue_from_same_account_in_flat_and_cross_year(self):
        jobs = series()
        returns = [(0.2,) + (0.0,) * 7, (None,) + (0.1,) * 7, (), (0.0,) * 8, (0.0,) * 8]
        packets = [packet(j, r) for j, r in zip(jobs, returns, strict=True)]
        rows = list(driver.walk(jobs, lambda: iter(packets), GRID))
        self.assertEqual([r["status"] for r in rows], ["STRICT", "FLAT", "FLAT", "FLAT", "FLAT"])
        self.assertEqual(rows[1]["first_unknown"]["day"], GRID[1][0])
        self.assertEqual(rows[1]["first_unknown"]["count"], 1)
        self.assertEqual(rows[2]["decision"]["type"], "CASH")
        self.assertEqual(len(rows[2]["decision"]["exits"]), len(NAMES))
        self.assertAlmostEqual(rows[2]["ledger"]["sell_usd"],
                               rows[1]["after"]["nav"] * fsum(rows[1]["after"]["positions"].values()))
        self.assertAlmostEqual(rows[2]["after"]["nav"],
                               rows[1]["after"]["nav"] - rows[2]["ledger"]["fee_usd"])
        self.assertEqual(rows[3]["decision"]["type"], "RETURN_AFTER_CASH")
        self.assertEqual(rows[3]["before"]["nav"], rows[2]["after"]["nav"])
        self.assertTrue(all(r["ledger"]["max_balance_error_usd"] < 1e-8 for r in rows))
        summary, _ = run.analyze(rows)
        self.assertEqual((summary["strict"]["months"], summary["flat"]["months"]), (1, 5))
        self.assertNotIn("weight", summary["first_unknown"])
        self.assertIsNone(summary["money"]["ALL"]["substituted_weights_sum"])

    def test_equal_is_frozen_before_fetch_and_current_outcome_is_hidden(self):
        jobs = series()[:2]
        fine = packet(jobs[0], (0.1,) * 8)
        seen = []

        def outcomes():
            seen.append("first")
            yield fine
            raise AssertionError("Раскрыт исход запрошенного месяца")

        equal = driver.feed.equal

        def mark(*args):
            seen.append("decision")
            return equal(*args)

        with patch.object(driver.feed, "equal", mark):
            rows = list(driver.walk(jobs, outcomes, GRID[:2], reveal_terminal=False))
        self.assertEqual(seen, ["decision", "first", "decision"])
        self.assertEqual(rows[1]["status"], "SIGNAL")
        self.assertIsNone(rows[1]["after"])

    def test_missing_outcome_stream_does_not_invent_new_start(self):
        jobs = series()[:2]
        known = packet(jobs[0], (0.1,) * 8)
        rows = list(driver.walk(jobs, lambda: iter([known]), GRID[:2]))
        self.assertEqual(rows[1]["before"]["nav"], rows[0]["after"]["nav"])
        self.assertEqual(rows[1]["status"], "FLAT")
        self.assertEqual(rows[1]["reason"], "OUTCOME_UNAVAILABLE")
        self.assertEqual(rows[1]["missing"], NAMES)

    def test_bad_outcome_stops_before_new_decision_or_use_of_other_outcome(self):
        good, bad, *_ = series()

        def jobs():
            yield good
            yield bad
            raise AssertionError("Новое решение после STOP")

        def outcomes():
            yield packet(good, (0.1,) * 8)
            yield packet(bad, (-1.5,) + (0.0,) * 7)
            raise AssertionError("Новый исход после STOP")

        rows = list(driver.walk(jobs(), outcomes, GRID))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["status"], "STOP")
        self.assertEqual(rows[1]["reason"], "OUTCOME_ERROR")
        self.assertEqual(rows[1]["before"]["nav"], rows[0]["after"]["nav"])
        self.assertIsNone(rows[1]["after"])

    def test_missing_signal_is_stop_not_a_cash_decision(self):
        initial = job(GRID[0], ())
        rows = list(driver.walk([initial], lambda: iter([packet(initial, ())]), GRID[:2]))
        self.assertEqual([row["status"] for row in rows], ["STRICT", "STOP"])
        self.assertIsNone(rows[-1]["decision"])

    def test_request_limits_right_edge_and_never_opens_initial_outcome_by_default(self):
        first = driver.feed.FIRST
        next_day = driver.feed.CALENDAR[1]
        args = []

        def jobs(root, *, through):
            args.append(("jobs", through))
            yield job((first, next_day))

        def outcomes(root, *, through):
            args.append(("outcomes", through))
            yield packet(job((first, next_day)), (None,) + (0.0,) * 7)

        with patch.object(driver.feed, "jobs", jobs), patch.object(driver.feed, "outcomes", outcomes):
            early = query.request(ROOT, first)
            after = query.request(ROOT, first, after=True)
        self.assertEqual(args, [("jobs", first), ("jobs", first), ("outcomes", next_day)])
        self.assertEqual(early["decision"], after["decision"])
        self.assertIsNone(early["after"])
        self.assertEqual(after["first_unknown"]["count"], 1)

    def test_unknown_leaving_flag_is_not_counted_as_known_non_exit(self):
        day_end = (driver.feed.FIRST, driver.feed.CALENDAR[1])
        signal = job(day_end)
        values = packet(signal, (None,) + (0.0,) * 7)
        values["rows"][NAMES[0]]["leaving"] = None
        rows = list(driver.walk([signal], lambda: iter([values]), (day_end,)))
        month = next(run.month_counts(rows))
        self.assertEqual(month["missing_positive_count"], 1)
        self.assertIsNone(month["missing_leaving_count"])

    def test_annual_metrics_include_initial_peak_and_exact_year_grid(self):
        ending_dates = [f"1997-{month:02}-28" for month in range(1, 13)]
        rows = [dict(end=ending, ready=True, after={"nav": 90000}) for ending in ending_dates]
        a = run.metrics(rows)
        self.assertEqual(a["full_calendar_years"], ["1997"])
        self.assertAlmostEqual(a["cagr"], -0.1)
        self.assertAlmostEqual(a["max_drawdown"]["depth"], 0.1)
        self.assertEqual(a["max_drawdown"]["peak"], driver.feed.FIRST)
        self.assertEqual(run.metrics(rows[1:])["full_calendar_years"], [])


if __name__ == "__main__":
    unittest.main()
