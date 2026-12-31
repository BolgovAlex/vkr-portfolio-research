import unittest
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import FIELDS, STOCK_CAP, TICKER_CAP, weights
from run import _compare, _problem, _problem_summary


DAY = "2001-05-31"


def member(*missing, key="001", cusip=None):
    return {
        "values": {field: None if field in missing else 0 for field in FIELDS},
        "permno": key,
        "cusip": cusip,
        "observed": False,
    }


def signal(members, day=DAY):
    return {"day": day, "members": members}


def portfolio(size):
    return signal({f"A{index}": member(key=f"{index:03d}") for index in range(size)})


class WeightsTest(unittest.TestCase):
    def test_exact_caps_for_seven_eight_nine(self):
        for size, each, cash in (
            (7, Fraction(1, 10), Fraction(3, 10)),
            (8, Fraction(1, 10), Fraction(1, 5)),
            (9, Fraction(4, 45), Fraction(1, 5)),
        ):
            with self.subTest(size=size):
                result = weights(portfolio(size), "FULL")
                self.assertEqual(result["status"], "OK")
                self.assertEqual(set(result["weights"].values()), {each})
                self.assertEqual(result["cash"], cash)
                self.assertEqual(sum(result["weights"].values()) + result["cash"], 1)
                self.assertLessEqual(sum(result["weights"].values()), STOCK_CAP)
                self.assertLessEqual(max(result["weights"].values()), TICKER_CAP)

    def test_all_keeps_incomplete_and_unkeyed(self):
        initial = signal({"AA": member(key=None), "BB": member(*FIELDS, key=None)})
        result = weights(initial, "ALL")
        self.assertEqual(result["weights"], {"AA": TICKER_CAP, "BB": TICKER_CAP})
        self.assertEqual(result["cash"], STOCK_CAP)

    def test_no_candidates_keeps_full_cash_and_all_zero_rows(self):
        initial = signal({"AA": member(key=None), "BB": member(FIELDS[0])})
        result = weights(initial, "CORE")
        self.assertEqual(result["status"], "EMPTY")
        self.assertEqual(result["weights"], {"AA": Fraction(0), "BB": Fraction(0)})
        self.assertEqual(result["cash"], Fraction(1))
        self.assertEqual(weights(signal({}), "ALL")["status"], "EMPTY")

    def test_known_zero_and_first_eight_vs_full(self):
        initial = signal({
            "AA": member(key=None, cusip="CUSIP.TESTAA"),
            "BB": member(FIELDS[-1]),
            "CC": member(FIELDS[0]),
        })
        core = weights(initial, "CORE")
        full = weights(initial, "FULL")
        self.assertEqual(core["weights"], {"AA": TICKER_CAP, "BB": TICKER_CAP, "CC": 0})
        self.assertEqual(full["weights"], {"AA": TICKER_CAP, "BB": 0, "CC": 0})
        self.assertTrue(all(isinstance(value, Fraction) for value in full["weights"].values()))
        self.assertIsInstance(full["cash"], Fraction)

    def test_lost_field_acts_as_missing_not_zero(self):
        row = member()
        del row["values"][FIELDS[0]]
        self.assertEqual(weights(signal({"AA": row}), "FULL")["status"], "EMPTY")
        self.assertEqual(weights(signal({"AA": row}), "CORE")["status"], "EMPTY")

    def test_spurious_status_cannot_create_a_key(self):
        initial = signal({
            "AA": {**member(key=None), "status": "OK", "reason": "CUSIP:AMBIGUOUS"},
            "BB": {**member(), "reason": "PERMNO:UNIQUE|CUSIP:SHARED_ID"},
        })
        self.assertEqual(weights(initial, "FULL")["weights"], {"AA": 0, "BB": TICKER_CAP})

    def test_fill_uses_only_the_ready_mask_of_current_members(self):
        initial = signal({
            "AA": member(),
            "BB": member(FIELDS[-1], key="002"),
            "CC": member(FIELDS[-2], key="003"),
            "DD": member(key=None),
        })
        fill = {
            "AA": {"ready": True, "values": initial["members"]["AA"]["values"]},
            "BB": {"ready": True, "filled": [FIELDS[-1]]},
            "CC": {"ready": False},
            "DD": {"ready": False},
        }
        original = deepcopy((initial, fill))
        result = weights(initial, "FILL", fill)
        self.assertEqual(result["weights"], {"AA": TICKER_CAP, "BB": TICKER_CAP, "CC": 0, "DD": 0})
        self.assertEqual(result["cash"], STOCK_CAP)
        self.assertEqual((initial, fill), original)

    def test_fill_rejects_bad_or_incomplete_mask(self):
        initial = signal({"AA": member(FIELDS[-1])})
        for mask in (None, {}, {"BB": {"ready": True}}, {"AA": {"ready": 1}}, {"AA": True}):
            with self.subTest(mask=mask), self.assertRaisesRegex(ValueError, "FILL"):
                weights(initial, "FILL", mask)

    def test_mode_selection_ignores_outcomes_and_future_fields(self):
        original = signal({"AA": member(), "BB": member(FIELDS[-1], key="002")})
        changed = deepcopy(original)
        changed["outcome"] = {"day": "2001-06-29"}
        changed["members"]["AA"].update(leaving=True, future_ready=False)
        changed["members"]["BB"].update(leaving=False, future_ready=True)
        for mode in ("ALL", "CORE", "FULL"):
            with self.subTest(mode=mode):
                self.assertEqual(weights(original, mode), weights(changed, mode))

    def test_invalid_key_or_date_reports_contract_error(self):
        for initial, mode in (
            (signal({"": member()}), "ALL"),
            (signal({"AA": member(key=3)}), "CORE"),
            (signal({"AA": member()}, "20010531"), "ALL"),
            (signal({"AA": member()}), "OTHER"),
        ):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                weights(initial, mode)

    def test_import_without_feed_or_other_role(self):
        spec = spec_from_file_location("r129_integration", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        self.assertEqual(api.weights(portfolio(9), "ALL"), weights(portfolio(9), "ALL"))


class ComparisonTest(unittest.TestCase):
    def test_distance_counts_cash_and_changed_support(self):
        initial = signal({"AA": member(), "BB": member(FIELDS[0]), "CC": member(key=None)})
        result = _compare("ALL", "FULL", weights(initial, "ALL"), weights(initial, "FULL"))
        self.assertEqual((result["common"], result["left_only"], result["right_only"]), (1, 2, 0))
        self.assertEqual(result["redistributed"], Fraction(1, 5))
        self.assertEqual(result["cash_move"], Fraction(1, 5))

    def test_distance_between_different_dates_is_rejected(self):
        left = weights(signal({"AA": member()}), "ALL")
        right = weights(signal({"AA": member()}, "2001-06-29"), "ALL")
        with self.assertRaisesRegex(ValueError, "одну дату"):
            _compare("ALL", "ALL", left, right)


class ProblemTest(unittest.TestCase):
    def test_separates_optional_core_and_key_causes(self):
        members = {
            "FULL": member(),
            "CORE": member(FIELDS[-1], key="002"),
            "INCOMPLETE": member(FIELDS[0], FIELDS[-1], key="003"),
            **{f"U{index}": member(key=None) for index in range(7)},
        }
        row = _problem(signal(members), {"FULL": 1, "CORE": 2})
        self.assertEqual(row["full_gap"], Fraction(7, 10))
        self.assertEqual(row["omit_three"], Fraction(1, 10))
        self.assertEqual(row["additional_feature_repair"], Fraction(1, 10))
        self.assertEqual(row["remaining_key_gap"], Fraction(1, 2))
        self.assertEqual(row["label_only_gap"], 0)
        self.assertEqual(row["key_missing_slots"], 5)
        self.assertEqual(row["min_cells_with_keys"], 3)
        self.assertIsNone(row["min_cells_for_eight_with_keys"])
        result = _problem_summary([row])
        self.assertEqual(result["shares_of_full_gap"]["all_feature_repair"], Fraction(2, 7))
        self.assertEqual(result["equivalent_usd_sums"]["remaining_key_gap"], 50_000)

    def test_minimum_field_repair_prefers_fewer_cells(self):
        members = {f"F{index}": member(key=f"{index:03d}") for index in range(7)}
        members["CHOICE_A"] = member(FIELDS[0], FIELDS[1], key="099")
        members["CHOICE_B"] = member(FIELDS[-1], key="100")
        row = _problem(signal(members), {"FULL": 7, "CORE": 8})
        self.assertEqual(row["min_cells_for_eight_with_keys"], 1)
        self.assertEqual(row["key_missing_slots"], 0)
        self.assertEqual(row["remaining_key_gap"], 0)


if __name__ == "__main__":
    unittest.main()
