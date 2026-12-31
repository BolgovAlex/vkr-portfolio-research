"""Вымышленные метки и значения на допустимых календарных границах"""

import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r130 import feed
from r130.results.astra import api, run


VOL = "volatility_21_annualized"


def member(i, current=False) -> dict:
    row = dict(permno=str(i), cusip=None, reason="TEST")
    record: dict = dict.fromkeys(feed.FIELDS if current else feed.BFIELDS, 0)
    record[VOL] = 0.1
    if current:
        record["volatility_63_annualized"] = 0.1
        return dict(row, values=record)
    return dict(row, features=record, status="TEST", snapshot=0, early_s03=None, any_known=True)


def example(day=feed.FIRST, sizes=None) -> tuple[dict, tuple[dict, ...]]:
    signal = dict(day=day, members={"ZZB": member(2, True), "ZZA": member(1, True)})
    i = feed.MONTHS.index(day)
    dates = feed.MONTHS[i-61:i]
    history = []
    sizes = [1] * 60 if sizes is None else sizes
    for start, end, size in zip(dates[:-1], dates[1:], sizes, strict=True):
        rows = {f"XX{k}": member(k+100) for k in range(size)}
        history.append(dict(start=start, day=end, rows=rows))
    return signal, tuple(history)


class Support(unittest.TestCase):
    def test_calendar_edges_and_types(self):
        for day in (feed.FIRST, feed.LAST):
            signal, history = example(day)
            before = deepcopy((signal, history))
            got = api.support(signal, history, "BASE")
            self.assertEqual(got, dict(counts=(1,)*60, good=0, ready=False, current=("ZZA", "ZZB")))
            self.assertIs(got["ready"], False)
            self.assertTrue(all(type(x) is int for x in got["counts"]))
            self.assertEqual((signal, history), before)

    def test_shift_duplicate_start_and_missing_interval(self):
        signal, h = example()
        for bad in (example(feed.DAYS[1])[1], h[1:], h[1:2]+h[1:],
                    ({**h[0], "start": h[0]["day"]},)+h[1:],
                    h[:-1]+({**h[-1], "day": signal["day"]},)):
            with self.assertRaises(ValueError):
                api.support(signal, bad, "BASE")
        with self.assertRaises(ValueError):
            api.support({**signal, "day": feed.END}, h, "BASE")

    def test_59_60_and_35_36(self):
        signal, h = example(sizes=[60]*36+[59]*23+[0])
        good = api.support(signal, h, "BASE")
        self.assertIs(good["ready"], True)
        self.assertEqual(good["good"], 36)
        self.assertEqual(good["counts"], (60,)*36+(59,)*23+(0,))
        h[0]["rows"]["XX0"]["snapshot"] = None
        bad = api.support(signal, h, "BASE")
        self.assertEqual(bad["good"], 35)
        self.assertIs(bad["ready"], False)
        self.assertEqual(bad["counts"][0], 59)

    def test_history_does_not_depend_on_current_names(self):
        signal, h = example(sizes=[60]*60)
        got = api.support({**signal, "members": {}}, h, "BASE")
        self.assertEqual(got["current"], ())
        self.assertTrue(got["ready"])
        self.assertEqual(got["good"], 60)

    def test_sources_switch_at_end_and_zero(self):
        signal, h = example()
        self.assertEqual((h[37]["day"], h[38]["day"]), ("1995-01-31", "1995-02-28"))
        h[37]["rows"]["XX0"].update(snapshot=None, early_s03=0)
        h[38]["rows"]["XX0"].update(snapshot=None, early_s03=1)
        self.assertEqual(api.support(signal, h, "BASE")["counts"][37:39], (0, 0))
        self.assertEqual(api.support(signal, h, "EARLY")["counts"][37:39], (1, 0))
        self.assertEqual(api.support(signal, h, "ANY")["counts"][37:39], (1, 1))
        self.assertIsNone(h[38]["rows"]["XX0"]["snapshot"])

    def test_early_is_not_a_fallback_and_any_has_no_magnitude(self):
        signal, h = example()
        self.assertEqual(api.support(signal, h, "EARLY")["counts"], (0,)*38+(1,)*22)
        for pair in h:
            row = pair["rows"]["XX0"]
            del row["snapshot"], row["early_s03"]
        self.assertEqual(api.support(signal, h, "ANY")["counts"], (1,)*60)

    def test_current_requires_only_four_fields_and_one_key(self):
        signal, h = example()
        rows = signal["members"]
        rows["ZZB"].update(permno=None, cusip="TEST")
        rows["ZZB"]["values"]["rsi_14"] = None
        rows["ZZA"]["values"]["volatility_63_annualized"] = 0
        self.assertEqual(api.support(signal, h, "BASE")["current"], ("ZZA", "ZZB"))
        self.assertEqual(feed.select(signal, "V16"), ())
        rows["ZZA"]["values"][VOL] = 0
        rows["ZZB"].update(cusip=None)
        self.assertEqual(api.support(signal, h, "ANY")["current"], ())

    def test_local_loss_priority_and_finiteness(self):
        signal, h = example(sizes=[7]+[1]*59)
        rows = h[0]["rows"]
        rows["XX0"]["features"][VOL] = 0
        rows["XX1"]["features"][VOL] = -1
        rows["XX2"]["features"]["momentum_21"] = float("nan")
        rows["XX3"]["features"]["atr_14_pct"] = float("inf")
        rows["XX4"]["features"]["relative_volume_20"] = None
        rows["XX4"].update(permno=None, snapshot=None, any_known=False)
        rows["XX5"]["snapshot"] = None
        rows["XX6"]["features"][VOL] = 1e-300
        record = run.past_counts(h[0])
        self.assertEqual((record["no_key"], record["no_fields"], record["BASE_missing"],
                          record["BASE"]), (1, 4, 1, 1))
        self.assertEqual(api.support(signal, h, "BASE")["counts"], (1,)*60)

    def test_incompatible_keys(self):
        signal, h = example()
        with self.assertRaises(ValueError):
            api.support(signal, h, "UNDEFINED")
        h[0]["rows"]["XX0"]["any_known"] = 1
        with self.assertRaises(ValueError):
            api.support(signal, h, "ANY")
        del h[0]["rows"]["XX0"]["features"][VOL]
        with self.assertRaises(ValueError):
            api.support(signal, h, "BASE")

    def test_current_fixed_before_labels(self):
        signal, h = example()
        v16 = feed.select(signal, "V16")
        before = api.support(signal, h, "BASE")
        h[-1]["rows"]["XX0"].update(snapshot=None, any_known=False)
        after = api.support(signal, h, "BASE")
        self.assertNotEqual(before["counts"], after["counts"])
        self.assertEqual(before["current"], after["current"])
        self.assertEqual(v16, feed.select(signal, "V16"))
