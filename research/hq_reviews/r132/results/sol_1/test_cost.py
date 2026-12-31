import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r132.results.sol_1 import api, run


HIGH = api.GRID[-1]


def signal(day, end, keys, links=None, *, ready=True):
    return {"day": day, "end": end, "keys": keys, "links": links or {}, "ready": ready}


def target(*x, **extra):
    return {"x": x, "fee": 0.0, **extra}


class CostChecks(unittest.TestCase):
    def test_exit_without_purchase_and_cash_balance(self):
        account = api.Account(positions={"A": 0.6})
        job = signal("2019-01-31", "2019-02-28", (), ready=False)
        point, checks = api.plan_point(job, target(), account, HIGH)
        sale_rate = 0.01 + 0.0003 * 0.99
        self.assertEqual(point["buys"], 0)
        self.assertEqual(point["sells"], 0.6)
        self.assertAlmostEqual(point["A"], 1 - sale_rate * 0.6, places=14)
        api.close_month(account, job, point, (), checks)
        self.assertFalse(account.positions)
        self.assertAlmostEqual(account.nav, 100000 * (1 - sale_rate * 0.6))
        self.assertAlmostEqual(account.totals["cash_exit_cost_usd"], 100000 * sale_rate * 0.6)

    def test_mixed_side_rates_apply_commission_to_changed_prices(self):
        job = signal("2001-01-31", "2001-02-28", ("X", "Y"), {"Y": "OLD"})
        account = api.Account(positions={"OLD": 0.08, "EXIT": 0.12})
        point, checks = api.plan_point(job, target(0.06, 0.02), account, HIGH)
        s, f = 0.01, 0.0003
        b, l = s + f * (1 + s), s + f * (1 - s)
        expected_a = (1 - l * 0.20) / (1 + b * 0.06 - l * 0.02)
        buy, sale = expected_a * 0.06, 0.20 - expected_a * 0.02
        self.assertAlmostEqual(point["A"], expected_a, places=14)
        self.assertAlmostEqual(point["buys"], buy, places=14)
        self.assertAlmostEqual(point["sells"], sale, places=14)
        self.assertAlmostEqual(point["commission"], f * (1.01 * buy + 0.99 * sale), places=14)
        self.assertAlmostEqual(point["slippage"], s * (buy + sale), places=14)
        self.assertLessEqual(checks["a_residual"], 1e-12)

    def test_no_turnover_no_cost(self):
        job = signal("2001-01-31", "2001-02-28", ("X",), {"X": "OLD"})
        account = api.Account(positions={"OLD": 0.08})
        point, checks = api.plan_point(job, target(0.08), account, HIGH)
        self.assertEqual((point["A"], point["turnover"], point["cost"]), (1, 0, 0))
        api.close_month(account, job, point, (0.25,), checks)
        self.assertAlmostEqual(account.nav, 102000)

    def test_two_dates_and_compounded_cost(self):
        first = signal("2000-12-29", "2001-01-31", ("A", "B"))
        second = signal("2001-01-31", "2001-02-28", ("X", "C"), {"X": "A"})
        costly, free = api.Account(), api.Account()
        order = target(0.04, 0.09, turnover=99.0)
        for case, account in ((HIGH, costly), (api.FREE, free)):
            point, checks = api.plan_point(first, order, account, case)
            api.close_month(account, first, point, (0.30, -0.10), checks)
            self.assertEqual(account.entries, 1)
            c = 0.04 * 1.30 / (1 + 0.04 * 0.30 - 0.09 * 0.10)
            e = 0.09 * 0.90 / (1 + 0.04 * 0.30 - 0.09 * 0.10)
            point, checks = api.plan_point(second, target(0.03, 0.09), account, case)
            self.assertAlmostEqual(point["sells"], e + c - point["A"] * 0.03)
            self.assertAlmostEqual(point["buys"], point["A"] * 0.09)
            api.close_month(account, second, point, (0.20, 0.30), checks)
            self.assertEqual(account.months, 2)
        self.assertGreater(free.nav - costly.nav, costly.totals["cost_usd"])
        self.assertAlmostEqual(free.nav - costly.nav, costly.carried_cost_usd, places=7)
        self.assertEqual(free.carried_cost_usd, 0)

    def test_a_equation_and_control_opening_fail_closed(self):
        job = signal("2001-01-31", "2001-02-28", ("X",))
        order = target(0.06, nav=100001.0, turnover=0.06, prior="STRICT")
        account = api.Account()
        point, _ = api.plan_point(job, order, account, HIGH)
        with patch.object(api.feed, "fixed", return_value={**point, "A": point["A"] - 0.001}):
            with self.assertRaisesRegex(api.Stop, "^A_EQUATION$"):
                api.plan_point(job, order, account, HIGH)
        with self.assertRaisesRegex(api.Stop, "^CONTROL_OPENING_NAV$"):
            api.plan_point(job, order, account, api.CONTROL)

    def test_only_positive_targets_require_missing_substitution(self):
        job = signal("2001-01-31", "2001-02-28", ("X", "Z"))
        for weight, substitutions in ((0.0, 0), (1e-15, 1)):
            account = api.Account()
            point, checks = api.plan_point(job, target(weight, 0.0), account, api.FREE)
            api.close_month(account, job, point, (None, None), checks)
            self.assertEqual(account.substitutions, substitutions)
            self.assertEqual(account.nav, api.START_NAV)

    def test_sign_threshold_and_switches(self):
        rows = [{"slip_bp": bp, "sign": run.pair_sign(value)} for bp, value in
                [(0, 0.1), (1, api.TIE_BP), (5, -0.01), (10, 0.2), (25, None), (50, -0.2), (100, -1.0)]]
        self.assertEqual(run.brackets(rows), [[0, 5], [5, 10]])
        self.assertEqual(run.pair_sign(-api.TIE_BP), "TIE")

    def test_failed_control_blocks_alternatives(self):
        stopped = {end: {(api.CONTROL, book): {"status": "STOP", "reason": "FAKE", "months": 0}
                        for book in api.feed.BOOKS} for end in api.HORIZONS}
        with patch.object(api, "replay", return_value=(stopped, [])) as replay:
            paths, _, _, count = run.run_cases(Path("."), {}, {})
        self.assertEqual(replay.call_count, 1)
        self.assertEqual(count, 4)
        self.assertEqual(paths["2021-12-31"][HIGH, "H"]["reason"], "CONTROL_NOT_REPRODUCED")
        report = run.make_report(paths, [], {}, count)
        self.assertEqual(len(report["control"]), 8)
        self.assertEqual([r["book"] for r in report["control"]], [*api.feed.BOOKS, *api.feed.BOOKS])
        self.assertTrue(all(r["nav"] == run.UNKNOWN for r in report["control"]))


    def test_completed_report_renders_switches(self):
        results = {}
        for end, (_, months) in api.HORIZONS.items():
            results[end] = {}
            for case in api.CASES:
                navs = {"H": 110000.0, "B": 90000.0, "M": 108000.0, "E": 105000.0}
                if case.bp >= (50 if months == 270 else 100):
                    navs["E"] = 113000.0
                if case.bp >= 100 and months == 270:
                    navs["M"] = 112000.0
                for book, nav in navs.items():
                    results[end][case, book] = api.snapshot(api.Account(nav=nav, months=months))
        report = run.make_report(results, [], {}, 32)
        text = run.section(report)
        self.assertIn("0,25-0,50%", text)
        self.assertIn("0,50-1,00%", text)
        self.assertIn("B уступает H", text)
        self.assertEqual(len(report["pairs"]), 96)
        self.assertEqual(len(report["accounts"]), 64)


