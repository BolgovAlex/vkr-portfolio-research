"""Вымышленные строки и публичная шкала сессий без частных блоков"""

import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r128 import feed
from r128.results.astra import run
from r128.results.astra.api import classify, NAMES
from r128.results.astra.measures import sample, tally


def example(*values, leaving=False) -> dict:
    versions = dict.fromkeys(NAMES)
    versions.update(zip(NAMES, values))
    return dict(eight=True, full=True, identified=True, leaving=leaving, versions=versions)


def proxy(value):
    return dict(value=value, label_end_date="2000-01-31",
                available_at_utc="2000-02-29T21:00:00+00:00", reason="OK")


class Classify(unittest.TestCase):
    def test_exact_contract_zeros_and_no_answer(self):
        rows = {"N": example(), "P": example(.1, .2), "Z": example(0, None, -0.0),
                "L": example(-.01, leaving=True)}
        rows["N"].update(eight=False, full=False, identified=False)
        before = deepcopy(rows)
        result = classify(rows)
        self.assertEqual(rows, before)
        self.assertEqual(result.keys(), rows.keys())
        self.assertEqual(result["N"], dict(eight=False, full=False, identified=False, leaving=False,
                                            sign=None, known=0, reason="NO_ANSWER"))
        self.assertEqual([result[t]["sign"] for t in rows], [None, 1, 0, -1])
        self.assertEqual([result[t]["known"] for t in rows], [0, 2, 2, 1])
        self.assertIs(result["L"]["leaving"], True)

    def test_no_vote_and_no_epsilon(self):
        for versions in ((0, 1e-20), (-1e-25, 0), (.1, .1, .1, -.02)):
            row = classify({"X": example(*versions)})["X"]
            self.assertIsNone(row["sign"])
            self.assertEqual(row["known"], len(versions))
            self.assertEqual(row["reason"], "DISAGREEMENT")

    def test_left_denominator_and_no_double_s02(self):
        rows = {"X": example(leaving=True), "Y": example(0), "Z": example(.3)}
        rows["X"]["versions"]["s02"] = .9
        self.assertEqual(classify(rows)["X"]["known"], 0)
        extra = {"X": proxy(-.3), "Y": proxy(.1)}
        original = deepcopy(extra)
        result = classify(rows, extra)
        self.assertEqual(extra, original)
        self.assertEqual(result["X"]["known"], 1)
        self.assertEqual(result["X"]["sign"], -1)
        self.assertIsNone(result["Y"]["sign"])
        self.assertEqual(result["Z"], classify(rows)["Z"])
        self.assertEqual(classify(rows, {"Y": {"value": None}}), classify(rows))
        self.assertEqual(classify(rows, {"X": None}), classify(rows))

    def test_one_sign_per_key_not_per_source(self):
        rows = {"X": example(*([.2]*6)), "Y": example(), "Z": example(0, -.2)}
        labels = classify(rows, {"X": proxy(.01)})
        self.assertEqual(labels["X"]["known"], 7)
        counts = tally(rows, labels)
        stats = sample(counts, "consensus", "full_id")
        self.assertEqual((stats.n, stats.positive, stats.missing, stats.conflict), (3, 1, 1, 1))
        self.assertEqual(sample(counts, "snapshot", "full_id").zero, 1)

    def test_invalid_key_or_value(self):
        rows = {"X": example()}
        for bad in ({"Y": proxy(.1)}, {"X": {}}, {"X": proxy(float("nan"))},
                    {"X": proxy(-1)}, {"X": proxy(True)}):
            with self.assertRaises(ValueError):
                classify(rows, bad)
        for v in (float("inf"), True, "0"):
            with self.assertRaises(ValueError):
                classify({"X": example(v)})
        invalid = example()
        invalid["versions"].pop("snapshot")
        with self.assertRaises(ValueError):
            classify({"X": invalid})
        with self.assertRaises(ValueError):
            classify({"X": dict(example(), eight=False)})


