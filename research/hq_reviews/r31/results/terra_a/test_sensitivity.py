"""Проверки исходных ключей и точных условных границ"""

import copy
import sys
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import sensitivity as s


def fixture():
    carry = {"signal": "2020-03-31", "security_id": "CUSIP.TEST", "first_close_date": "2020-04-01", "active": "0"}
    mark = {"signal": "2020-03-31", "security_id": "CUSIP.TEST", "active": "0", "next_session": "2020-04-01",
            "signal_at_utc": "2020-03-31T23:00:00+00:00", "nominal_mark_admitted": "1",
            "admission": "CONDITIONAL", "mark_status": "conditional_nominal_close", "mark_usd": "29.15"}
    close = {"signal": "2020-03-31", "security_id": "CUSIP.TEST", "date": "2020-04-01", "admissible": "OK",
             "source_status": "conditional_nominal_vendor_close", "unit": "USD", "cash_failure": "false",
             "basis_failure": "false", "share_factor_from_anchor": "1", "admissible_close_usd": "28.05",
             "source_close_usd": "28.05"}
    return carry, mark, close


class BoundaryTests(unittest.TestCase):
    def test_exact_neighbor_and_equality_is_full(self):
        self.assertEqual(s.sell_limit_cents("29.15"), 2770)
        actual = s.boundary("28.05", 2770)
        self.assertEqual((actual["last_full_bp"], actual["first_not_full_bp"]), (124, 125))
        self.assertEqual(Fraction(actual["price_at_last_full"]), Fraction("27.70218"))
        self.assertEqual(Fraction(actual["price_at_first_not_full"]), Fraction("27.699375"))
        equal = s.boundary("100", 9500)
        self.assertEqual((equal["last_full_bp"], equal["first_not_full_bp"]), (500, 501))
        self.assertEqual(Fraction(equal["price_at_last_full"]), Fraction(95))

    def test_formula_covers_entire_integer_grid_without_rounding(self):
        for close, cents in (("100", 9500), ("28.05", 2770), ("10", 0), ("1", 101)):
            result = s.boundary(close, cents)
            for bp in range(10001):
                price = s.reduced_price(close, bp)
                actually_full = price > 0 and price >= Fraction(cents, 100)
                self.assertEqual(actually_full, bp <= result["last_full_bp"], (close, cents, bp))
        self.assertEqual(s.boundary("10", 0)["last_full_bp"], 9999)
        self.assertEqual(s.reduced_price("10", 10000), 0)

    def test_invalid_prices_and_basis_point_grid_stop(self):
        for value in ("", "0", "-1", "NaN", float("nan"), True):
            with self.subTest(value=value), self.assertRaises(s.Stop):
                s.sell_limit_cents(value)
        for bp in (-1, 10001, 1.0, True):
            with self.subTest(bp=bp), self.assertRaises(s.Stop):
                s.reduced_price("10", bp)
        with self.assertRaises(s.Stop):
            s.boundary("0", 0)