class Tape:
    BOOKS = ("H",)
    DAYS = ("2000-12-29", "2001-01-31")
    CALENDAR = (*DAYS, "2001-02-28")

    def __init__(self, last_answer=True):
        self.last_answer = last_answer
        self.trace = []

    def records(self, root):
        for day, end in zip(self.DAYS, self.CALENDAR[1:], strict=True):
            self.trace.append(("signal", day))
            yield signal(day, end, ("X",), {"X": "X"}), {"H": target(0.07)}, None

    def outcomes(self, root):
        rows = zip(self.DAYS, self.CALENDAR[1:], strict=True)
        for index, (day, end) in enumerate(rows):
            self.trace.append(("outcome", end))
            if index == 0 or self.last_answer:
                yield {"start": day, "day": end}

    def actual(self, job, outcome):
        return (0.25,)


class AdmissionChecks(unittest.TestCase):
    def test_points_precede_outcome_and_delete_future(self):
        signature = []
        first, last = Tape.CALENDAR[1:]
        horizons = {first: None, last: None}
        for available in (True, False):
            tape = Tape(last_answer=available)
            original = api.plan_point
            points = []

            def trace(job, order, account, case):
                result = original(job, order, account, case)
                tape.trace.append(("fixed", job["day"]))
                points.append(result[0])
                return result

            with patch.object(api, "plan_point", side_effect=trace):
                paths, events = api.replay(Path("."), (HIGH,), source=tape, horizons=horizons)
            self.assertEqual(tape.trace, [
                ("signal", Tape.DAYS[0]), ("fixed", Tape.DAYS[0]), ("outcome", first),
                ("signal", Tape.DAYS[1]), ("fixed", Tape.DAYS[1]), ("outcome", last),
            ])
            signature.append((points, paths[first][HIGH, "H"]))
            if not available:
                self.assertEqual(paths[last][HIGH, "H"]["status"], "UNKNOWN")
                self.assertEqual(paths[last][HIGH, "H"]["months"], 1)
                self.assertEqual(events[0]["reason"], "OUTCOME_UNAVAILABLE")
        self.assertEqual(*signature)


if __name__ == "__main__":
    unittest.main()