class ConditionalTime(unittest.TestCase):
    def at(self, record, cutoff: str | None = "2000-02-29T21:00:00Z", answer=None):
        rows = {"Z": example(answer, leaving=True)}
        return run.at_signal(rows, {"Z": record}, "2000-01-31", "2000-02-29", cutoff)["Z"]

    def test_inclusive_utc_and_no_second_subtraction(self):
        self.assertEqual(self.at(proxy(.01))["sign"], 1)
        self.assertEqual(self.at(proxy(0), "2000-02-29T16:00:00-05:00")["sign"], 0)
        self.assertEqual(self.at(proxy(-.01), answer=.2)["reason"], "DISAGREEMENT")

    def test_late_or_unknown_changes_only_new_answer(self):
        for row in (dict(proxy(.1), available_at_utc="2000-02-29T21:00:01Z"),
                    dict(proxy(.1), available_at_utc=None), dict(proxy(.1), label_end_date=None),
                    dict(proxy(.1), quarantine=["admission"]), dict(proxy(.1), quarantine=["label"])):
            self.assertEqual(self.at(row)["known"], 0)
            self.assertEqual(self.at(row, answer=-.1)["sign"], -1)
        self.assertIsNone(self.at(proxy(.1), cutoff=None)["sign"])

    def test_incorrect_anchor_and_absent_timezone(self):
        with self.assertRaises(ValueError):
            self.at(dict(proxy(.2), label_end_date="1999-12-31"))
        with self.assertRaises(ValueError):
            self.at(dict(proxy(.2), available_at_utc="2000-02-29T21:00:00"))
        with self.assertRaises(ValueError):
            run.at_signal({}, None, "2000-02-29", "2000-02-29", None)


def two_frames() -> tuple[dict, dict]:
    s, e = "1991-11-29", "1991-12-31"
    def base(d, ticker):
        return dict(day=d, ticker=ticker, observed=True, values=dict.fromkeys(feed.tape.FIELDS, 0))
    def fund(ticker):
        return dict(ticker=ticker, provider_ticker=ticker, security_id="CUSIP:X",
                    first_session="1990-11-30", count=253)
    first = dict(day=s, base=[base(s, "X"), base(s, "Y")], extra=[], early=[],
                 funds=[fund("X"), fund("Y")])
    history: list[dict] = [dict(ticker=k, start=s, end=e, start_seen=True, end_status=status,
                    estimates={v: dict(value=None, reason="MISS") for v in NAMES})
               for k, status in (("X", "OUTSIDE"), ("Y", "SEEN"))]
    history[1]["estimates"]["s03"] = dict(value=0, reason="OK")
    second = dict(day=e, start=s, base=[base(e, "Y"), base(e, "NEW")], history=history,
                  span=[d for d in feed.sessions(e) if d >= s])
    return first, second


class Integration(unittest.TestCase):
    def pair(self, frames):
        sessions, plans = run.calendar(feed.FIRST)
        pair = plans[0]["pairs"][:1]
        with patch.object(feed, "frames", return_value=iter(frames)) as read:
            (result,) = run.stream(pair, sessions, Path())
            read.assert_called_once_with("1991-12-31", Path(), include=("history", "funds", "early"),
                                         first="1991-11-29")
        return result

    def test_lost_right_side_and_disputed_key(self):
        _, _, rows = self.pair(two_frames())
        self.assertEqual(set(rows), {"X", "Y"})
        self.assertTrue(rows["X"]["leaving"])
        self.assertFalse(rows["X"]["identified"])
        self.assertTrue(rows["X"]["full"])
        self.assertIsNone(rows["X"]["sign"])
        self.assertFalse(rows["Y"]["identified"])
        self.assertEqual(rows["Y"]["sign"], 0)

    def test_repeated_key_and_missing_session(self):
        left, right = two_frames()
        right["span"].pop(2)
        with self.assertRaisesRegex(ValueError, "интервал"):
            self.pair((left, right))
        left, right = two_frames()
        right["history"].append(deepcopy(right["history"][0]))
        with self.assertRaisesRegex(ValueError, "history"):
            self.pair((left, right))

    def test_windows_end_before_signal(self):
        _, plans = run.calendar(feed.LAST)
        self.assertEqual(len(plans), 300)
        self.assertEqual(plans[0]["signal_first_session"], "1996-01-03")
        self.assertEqual(plans[0]["pairs"][0]["first_session"], "1990-11-30")
        unique = set()
        for w in plans:
            self.assertEqual(len(w["pairs"]), 60)
            self.assertLess(w["pairs"][-1]["end"], w["asof"])
            unique.update((r["start"], r["end"]) for r in w["pairs"])
        self.assertEqual(len(unique), 359)
        self.assertEqual(max(unique)[1], "2021-10-29")


if __name__ == "__main__":
    unittest.main()