class AttemptTests(unittest.TestCase):
    def test_missing_and_unadmitted_stay_unknown(self):
        carry, mark, close = fixture()
        self.assertEqual(s.attempt(carry, None, close)["status"], "UNKNOWN")
        self.assertEqual(s.attempt(carry, mark, None)["status"], "UNKNOWN")
        mark.update(nominal_mark_admitted="0", admission="UNKNOWN", mark_usd="")
        result = s.attempt(carry, mark, close)
        self.assertEqual((result["status"], result["mark_status"], result["mark_usd"]), ("UNKNOWN", "UNKNOWN", ""))
        carry, mark, close = fixture()
        close.update(admissible="UNKNOWN", admissible_close_usd="", source_close_usd="28.05", cash_failure="true")
        result = s.attempt(carry, mark, close)
        self.assertEqual((result["status"], result["price_status"], result["price_usd"]), ("UNKNOWN", "UNKNOWN", ""))

    def test_invalid_keys_activity_date_and_price_are_not_promoted(self):
        carry, mark, close = fixture()
        for changed in (dict(carry, active="1"), dict(carry, first_close_date="2020-03-31")):
            with self.subTest(changed=changed), self.assertRaises(s.Stop):
                s.attempt(changed, mark, close)
        with self.assertRaises(s.Stop):
            s.attempt(carry, dict(mark, signal_at_utc="2020-04-01T23:00:00+00:00"), close)
        with self.assertRaises(s.Stop):
            s.attempt(carry, mark, dict(close, admissible_close_usd="0"))
        with self.assertRaises(s.Stop):
            s.attempt(carry, mark, dict(close, security_id="CUSIP.OTHER"))

    def test_missing_one_source_does_not_hide_contradiction_in_other(self):
        carry, mark, close = fixture()
        with self.assertRaises(s.Stop) as caught:
            s.attempt(carry, None, dict(close, admissible_close_usd="-1"))
        self.assertEqual((caught.exception.key["security_id"], caught.exception.action), ("CUSIP.TEST", "verify_price"))
        with self.assertRaises(s.Stop) as caught:
            s.attempt(carry, dict(mark, signal_at_utc="not-a-time"), None)
        self.assertEqual((caught.exception.key["signal"], caught.exception.action), ("2020-03-31", "verify_mark"))

    def test_repeat_can_prove_exit_but_unknown_is_not_failure(self):
        carry, mark, close = fixture()
        first = s.attempt(carry, mark, close)
        later = s.attempt(dict(carry, signal="2020-04-30", first_close_date="2020-05-01"),
                          dict(mark, signal="2020-04-30", next_session="2020-05-01", signal_at_utc="2020-04-30T23:00:00+00:00"),
                          dict(close, signal="2020-04-30", date="2020-05-01", source_close_usd="30.00", admissible_close_usd="30.00"))
        self.assertEqual(s.outcome([first], 125), "NO_EXIT_PROOF")
        self.assertEqual(s.outcome([first, later], 125), "CONDITIONAL_ZERO")
        self.assertEqual(s.outcome([first, {"status": "UNKNOWN"}], 125), "UNKNOWN")
        bounds = s._all_bounds([first, later, {"status": "UNKNOWN"}])
        self.assertEqual(bounds["all_binding_date"], "2020-05-01")
        self.assertEqual(bounds["at_first_not_proven"], "UNKNOWN")

    def test_same_day_or_future_sessions_are_not_attempts(self):
        rows = [dict(active="0", first_close_date="2020-04-07"),
                dict(active="0", first_close_date="2020-04-08"),
                dict(active="0", first_close_date="2020-04-09"),
                dict(active="1", first_close_date="2020-04-07")]
        self.assertEqual(s.before_event(rows, "2020-04-08"), rows[:1])

    def test_zero_and_invalid_synthetic_positions(self):
        self.assertEqual(s.residual(10, 10, 0), 0)
        self.assertEqual(s.residual(10, 9, 0), 1)
        self.assertEqual(s.residual(10, 10, 1), 1)
        self.assertIsNone(s.residual(None, None, 0))
        for values in ((1, 2, 0), (1, -1, 0), (True, 1, 0)):
            with self.subTest(values=values), self.assertRaises(s.Stop):
                s.residual(*values)
        cases = s.examples()
        self.assertEqual(len(cases), 4)
        self.assertTrue(all(x["scope"] == "TEST_ONLY" and x["authorization"] == "NOT_GRANTED" for x in cases))
        self.assertEqual(cases[-1]["modeled_residual"], "UNKNOWN")


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = s._read_sources(lambda name: (ROOT / name).read_bytes())
        cls.rows = s._calculate(cls.data)

    def test_real_event_counts_thresholds_and_resets(self):
        events = [row for row in self.rows if row["record_type"] == "EVENT"]
        attempts = [row for row in self.rows if row["record_type"] == "ATTEMPT"]
        self.assertEqual((len(events), len(attempts)), (14, 47))
        self.assertTrue(all(row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP"
                            and row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED" for row in self.rows))
        index = {(row["symbol"], row["event_date"]): row for row in events}
        self.assertEqual((index[("T", "2020-07-09")]["all_last_full_bp"], index[("T", "2020-07-09")]["all_first_not_proven_bp"]), (520, 521))
        self.assertEqual((index[("ETR", "2020-11-10")]["all_last_full_bp"], index[("ETR", "2020-11-10")]["all_first_not_proven_bp"]), (871, 872))
        earlier = index[("MRK", "2020-06-12")]
        self.assertEqual((earlier["reason"], earlier["exit_signal"]), ("ACTIVE_NO_PRIOR_EXIT", ""))
        for item in (("T", "2020-10-08"), ("MRK", "2020-12-14")):
            self.assertEqual(index[item]["reason"], "NEW_ACTIVITY_BREAKS_CARRY")
        self.assertTrue(all(row["attempt_date"] < row["event_date"] for row in attempts))

    def test_unknown_43_and_inactive_retries_from_zero_baseline(self):
        self.assertEqual(len(self.data[s.PRICES]), 43)
        t = [row for row in self.rows if row["record_type"] == "ATTEMPT" and row["symbol"] == "T"
             and row["event_date"] == "2020-07-09"]
        self.assertEqual([row["attempt_date"] for row in t], ["2020-04-01", "2020-05-01", "2020-06-01", "2020-07-01"])
        carry = {(row["signal"], row["security_id"]): row for row in self.data[s.CARRY]}
        self.assertEqual(carry[("2020-05-29", "CUSIP.00206R102")]["possible_before"], "0")
        self.assertEqual(t[2]["last_full_bp"], 520)

    def test_changed_source_and_duplicate_or_missing_key_stop(self):
        with self.assertRaises(s.Stop):
            s.build(lambda name: (ROOT / name).read_bytes() + (b" " if name == s.CARRY else b""))
        changed = dict(self.data)
        changed[s.CARRY] = self.data[s.CARRY] + [dict(self.data[s.CARRY][0])]
        with self.assertRaisesRegex(s.Stop, "duplicate key"):
            s._calculate(changed)
        changed[s.CARRY] = self.data[s.CARRY][1:]
        with self.assertRaisesRegex(s.Stop, "grid coverage"):
            s._calculate(changed)

    def test_tampered_reference_is_not_used_to_set_boundary(self):
        changed = dict(self.data)
        changed[s.EXITS] = copy.deepcopy(self.data[s.EXITS])
        changed[s.EXITS][0]["last_full_bp"] = "9999"
        with self.assertRaisesRegex(s.Stop, "reference differs"):
            s._calculate(changed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
