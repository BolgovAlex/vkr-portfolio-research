"""Авторские проверки без частных данных и вызовов SLSQP"""

import sys
import unittest
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131.results.sol_2.api import align
from r132 import feed
from r132.results.sol_2 import driver, report, run
from r132.results.sol_2.api import (
    Account, NAV_TOL, WEIGHT_TOL, apply_decision, apply_fixed, bps, exposure, sign,
)


BOOKS = feed.BOOKS
NAMES = tuple(f"TEST_{i}" for i in range(8))
GRID = (("2020-03-31", "2020-04-30"), ("2020-04-30", "2020-05-29"), ("2020-05-29", "2020-06-30"))
MISSING = (GRID[0][1], GRID[1][1])
EXAMPLE = ((None, 0.1) + (0.0,) * 6, (0.2, None) + (0.0,) * 6, (0.0,) * 8)


def tape(returns=EXAMPLE):
    records, outcomes, calendar, checkpoints = [], [], {}, {}
    accounts = dict.fromkeys(BOOKS, Account())
    for i, ((day, end), r) in enumerate(zip(GRID, returns, strict=True)):
        links = {name: name for name in NAMES} if i else {}
        job = dict(day=day, end=end, keys=NAMES, ready=True, links=links)
        orders = {}
        for book, account in accounts.items():
            c, e = align(job, account.positions)
            x = feed.equal(len(c), c, e)
            e, t, f = exposure(job, account, x)
            phase = "FLAT" if account.substitutions else "STRICT"
            orders[book] = dict(x=x, nav=account.nav, prior=phase, exit=e, turnover=t, fee=f)
            after = apply_decision(job, account, x, r, 0)
            calendar[day, book] = dict(end=end, ready="True", prior=phase,
                                       status="FLAT" if after.substitutions else "STRICT",
                                       missing=str(after.substitutions - account.substitutions))
            accounts[book] = after
        records.append((job, orders, "SAVED_NODES_B"))
        outcomes.append(dict(start=day, day=end, rows={
            key: {"values": {"snapshot": result}} for key, result in zip(NAMES, r, strict=True)
        }))
        checkpoints[i] = {book: dict(months=s.months, nav=s.nav, substitutions=s.substitutions,
                                     turnover=s.turnover, fees=s.fees) for book, s in accounts.items()}
    return records, outcomes, calendar, checkpoints


@contextmanager
def artificial_matrices():
    with patch.object(feed, "historical", lambda job: "HISTORICAL"), patch.object(
        feed, "scenarios", lambda job, nodes: nodes,
    ):
        yield


def equal_solver(matrix, c, e, criterion):
    x = feed.equal(len(c), c, e)
    turnover = e + sum(abs(a - b) for a, b in zip(x, c, strict=True))
    return dict(x=x, gap=0.0, fee=turnover * feed.FEE, turnover=turnover)


class ArithmeticTests(unittest.TestCase):
    def test_loss_on_positive_weight_and_unknown_at_zero(self):
        job = dict(keys=("TEST_HELD", "TEST_ZERO"), links={}, end="2020-04-30")
        start = Account()
        x = (0.06, 0.0)
        _, _, fee = exposure(job, start, x)
        point = feed.fixed(job, dict(x=x, fee=fee), start.positions)
        for tag, factor in ((-1, 0), (0, 1), (1, 2)):
            with self.subTest(tag=tag):
                clear = apply_fixed(job, start, point, (None, None), tag)
                settle = apply_decision(job, start, x, (None, None), tag)
                self.assertAlmostEqual(clear.nav, settle.nav)
                self.assertEqual(clear.substitutions, 1)
                self.assertEqual(settle.positions["TEST_ZERO"], 0)
                self.assertAlmostEqual(settle.positions["TEST_HELD"] * settle.nav, 6000 * factor)
        zero = apply_decision(job, start, (0, 0), (None, None), 1)
        self.assertEqual((zero.substitutions, zero.nav), (0, start.nav))

    def test_same_substitute_different_weights_and_captured_prior(self):
        job = dict(keys=("TEST",), links={"TEST": "TEST"}, end="2020-04-30")
        prior = Account(positions={"TEST": 0.08})
        before = deepcopy(prior)
        result = [apply_decision(job, prior, (goal,), (None,), -1) for goal in (0.03, 0.07)]
        self.assertGreater(result[0].nav, result[1].nav)
        self.assertEqual(prior, before)
        self.assertTrue(all(s.positions == {"TEST": 0.0} for s in result))

    def test_fixed_recomputes_fees_using_its_actual_positions(self):
        job = dict(keys=("TEST",), links={"TEST": "TEST"})
        saved: dict = dict(x=(0.07,), fee=0.07 * feed.FEE)
        empty: dict = feed.fixed(job, saved, {})
        stocked: dict = feed.fixed(job, saved, {"TEST": 0.09})
        self.assertNotEqual(empty["commission"], stocked["commission"])
        y = saved["x"][0] / (1 - saved["fee"])
        self.assertAlmostEqual(empty["x"][0] / empty["A"], y, 14)
        self.assertAlmostEqual(stocked["x"][0] / stocked["A"], y, 14)

    def test_budget_counts_attempt_including_refusal_and_blocks_overrun(self):
        def refused(*args):
            raise driver.CheckError("TEST_REFUSAL")

        budget = driver.SolveBudget(refused, limit=1)
        with self.assertRaisesRegex(ValueError, "TEST_REFUSAL"):
            budget(0, "H", None, (), 0)
        with self.assertRaisesRegex(ValueError, "SOLVE_BUDGET"):
            budget(0, "M", None, (), 0)
        with self.assertRaisesRegex(ValueError, "SOLVE_SCOPE"):
            budget(0, "E", None, (), 0)
        self.assertEqual(budget.calls.total(), 1)


