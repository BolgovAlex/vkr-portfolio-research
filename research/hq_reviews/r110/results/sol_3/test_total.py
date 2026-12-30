from copy import deepcopy
from fractions import Fraction
import importlib.util
from pathlib import Path
import unittest

from run import Observation, compare_versions, latest_comparison, sensitivity_cases
from total import total


def event(mode="LIVE", num=1, den=1, cash=0, complete=1):
    return {"mode": mode, "num": num, "den": den, "cash": cash, "complete": complete}


def observation(asof, p0, p1, item):
    return Observation("X00", 300, asof, p0, p1, item, total(p0, p1, item))


class TotalTests(unittest.TestCase):
    def test_split_and_cash_are_per_old_share(self):
        item = event(num=2, cash=400)
        before = deepcopy(item)
        self.assertEqual(total(10_000, 5_500, item), Fraction(7, 50))
        self.assertEqual(item, before)

    def test_reverse_split_keeps_fractional_shares(self):
        self.assertEqual(total(10_000, 30_000, event(num=1, den=3, cash=75)), Fraction(3, 400))
        self.assertEqual(total(100, 160, event(num=2, den=4)), Fraction(-1, 5))

    def test_zero_return_is_known(self):
        value = total(1_000, 1_000, event())
        self.assertEqual(value, Fraction(0))
        self.assertIs(type(value), Fraction)

    def test_exit_ignores_valid_terminal_price(self):
        item = event(mode="EXIT", num=0, cash=6_500)
        self.assertEqual(total(6_082, None, item), Fraction(209, 3_041))
        self.assertEqual(total(6_082, 2_000, item), Fraction(209, 3_041))
        self.assertIsNone(total(None, 2_000, item))

    def test_confirmed_zero_compensation_is_full_loss(self):
        value = total(5_651, None, event(mode="EXIT", num=0))
        self.assertEqual(value, Fraction(-1))
        self.assertIs(type(value), Fraction)

    def test_missing_and_incomplete_event_remain_unknown(self):
        self.assertIsNone(total(100, 55, None))
        self.assertIsNone(total(100, 55, event(num=2, cash=4, complete=0)))
        self.assertIsNone(total(100, None, event(mode="EXIT", num=0, cash=0, complete=0)))

    def test_missing_price_has_different_result_for_live_and_exit(self):
        self.assertIsNone(total(100, None, event()))
        self.assertIsNone(total(None, 50, event(num=2)))
        self.assertEqual(total(100, None, event(mode="EXIT", num=0, cash=100)), Fraction(0))

    def test_price_fields_do_not_coerce_nonintegers_or_invalid_values(self):
        for price in (True, False, "100", 100.0, Fraction(100), 0, -100):
            with self.subTest(price=price):
                with self.assertRaisesRegex(ValueError, "p0"):
                    total(price, None, None)
                with self.assertRaisesRegex(ValueError, "p1"):
                    total(100, price, event(mode="EXIT", num=0))

    def test_event_fields_do_not_coerce_nonintegers(self):
        for field in ("num", "den", "cash", "complete"):
            for value in (True, False, "1", 1.0, Fraction(1), None):
                with self.subTest(field=field, value=value):
                    item = event()
                    item[field] = value
                    with self.assertRaisesRegex(ValueError, field):
                        total(None, None, item)

    def test_event_requires_exact_keys(self):
        missing = event()
        missing.pop("cash")
        for item in ({}, missing, {**event(), "payment": 10}, [], True):
            with self.subTest(item=item):
                with self.assertRaisesRegex(ValueError, "event"):
                    total(100, 100, item)

    def test_inconsistent_modes_or_values_are_structural_errors(self):
        for item in (
            event(mode="EXPIRED"), event(mode=1), event(num=0), event(mode="EXIT"),
            event(mode="EXIT", num=0, den=2), event(num=-1), event(den=0),
            event(cash=-1), event(complete=2), event(num=0, complete=0),
        ):
            with self.subTest(item=item):
                with self.assertRaises(ValueError):
                    total(100, None, item)

    def test_import_by_full_path(self):
        path = Path(__file__).with_name("total.py").resolve()
        spec = importlib.util.spec_from_file_location("r110_role_total", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.total(100, 110, event()), Fraction(1, 10))


class DiagnosticsTests(unittest.TestCase):
    def test_split_and_cash_decomposition_flips_sign(self):
        row = latest_comparison(observation(302, 100, 55, event(num=2, cash=4)))
        self.assertEqual((row["price_sign"], row["total_sign"]), ("NEG", "POS"))
        self.assertEqual(row["difference"], Fraction(59, 100))
        self.assertEqual(row["cash_effect"], Fraction(1, 25))
        self.assertEqual(row["share_effect"], Fraction(11, 20))

    def test_zero_sign_and_missing_price_are_separate(self):
        from_zero = latest_comparison(observation(300, 100, 100, event(cash=1)))
        to_zero = latest_comparison(observation(300, 100, 90, event(cash=10)))
        exit_without_quote = latest_comparison(observation(300, 100, None, event(mode="EXIT", num=0)))
        exit_with_quote = latest_comparison(observation(300, 100, 80, event(mode="EXIT", num=0, cash=105)))
        self.assertEqual((from_zero["price_sign"], from_zero["total_sign"]), ("ZERO", "POS"))
        self.assertEqual((to_zero["price_sign"], to_zero["total_sign"]), ("NEG", "ZERO"))
        self.assertIsNone(exit_without_quote["difference"])
        self.assertEqual(exit_without_quote["total_return"], Fraction(-1))
        self.assertEqual(exit_with_quote["difference"], Fraction(1, 4))
        self.assertEqual(exit_with_quote["share_effect"], Fraction(-4, 5))

    def test_revision_requires_known_values_in_both_versions_for_difference(self):
        initial = observation(300, 100, 55, event(num=2, cash=4, complete=0))
        confirmed = observation(302, 100, 55, event(num=2, cash=4))
        known_at_end = observation(300, 100, 55, event(num=2, cash=4))
        revoked = observation(302, 100, 55, event(num=2, cash=4, complete=0))
        revised = observation(302, 100, 45, event(num=2, cash=4))
        self.assertIsNone(initial.value)
        self.assertEqual(compare_versions(initial, confirmed)["status"], "NEWLY_KNOWN")
        self.assertIsNone(compare_versions(initial, confirmed)["difference"])
        self.assertEqual(compare_versions(known_at_end, revoked)["status"], "BECAME_UNKNOWN")
        changed = compare_versions(known_at_end, revised)
        self.assertEqual((changed["status"], changed["difference"]), ("CHANGED", Fraction(-1, 5)))
        self.assertEqual(changed["changed_inputs"], "p1")

    def test_sensitivity_preserves_unknown_and_known_baselines(self):
        split = observation(302, 100, 55, event(num=2, cash=4))
        missing = observation(302, 100, None, event(mode="EXIT", num=0, cash=110, complete=0))
        resolved = observation(302, 100, None, event(mode="EXIT", num=0, cash=110))
        double = list(sensitivity_cases(split))[0]
        self.assertEqual((double["base_return"], double["alternative_return"]), (Fraction(7, 50), Fraction(9, 50)))
        artificial = list(sensitivity_cases(missing))[0]
        self.assertIsNone(artificial["base_return"])
        self.assertIsNone(artificial["difference"])
        buyout = list(sensitivity_cases(resolved))[0]
        self.assertEqual((buyout["base_return"], buyout["difference"]), (Fraction(1, 10), Fraction(-11, 10)))
        self.assertIsNone(missing.value)


if __name__ == "__main__":
    unittest.main()
