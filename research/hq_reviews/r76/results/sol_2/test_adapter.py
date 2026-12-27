"""Авторские проверки контракта, тождеств и воспроизведения R76 Sol 2."""

from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from adapter import BP, DATES, FIELDS, MICRO, START_DATE, START_NAV, fixed, log_days, process
from run import INPUTS, run, verify_inputs
from synthetic import pair, request, terminal_loss_bounds, zero_then_positive


class DrawdownTests(unittest.TestCase):
    def assert_failure(self, result, status, boundary):
        self.assertEqual(set(result), {"status", "reason"})
        self.assertEqual(result["status"], status)
        self.assertIn(boundary, result["reason"])

    def test_calendar_and_portable_pure_import(self):
        verify_inputs(REPO)
        self.assertEqual((len(DATES), DATES[0], DATES[-1]), (252, "2020-01-02", "2020-12-30"))
        cwd = Path.cwd()
        spec = importlib.util.spec_from_file_location("r76_isolated", ROLE / "adapter.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        book = pair()[0]
        before = json.dumps(book)
        self.assertEqual(module.process(book), process(book))
        self.assertEqual(json.dumps(book), before)
        self.assertEqual(Path.cwd(), cwd)

    def test_permutation_preserves_dollars_but_changes_log_allocation(self):
        a, b = pair()
        movement_a, movement_b = (
            Counter(tuple(row[key] for key in FIELDS) for row in book["rows"]) for book in (a, b)
        )
        self.assertEqual(movement_a, movement_b)
        result_a, result_b = process(a), process(b)
        for result in (result_a, result_b):
            self.assertEqual(result["status"], "OK")
            self.assertEqual(result["terminal_micro"], 95_000 * MICRO)
            self.assertEqual(result["return_bp"], "-500")
            self.assertEqual(result["log_bp"], "-512.932944")
            self.assertEqual(tuple(result[key] for key in FIELDS), (-6150 * MICRO, 1370 * MICRO, 220 * MICRO))
            self.assertEqual(result["log_identity_residual_exact_bp"], "0")
        self.assertNotEqual(result_a["log_contribution_bp"], result_b["log_contribution_bp"])

    def test_daily_telescoping_and_zero_net(self):
        for book in pair():
            with self.subTest(regime=book["regime"]):
                nav = [START_NAV, *(row["nav_micro"] for row in book["rows"])]
                money = [tuple(row[k] for k in FIELDS) for row in book["rows"]]
                end_log, days = log_days(nav, money)
                self.assertEqual(days[24], (0, Fraction(-60, 7), Fraction(80, 7), Fraction(-20, 7)))
                self.assertTrue(all(values[0] == sum(values[1:]) for values in days))
                self.assertEqual(sum(sum(values[1:]) for values in days), end_log)
                with localcontext() as ctx:
                    ctx.prec = 100
                    for t, (net, *components) in enumerate(days, start=1):
                        directly = ((Decimal(nav[t]) / nav[t - 1]).ln()) * BP
                        self.assertEqual(fixed(net), fixed(Fraction(directly)))
                        if nav[t] != nav[t - 1]:
                            signed = (money[t - 1][0], money[t - 1][1], -money[t - 1][2])
                            expected = tuple(fixed(Fraction(directly) * Fraction(v, nav[t] - nav[t - 1])) for v in signed)
                            self.assertEqual(tuple(fixed(v) for v in components), expected)

    def test_rounding_ties_and_large_cancelling_movements(self):
        self.assertEqual(fixed(Fraction(1, 2_000_000)), "0.000000")
        self.assertEqual(fixed(Fraction(3, 2_000_000)), "0.000002")
        self.assertEqual(fixed(Fraction(-3, 2_000_000)), "-0.000002")
        book = request({})
        price = 10**80
        for row in book["rows"]:
            row["nav_micro"] += 1
        book["rows"][0].update(price_micro=price, cost_micro=price - 1)
        result = process(book)
        self.assertEqual(result["status"], "OK")
        with localcontext() as ctx:
            ctx.prec = 200
            expected = (Decimal(START_NAV + 1) / START_NAV).ln() * BP * price
        self.assertEqual(result["log_contribution_bp"]["price"], fixed(Fraction(expected)))
        self.assertEqual(result["log_identity_residual_exact_bp"], "0")

    def test_peak_plateau_earliest_trough_and_recovery(self):
        a, b = map(process, pair())
        self.assertEqual(a["max_drawdown_bp"], "50000/21")
        self.assertEqual((a["peak_date"], a["trough_date"], a["recovery_date"]), ("2020-02-13", "2020-02-14", "2020-04-03"))
        self.assertEqual(a["episode"]["rebound_observed"]["transitions"], 34)
        self.assertFalse(a["episode"]["recovery_right_censored"])
        self.assertEqual(b["max_drawdown_bp"], "3000")
        self.assertEqual((b["peak_date"], b["trough_date"], b["recovery_date"]), ("2020-04-02", "2020-09-22", None))
        self.assertEqual(b["episode"]["rebound_observed"]["transitions"], 69)
        self.assertTrue(b["episode"]["recovery_right_censored"])

    def test_legs_use_fixed_peak_and_reconcile(self):
        a, b = map(process, pair())
        for result, denominator, legs in (
            (a, 105_000, ((-25_300, 360, -60, -25_000), (24_750, 300, -50, 25_000))),
            (b, 130_000, ((-39_450, 540, -90, -39_000), (3_840, 180, -20, 4_000))),
        ):
            episode = result["episode"]
            self.assertEqual(episode["peak_nav_micro"], denominator * MICRO)
            for key, amounts in zip(("fall", "rebound_observed"), legs):
                leg = episode[key]
                self.assertEqual(tuple(leg["signed_micro"].values()), tuple(v * MICRO for v in amounts))
                self.assertEqual(tuple(map(Fraction, leg["fraction_of_peak"].values())), tuple(Fraction(v, denominator) for v in amounts))
                self.assertEqual(sum(amounts[:3]), amounts[3])

    def test_initial_peak_and_first_overshoot(self):
        result = process(request({1: (-5000, 0, 0), 2: (4999, 0, 0), 5: (2, 0, 0)}))
        self.assertEqual(result["peak_date"], START_DATE)
        self.assertEqual(result["trough_date"], DATES[0])
        self.assertEqual(result["recovery_date"], DATES[4])
        self.assertEqual(result["max_drawdown_bp"], "500")

    def test_no_drawdown_and_censored_last_date(self):
        flat = process(request({}))
        self.assertEqual(flat["max_drawdown_bp"], "0")
        for field in ("peak_date", "trough_date", "recovery_date", "episode"):
            self.assertIsNone(flat[field])
        end = process(request({252: (-1, 0, 0)}))
        self.assertEqual(end["peak_date"], DATES[-2])
        self.assertEqual(end["trough_date"], DATES[-1])
        self.assertIsNone(end["recovery_date"])
        observed = end["episode"]["rebound_observed"]
        self.assertEqual(observed["transitions"], 0)
        self.assertEqual(observed["signed_micro"]["net_micro"], 0)

    def test_zero_on_path_and_zero_at_end(self):
        resumed = process(zero_then_positive())
        self.assertEqual(resumed["status"], "OK")
        self.assertEqual(resumed["terminal_micro"], 95_000 * MICRO)
        self.assertEqual(resumed["first_zero_nav_date"], DATES[49])
        self.assertEqual(resumed["max_drawdown_bp"], "10000")
        self.assertIsNone(resumed["log_bp"])
        self.assertIsNone(resumed["log_contribution_bp"])
        final_zero = process(request({252: (-100_000, 0, 0)}))
        self.assertEqual(final_zero["status"], "OK")
        self.assertEqual(final_zero["terminal_micro"], 0)
        self.assertEqual(final_zero["return_bp"], "-10000")
        self.assertIsNone(final_zero["log_bp"])

    def test_payment_is_a_transfer_after_accrual(self):
        book = request({3: (0, 102, 0)})
        estimate = process(book)
        book["rows"][4]["paid_micro"] = 102 * MICRO
        self.assertEqual(process(book), estimate)
        book["rows"][4]["nav_micro"] += 102 * MICRO
        self.assert_failure(process(book), "STOP", DATES[4])

    def test_complete_false_does_not_evaluate_its_rows(self):
        self.assert_failure(process(request({}) | {"complete": False, "rows": [True]}), "UNKNOWN", "complete")

    def test_missing_dates_and_required_observations(self):
        book = request({})
        self.assert_failure(process(book | {"rows": book["rows"][1:]}), "UNKNOWN", DATES[0])
        self.assert_failure(process(book | {"rows": book["rows"][:-1]}), "UNKNOWN", DATES[-1])
        del book["rows"][4]["date"]
        self.assert_failure(process(book), "UNKNOWN", DATES[4])
        book["rows"][4]["date"] = DATES[4]
        for field in ("nav_micro", *FIELDS):
            with self.subTest(field=field):
                changed = book | {"rows": [book["rows"][0] | {field: None}, *book["rows"][1:]]}
                self.assert_failure(process(changed), "UNKNOWN", DATES[0] + "/" + field)

    def test_contradictory_dates_take_precedence_over_a_gap(self):
        book = request({})
        first, second, *rest = book["rows"]
        self.assert_failure(process(book | {"rows": [first, first, *rest[:-1]]}), "STOP", DATES[0])
        self.assert_failure(process(book | {"rows": [second, first, *rest[:-1]]}), "STOP", DATES[0])
        self.assert_failure(process(book | {"rows": [first | {"date": START_DATE}, *rest]}), "STOP", "row 1")

    def test_bad_types_signs_and_balance(self):
        book = request({})
        for field, value in (("complete", 1), ("model", "A"), ("regime", 0), ("rows", {})):
            self.assert_failure(process(book | {field: value}), "STOP", field)
        first, *rest = book["rows"]
        for field, value in (("nav_micro", -1), ("price_micro", True), ("earned_micro", -1), ("cost_micro", -1), ("cost_micro", 3.0)):
            with self.subTest(field=field, value=value):
                self.assert_failure(process(book | {"rows": [first | {field: value}, *rest]}), "STOP", DATES[0] + "/" + field)
        self.assert_failure(process(book | {"rows": [first | {"nav_micro": START_NAV + 1}, *rest]}), "STOP", DATES[0])

    def test_loss_probability_uses_strict_thresholds_and_full_measure(self):
        ending = (90_000 * MICRO, 75_000 * MICRO, None)
        self.assertEqual(terminal_loss_bounds(ending, 0), ("5/9", "1"))
        self.assertEqual(terminal_loss_bounds(ending, 10_000), ("4/9", "8/9"))
        self.assertEqual(terminal_loss_bounds(ending, 25_000), ("0", "4/9"))
        self.assertEqual(terminal_loss_bounds((START_NAV, START_NAV, START_NAV), 0), ("0", "0"))


class OutputTests(unittest.TestCase):
    def test_refuses_a_modified_pinned_input_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for relative, _ in INPUTS:
                target = path / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((REPO / relative).read_bytes())
            altered = path / INPUTS[1][0]
            altered.write_bytes(altered.read_bytes() + b"\n")
            out = path / "out"
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                run(path, out)
            self.assertFalse(out.exists())

    def test_complete_output_and_byte_repeat(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            out_a, out_b = path / "a", path / "b"
            run(REPO, out_a)
            run(REPO, out_b)
            first = {p.name: p.read_bytes() for p in out_a.iterdir()}
            second = {p.name: p.read_bytes() for p in out_b.iterdir()}
            self.assertEqual(first, second)
            saved = json.loads(first["example.json"])
            self.assertEqual(process(saved["request"]), saved["response"])
            diag = json.loads(first["diagnostics.json"])
            self.assertEqual((diag["prefix_end"], diag["prefix_transitions"]), ("2020-02-03", 22))
            self.assertEqual(diag["incomplete"]["status"], "UNKNOWN")
            self.assertEqual(diag["duplicate_date"]["status"], "STOP")
            self.assertEqual(diag["missing_date"]["status"], "UNKNOWN")
            rows = list(csv.DictReader(first["daily.csv"].decode().splitlines()))
            self.assertEqual(len(rows), 504)
            self.assertTrue(all(row["log_residual_exact_bp"] == "0" for row in rows))
            svg = ElementTree.fromstring(first["figure.svg"])
            self.assertEqual(svg.attrib["viewBox"], "0 0 960 490")
            self.assertEqual(len(svg.findall("{http://www.w3.org/2000/svg}circle")), 6)
            self.assertIn(b"figure.svg", first["section.md"])


if __name__ == "__main__":
    unittest.main()