class ContinuationTests(unittest.TestCase):
    def test_control_reproduces_end_nav_positions_and_flags(self):
        records, outcomes, calendar, checkpoints = tape()
        result = driver.control(records, outcomes, {label: {"books": checkpoints[i]} for label, i in
                                                   (("prefix", 0), ("end", 2))},
                                calendar, grid=GRID, missing_ends=MISSING,
                                horizons=((GRID[0][1], 1, "prefix"), (GRID[-1][1], 3, "end")))
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["checkpoints"][GRID[-1][1]]["B"].substitutions, 2)
        self.assertLessEqual(result["max_error"]["fixed_nav"], NAV_TOL)
        self.assertLessEqual(result["max_error"]["fixed_x"], WEIGHT_TOL)

    def test_common_prefix_and_current_targets_survive_changed_future(self):
        records, outcomes, _, _ = tape()
        alternate = deepcopy(outcomes)
        alternate[0]["rows"][NAMES[1]]["values"]["snapshot"] = 0.9
        prefix = dict.fromkeys(BOOKS, Account())
        histories = []

        def trial(responses):
            trace = []

            def solver(matrix, c, e, criterion):
                trace.append((matrix, c))
                return equal_solver(matrix, c, e, criterion)

            def stream():
                for index, row in enumerate(responses):
                    trace.append(row["day"])
                    self.assertEqual(len([v for v in trace if isinstance(v, tuple)]), 9 * index)
                    yield row

            budget = driver.SolveBudget(solver)
            fixed = feed.fixed

            def track_fixed(job, order, positions):
                trace.append("P" + job["day"])
                return fixed(job, order, positions)

            # Измененный исход не участвует в выборе текущей цели архива
            with artificial_matrices(), patch.object(feed, "fixed", track_fixed):
                actual = driver.branches(records, stream(), prefix, budget, grid=GRID, missing_ends=MISSING)
            histories.append(trace)
            self.assertEqual(budget.calls.total(), 18)
            return actual

        result = trial(outcomes)
        # Для независимого измененного архива нулевой контроль обязан заметить новую базу
        changed_records, _, _, _ = tape(((None, 0.9) + (0.0,) * 6, EXAMPLE[1], EXAMPLE[2]))
        records = changed_records
        changed = trial(alternate)
        edge = GRID[0][1]
        traces = [t[:t.index(edge) + 1] for t in histories]
        self.assertEqual(traces[0], traces[1])
        self.assertNotEqual(histories[0], histories[1])
        self.assertEqual(result["issues"], [])
        self.assertEqual(changed["issues"], [])
        self.assertEqual(len(result["fixed"]), 36)
        self.assertEqual(len(result["adaptive"]), 12)
        self.assertNotEqual(result["adaptive"][1, "H"].nav, result["adaptive"][-1, "H"].nav)
        self.assertAlmostEqual(result["adaptive"][0, "B"].nav, result["fixed"][(0, 0), "B"].nav)

    def test_control_refuses_changed_basis_instead_of_adjusting_zero_targets(self):
        records, rows, _, _ = tape()
        modified = deepcopy(rows)
        modified[0]["rows"][NAMES[1]]["values"]["snapshot"] = 0.9
        with artificial_matrices():
            r = driver.branches(records, modified, dict.fromkeys(BOOKS, Account()),
                                driver.SolveBudget(equal_solver), grid=GRID, missing_ends=MISSING)
        self.assertTrue(all((0, book) not in r["adaptive"] for book in BOOKS))
        self.assertEqual(sum(row["reason"] == "ADAPTIVE_ZERO_PLAN" for row in r["issues"]), 4)
        self.assertEqual(len(r["fixed"]), 36)

    def test_one_book_matrix_refusal_preserves_other_books(self):
        records, outcomes, _, _ = tape()

        def scenario(job, nodes):
            if nodes == "SAVED_NODES_B":
                raise driver.CheckError("TEST_B_INVALID")
            return nodes

        budget = driver.SolveBudget(equal_solver)
        with patch.object(feed, "historical", lambda job: "HISTORICAL"), patch.object(feed, "scenarios", scenario):
            r = driver.branches(records, outcomes, dict.fromkeys(BOOKS, Account()), budget,
                                grid=GRID, missing_ends=MISSING)
        self.assertEqual(budget.calls.total(), 12)
        self.assertEqual(len(r["fixed"]), 36)
        self.assertTrue(all(book != "B" for _, book in r["adaptive"]))
        self.assertEqual({row["book"] for row in r["issues"]}, {"B"})

    def test_wrong_outcome_date_preserves_closed_prefix_and_stops_tail(self):
        records, outcomes, _, _ = tape()
        outcomes[1]["day"] = "2020-05-28"
        budget = driver.SolveBudget(equal_solver)
        with artificial_matrices():
            r = driver.branches(records, outcomes, dict.fromkeys(BOOKS, Account()), budget,
                                grid=GRID, missing_ends=MISSING)
        self.assertEqual(len(r["issues"]), 1)
        self.assertEqual(r["issues"][0]["reason"], "OUTCOME_CALENDAR")
        self.assertEqual(r["signals"], 2)
        self.assertEqual(budget.calls.total(), 9)
        self.assertFalse(r["fixed"])


