import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import bridge
from run import _extend, _observe, _threshold


START = "2020-12-31"
SESSION = "2021-01-04"
LATER = "2021-01-05"
END = "2021-01-29"
C1 = "CUSIP.TESTAA"
C2 = "CUSIP.TESTBB"
C3 = "CUSIP.TESTCC"
PRICE = 11.25


def frame(day, tickers, permno=(), cusip=()):
    return {
        "day": day,
        "base": [{"day": day, "ticker": name} for name in tickers],
        "extra": [{"day": day, "ticker": name, "id": key} for name, key in permno],
        "funds": [{"ticker": name, "security_id": key} for name, key in cusip],
    }


def assignment(identifier=C1, **changes):
    return {
        "anchor": START,
        "security_id": identifier,
        "date": SESSION,
        "kind": "entry",
        "quote": "conditional_nominal_vendor_close",
        "price": PRICE,
        "event": "no_recorded_event",
        **changes,
    }


def right(tickers, permno=(), cusip=(), nominal=()):
    return {
        **frame(END, tickers, permno, cusip),
        "start": START,
        "span": [START, SESSION, LATER, END],
        "nominal": list(nominal),
    }


class BridgeTest(unittest.TestCase):
    def test_same_keys_with_nominal_and_input_preservation(self):
        old = frame(START, ("AA",), (("AA", "001"),), (("AA", C1),))
        new = right(("AA",), (("AA", "001"),), (("AA", C1),), (assignment(),))
        originals = deepcopy((old, new))
        self.assertEqual(bridge(old, new), {"AA": {
            "permno": "001", "cusip": C1, "next_ticker": "AA", "state": "SAME",
            "price": PRICE, "reason": "SAME_KEY_SAME_TICKER",
            "matched_on": ["permno", "cusip"], "scheduled": True, "price_reason": "CONDITIONAL",
        }})
        self.assertEqual((old, new), originals)

    def test_same_name_with_different_key_namespaces_is_unknown(self):
        old = frame(START, ("AA",), (("AA", "001"),))
        new = right(("AA",), cusip=(("AA", C1),))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["reason"], row["next_ticker"]), ("UNKNOWN", "NO_COMMON_KEY", None))
        self.assertIsNone(row["cusip"])

    def test_renamed_by_same_key(self):
        old = frame(START, ("AA",), cusip=(("AA", C1),))
        new = right(("BB",), cusip=(("BB", C1),))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["next_ticker"], row["matched_on"]), ("RENAMED", "BB", ["cusip"]))
        counts, tracked = _observe({"AA": row}, {"BB"})
        self.assertEqual((counts["ticker_exits"], counts["confirmed"], counts["unconfirmed_exits"]), (1, 1, 0))
        self.assertEqual(tracked["cusip"], {C1})

    def test_exit_retains_preexisting_conditional_price(self):
        old = frame(START, ("AA", "BB"), cusip=(("AA", C1),))
        new = right((), nominal=(assignment(),))
        result = bridge(old, new)
        self.assertEqual(list(result), ["AA", "BB"])
        self.assertTrue(all(row["state"] == "OUTSIDE" for row in result.values()))
        self.assertEqual(result["AA"]["price"], PRICE)
        counts, tracked = _observe(result, set())
        self.assertEqual((counts["unconfirmed_exits"], counts["priced_outside"]), (2, 1))
        self.assertEqual(tracked["cusip_nominal"], set())

    def test_explicit_reuse_conflicts_even_with_a_shared_other_key(self):
        old = frame(START, ("AA",), (("AA", "001"),), (("AA", C1),))
        new = right(("AA",), (("AA", "001"),), (("AA", C2),), (assignment(),))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["reason"], row["next_ticker"]), ("CONFLICT", "REUSED_TICKER", None))
        self.assertEqual((row["cusip"], row["price"], row["matched_on"]), (C1, PRICE, []))

    def test_reused_name_is_conflict_even_if_old_key_has_a_different_target(self):
        old = frame(START, ("AA",), cusip=(("AA", C1),))
        new = right(("AA", "BB"), cusip=(("AA", C2), ("BB", C1)))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["reason"]), ("CONFLICT", "REUSED_TICKER"))

    def test_two_namespaces_cannot_supply_different_successors(self):
        old = frame(START, ("AA",), (("AA", "001"),), (("AA", C1),))
        new = right(("BB", "CC"), (("BB", "001"),), (("CC", C1),))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["reason"]), ("CONFLICT", "NAMESPACES_DISAGREE"))

    def test_other_known_key_of_renamed_candidate_must_agree(self):
        old = frame(START, ("AA",), (("AA", "001"),), (("AA", C1),))
        new = right(("BB",), (("BB", "001"),), (("BB", C2),))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["reason"]), ("CONFLICT", "TARGET_KEY_DISAGREES"))

    def test_many_to_one_conflict_is_local(self):
        old = frame(START, ("AA", "BB", "DD"), (("AA", "001"),), (("BB", C1), ("DD", C3)))
        new = right(("CC", "DD"), (("CC", "001"),), (("CC", C1), ("DD", C3)))
        result = bridge(old, new)
        for ticker in ("AA", "BB"):
            self.assertEqual(result[ticker]["reason"], "MULTIPLE_START_LABELS")
            self.assertIsNone(result[ticker]["next_ticker"])
        self.assertEqual(result["DD"]["state"], "SAME")

    def test_explicit_ambiguity_is_a_conflict(self):
        old = frame(START, ("AA",), (("AA", "001"),), (("AA", C1),))
        new = right(("AA",), (("AA", "001"),), (("AA", C1), ("AA", C2)))
        self.assertEqual(bridge(old, new)["AA"]["reason"], "AMBIGUOUS_CANDIDATE")

    def test_absence_of_entry_does_not_change_identity(self):
        old = frame(START, ("AA",), cusip=(("AA", C1),))
        new = right(("AA",), cusip=(("AA", C1),), nominal=(assignment(kind="path"), assignment(date=LATER)))
        row = bridge(old, new)["AA"]
        self.assertEqual((row["state"], row["next_ticker"]), ("SAME", "AA"))
        self.assertEqual((row["scheduled"], row["price_reason"], row["price"]), (False, "NO_ASSIGNMENT", None))

    def test_late_quote_is_irrelevant_to_first_session(self):
        old = frame(START, ("AA",), cusip=(("AA", C1),))
        new = right(("AA",), cusip=(("AA", C1),), nominal=(assignment(),))
        late = assignment(date=LATER, price=53)
        self.assertEqual(bridge(old, new), bridge(old, {**new, "nominal": [*new["nominal"], late]}))

    def test_missing_right_boundary_or_duplicate_raises(self):
        old = frame(START, ("AA",), cusip=(("AA", C1),))
        new = right(("AA",), cusip=(("AA", C1),), nominal=(assignment(),))
        for changed, expected in (
            ({**new, "span": [START, SESSION, LATER]}, "граница"),
            ({**new, "base": new["base"] * 2}, "повтор архивной метки"),
            ({**new, "nominal": new["nominal"] * 2}, "повтор строки назначения"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                bridge(old, changed)

    def test_arbitrary_module_name(self):
        spec = spec_from_file_location("r128_integration", Path(__file__).with_name("api.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        old, new = frame(START, ("AA",)), right(("AA",))
        self.assertEqual(module.bridge(old, new), bridge(old, new))


class ContinuityTest(unittest.TestCase):
    def test_rotating_top_eight_break_fixed_window(self):
        lengths = {}
        for step, keys in enumerate((set(range(8)), set(range(1, 9)), set(range(1, 9)), set(), set(range(8)))):
            lengths, common = _extend(lengths, keys)
            self.assertEqual(common, [1, 1, 2, 0, 1][step])

    def test_suffix_count_matches_direct_intersections(self):
        sets = (
            set(range(10)), set(range(9)), set(range(2, 12)), set(range(3, 13)),
            set(range(1, 11)), set(range(2, 10)), set(range(12)), set(range(6)),
        )
        lengths = {}
        for end, keys in enumerate(sets):
            lengths, tracked = _extend(lengths, keys)
            direct = max(
                (
                    end - start + 1
                    for start in range(end + 1)
                    if len(set.intersection(*sets[start:end + 1])) >= 8
                ),
                default=0,
            )
            self.assertEqual(tracked, direct)

    def test_identifiers_from_different_namespaces_are_not_added(self):
        months = [
            {"signal": START, "end": END, "year_boundary": True, "permno_continuous": 4, "cusip_continuous": 4},
            {"signal": END, "end": "2021-02-26", "year_boundary": False, "permno_continuous": 0, "cusip_continuous": 8},
        ]
        self.assertEqual(_threshold(months, ("permno_continuous", "cusip_continuous")), {
            "months": 1, "year_boundaries": 0, "first_signal": END, "last_end": "2021-02-26",
        })


if __name__ == "__main__":
    unittest.main()
