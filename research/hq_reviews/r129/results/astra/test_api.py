"""Вымышленные срезы и пороги опыта R129"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r129 import feed
from r129.results.astra import api

VOLUME, RANGE, ATR = feed.FIELDS[-3:]


def example(n=55, day=feed.DAYS[1]) -> dict:
    members = {}
    for i in range(n):
        values = {k: 0.0 for k in feed.FIELDS}
        values[VOLUME] = float(i)
        members[f"ZZ{i:04}"] = dict(permno=str(i), cusip=None, status="OK", reason="TEST",
                                    observed=False, values=values, sources={})
    return dict(day=day, members=members)


def history(n=100) -> dict:
    state = api.initial()
    state["last"] = feed.FIRST
    for row in state["errors"].values():
        row.update(n=n, group=Fraction(1, 3), overall=Fraction(1, 3))
    return state


def mask(day, ticker, field):
    return int(sha256(f"{day}|{ticker}|{field}".encode()).hexdigest()[:2], 16) < 51


class Interface(unittest.TestCase):
    def test_initial_and_last(self):
        for day in (feed.FIRST, feed.LAST):
            signal = example(day=day)
            members = signal["members"]
            members["ZZ0000"]["values"][VOLUME] = None
            before = deepcopy(signal)
            result, state = api.step(signal, api.initial())
            self.assertEqual(list(members), list(result))
            self.assertEqual(state["last"], day)
            self.assertEqual(set(result["ZZ0000"]), {"values", "filled", "ready", "reason"})
            self.assertFalse(result["ZZ0000"]["ready"])
            self.assertTrue(result["ZZ0001"]["ready"])
            self.assertIn("SHORT_HISTORY", result["ZZ0000"]["reason"])
            result["ZZ0001"]["values"][ATR] = 2
            self.assertEqual(before, signal)

    def test_absence_conflict_and_zero(self):
        signal = example()
        rows = signal["members"]
        rows["ZZ0000"].update(permno=None, reason="CONFLICT", status="UNKNOWN")
        rows["ZZ0001"]["values"][feed.FIELDS[4]] = None
        rows["ZZ0002"].update(permno=None, cusip="TEST", reason="OTHER_KEY_CONFLICT")
        rows["ZZ0003"]["values"][VOLUME] = 0.0
        result, _ = api.step(signal, history())
        self.assertEqual(result["ZZ0000"]["reason"], "NO_KEY")
        self.assertEqual(result["ZZ0001"]["reason"], "MISSING_CORE")
        self.assertFalse(any(result[k]["ready"] for k in ["ZZ0000", "ZZ0001"]))
        self.assertTrue(result["ZZ0002"]["ready"])
        self.assertEqual(result["ZZ0003"]["values"][VOLUME], 0)
        self.assertEqual(result["ZZ0003"]["filled"], [])

    def test_ten_donors_including_masked_and_ties(self):
        signal, state = example(), history()
        signal["members"]["ZZ0000"]["values"][VOLUME] = None
        before = deepcopy((signal, state))
        result, nxt = api.step(signal, state)
        self.assertEqual((signal, state), before)
        self.assertTrue(any(mask(signal["day"], f"ZZ{i:04}", VOLUME) for i in range(1, 11)))
        self.assertEqual(result["ZZ0000"]["values"][VOLUME], 5.5)
        self.assertEqual(result["ZZ0000"]["filled"], [VOLUME])
        self.assertTrue(result["ZZ0000"]["ready"])
        signal["members"] = dict(reversed(list(signal["members"].items())))
        self.assertEqual((result, nxt), api.step(signal, state))

    def test_nine_donors_are_not_enough(self):
        signal = example(50)
        signal["members"]["ZZ0000"]["values"][VOLUME] = None
        result, _ = api.step(signal, history())
        self.assertIn("FEW_DONORS", result["ZZ0000"]["reason"])
        self.assertIsNone(result["ZZ0000"]["values"][VOLUME])
        self.assertFalse(result["ZZ0000"]["ready"])

    def test_volatility_priority_odd_group_and_nonmultiple(self):
        signal = example(56)
        signal["members"]["ZZ0055"]["values"][api.VOL] = -1
        signal["members"]["ZZ0055"]["values"][VOLUME] = None
        result, _ = api.step(signal, history())
        # Ранги 0..11 относятся к первой группе, доноры имеют значения 0..10
        self.assertEqual(result["ZZ0055"]["values"][VOLUME], 5)

    def test_field_specific_and_partial(self):
        signal, state = example(), history()
        signal["members"]["ZZ0000"]["values"].update({VOLUME: None, ATR: None})
        state["errors"][VOLUME]["group"] += Fraction(1, 10**20)
        result, _ = api.step(signal, state)
        row = result["ZZ0000"]
        self.assertFalse(row["ready"])
        self.assertEqual(row["filled"], [ATR])
        self.assertEqual(row["values"][ATR], 0)
        self.assertIn("HIGH_ERROR", row["reason"])

    def test_incompatible_inputs(self):
        signal = example()
        for bad in (feed.FIRST, feed.END, "not-a-date"):
            with self.assertRaises(ValueError):
                api.step({**signal, "day": bad}, history())
        with self.assertRaises(ValueError):
            api.step(signal, api.step(signal, history())[1])
        for bad_value in (float("nan"), True, "0"):
            bad_signal = deepcopy(signal)
            bad_signal["members"]["ZZ0000"]["values"][VOLUME] = bad_value
            with self.assertRaises(ValueError):
                api.step(bad_signal, history())
        del signal["members"]["ZZ0000"]["values"][ATR]
        with self.assertRaises(ValueError):
            api.step(signal, history())
        with self.assertRaises(ValueError):
            api.step({"day": feed.FIRST, "members": {"": {}}}, api.initial())

    def test_empty_core(self):
        signal = example(2)
        for row in signal["members"].values():
            row["permno"] = None
        result, state = api.step(signal, history())
        self.assertFalse(any(r["ready"] for r in result.values()))
        self.assertEqual(state["errors"], history()["errors"])


class Timing(unittest.TestCase):
    def test_threshold_uses_only_previous_signals(self):
        signal = example(500)
        for row in signal["members"].values():
            row["values"][VOLUME] = 1
        signal["members"]["ZZ0000"]["values"][VOLUME] = None
        result, state = api.step(signal, history(99))
        self.assertFalse(result["ZZ0000"]["ready"])
        self.assertGreater(state["errors"][VOLUME]["n"], 100)
        following, _ = api.step({**signal, "day": feed.DAYS[2]}, state)
        self.assertTrue(following["ZZ0000"]["ready"])

    def test_same_day_disappointment_does_not_veto_fill(self):
        signal = example(500)
        for i, (k, row) in enumerate(signal["members"].items()):
            row["values"][VOLUME] = 10 if i < 100 and not mask(signal["day"], k, VOLUME) else 0
        signal["members"]["ZZ0000"]["values"][VOLUME] = None
        result, state = api.step(signal, history())
        self.assertEqual(result["ZZ0000"]["values"][VOLUME], 10)
        self.assertGreater(state["errors"][VOLUME]["group"], state["errors"][VOLUME]["overall"])
        following, _ = api.step({**signal, "day": feed.DAYS[2]}, state)
        self.assertFalse(following["ZZ0000"]["ready"])

    def test_future_masks_do_not_change_first(self):
        first, last = example(200, feed.FIRST), example(200, feed.LAST)
        before = api.step(first, api.initial())
        saved = deepcopy(before)
        _, old_end = api.step(last, before[1])
        with patch.object(api, "_hidden", lambda d, k, f: False if d == feed.LAST else mask(d, k, f)):
            first_again = api.step(first, api.initial())
            _, other_end = api.step(last, first_again[1])
        self.assertNotEqual(old_end, other_end)
        self.assertEqual(saved, before)
        self.assertEqual(first_again, before)

    def test_simultaneous_mask_and_same_errors(self):
        signal = example(500)
        count = 0
        sum_local = sum_global = 0
        for i, (k, row) in enumerate(signal["members"].items()):
            x = i // 100
            if mask(signal["day"], k, VOLUME):
                x = 25
                count += 1
                sum_local += 25 - i // 100
                sum_global += 25 - 2
            row["values"][VOLUME] = x
        _, state = api.step(signal, api.initial())
        self.assertEqual(state["errors"][VOLUME], dict(n=count, group=sum_local, overall=sum_global))

    def test_hidden_not_paired_with_small_group(self):
        signal = example(50)
        _, state, obs = api.inspect_step(signal, history())
        self.assertGreater(obs[VOLUME]["hidden"], 0)
        self.assertEqual(obs[VOLUME]["n"], 0)
        self.assertEqual(state["errors"], history()["errors"])