class ReportTests(unittest.TestCase):
    def test_sign_threshold_and_minimal_common_change(self):
        self.assertEqual([sign(v) for v in (-0.00011, -0.0001, 0.0001, 0.00011)], [-1, 0, 0, 1])
        start = dict(H=120, M=110, E=100, B=90)
        samples = {
            (0, 0): start,
            (1, 0): start | {"M": 121},
            (0, -1): start | {"B": 115},
            (1, 1): start | {"M": 130, "B": 100},
            (-1, 0): {"H": 100},
        }
        pairs = {row["pair"]: row for row in report.pair_range(samples, start)}
        row = pairs["M/H"]
        self.assertEqual((row["complete"], row["stop"], row["strict_switches"]), (4, 1, 2))
        self.assertEqual(row["min_nonzero_for_switch"], 1)
        self.assertEqual(row["max_patterns"], "0/0/2")
        self.assertAlmostEqual(row["max_bps"], bps(130, 120))
        stats, observed = report.orders(samples, start)
        self.assertEqual((stats["strict_switches"], stats["leader_switches"], stats["min_nonzero_for_leader_switch"]),
                         (3, 2, 1))
        self.assertEqual(sum(row["vectors"] for row in observed), 4)

    def test_control_has_eight_ordered_rows_and_does_not_invent_missing_nav(self):
        end = "2019-06-28"
        state = Account(nav=123456.123456789, months=270, end=end)
        available = {"checkpoints": {end: {"M": state}}}
        rows = list(report.controls(available))
        self.assertEqual(tuple(rows[0]), ("book", "end", "months", "nav", "substitutions"))
        self.assertEqual(tuple(r["book"] for r in rows), BOOKS * 2)
        self.assertEqual(rows[2]["nav"], 123456.123456789)
        self.assertIsNone(rows[-1]["nav"])

    def test_no_solver_on_unverified_control_and_all_grid_keys_stay_in_report(self):
        budget = driver.SolveBudget(lambda *a: self.fail("Вызван решатель без контроля"))
        with patch.object(run, "accepted", side_effect=driver.CheckError("TEST_INPUT")):
            base, branch = run.execute(Path("unused"), Path("unused"), budget)
        result, tables = report.make_report(base, branch, budget, ("1", "2", "3", "4", "5"))
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(len(tables["control"]), 8)
        self.assertEqual(tables["pairs"][0]["complete"], 0)
        self.assertEqual(tables["pairs"][0]["stop"], 243)
        self.assertEqual(budget.calls.total(), 0)


if __name__ == "__main__":
    unittest.main()
