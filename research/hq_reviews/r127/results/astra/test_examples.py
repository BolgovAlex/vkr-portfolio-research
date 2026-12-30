"""Вымышленные строки и опубликованный календарь, без доступа к частным блокам"""

import sys
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r127 import feed
from r127.results.astra import run, stats
from r127.results.astra.api import examples


S, E = "1991-11-29", "1991-12-31"
SESSIONS = feed.sessions(S)
SPAN = [d for d in feed.sessions(E) if d >= S]
F = feed.tape.FIELDS


def base(day, ticker, observed=True):
    return dict(day=day, ticker=ticker, observed=observed, values=dict.fromkeys(F, 0))


def answer(value):
    return {"value": value, "reason": "OK" if value is not None else "MISSING"}


def history(ticker, status):
    return dict(ticker=ticker, start=S, end=E, start_seen=True, end_status=status,
                crossing=False, provider_left=None, provider_right=None,
                estimates={name: answer(None) for name in feed.NAMES})


def fund(ticker, key):
    return dict(ticker=ticker, security_id=key, provider_ticker=ticker,
                first_session=SESSIONS[-253], count=253)


def sample() -> tuple[dict, dict]:
    p: dict = dict(day=S, base=[base(S, "A"), base(S, "B"), base(S, "C")],
             extra=[], early=[], funds=[fund("A", "CUSIP:1"), fund("B", "CUSIP:2")])
    p["base"][1]["values"][F[-1]] = None
    c: dict = dict(day=E, start=S, span=SPAN.copy(),
             base=[base(E, "C", False), base(E, "A"), base(E, "NEW")],
             history=[history("B", "OUTSIDE"), history("A", "SEEN"), history("C", "NO_CLOSE")])
    c["history"][1]["estimates"]["snapshot"] = answer(0)
    return p, c


class Inputs(unittest.TestCase):
    def setUp(self):
        self.p, self.c = sample()

    def rows(self):
        return examples(self.p, self.c, SESSIONS)

    def test_exact_key_left_population_zero_and_no_mutation(self):
        expected = deepcopy((self.p, self.c))
        rows = self.rows()
        self.assertEqual(expected, (self.p, self.c))
        self.assertEqual(set(rows), {"A", "B", "C"})
        self.assertTrue(rows["A"]["full"] and rows["A"]["identified"])
        self.assertTrue(rows["B"]["eight"] and not rows["B"]["full"])
        self.assertTrue(rows["B"]["leaving"])
        self.assertFalse(rows["C"]["leaving"])
        self.assertFalse(rows["C"]["identified"])
        self.assertEqual(rows["A"]["versions"]["snapshot"], 0)
        self.assertIsNone(rows["B"]["versions"]["snapshot"])
        self.assertEqual(rows["B"]["reasons"]["snapshot"], "MISSING")
        self.assertEqual(set(rows["A"]["versions"]), set(feed.NAMES))

    def test_right_cannot_create_start_inputs(self):
        before = self.rows()["B"]
        self.c["funds"] = [fund("C", "CUSIP:3")]
        self.c["base"].append(base(E, "B"))
        self.c["history"][0]["end_status"] = "SEEN"
        self.c["history"][0]["estimates"]["s03"] = answer(0.01)
        after = self.rows()
        self.assertFalse(after["B"]["leaving"])
        self.assertFalse(after["C"]["identified"])
        for key in ("eight", "full", "identified", "fields"):
            self.assertEqual(before[key], after["B"][key])

    def test_shared_id_hits_only_dependents(self):
        self.p["funds"].append(fund("OTHER", "CUSIP:1"))
        result = self.rows()
        self.assertFalse(result["A"]["identified"])
        self.assertIn("SHARED_ID", result["A"]["key_reason"])
        self.assertTrue(result["B"]["identified"])
        self.assertEqual(result["A"]["versions"]["snapshot"], 0)

    def test_permno_does_not_create_fund_link(self):
        self.p["extra"].append(dict(day=S, ticker="C", id="001", source="verified",
                                     values=dict.fromkeys(F), ok64=True, ok253=True))
        result = self.rows()["C"]
        self.assertTrue(result["identified"])
        self.assertFalse(result["cusip_candidate"])

    def test_optional_seventh_keeps_all_six(self):
        prior = self.rows()
        self.c["history"][1]["estimates"]["s02"] = answer(-0.02)
        self.c["history"][0]["estimates"]["s02"] = answer(None)
        new = self.rows()
        self.assertNotIn("s02", new["C"]["versions"])
        self.assertIsNone(new["B"]["versions"]["s02"])
        self.assertEqual(new["A"]["versions"]["s02"], -0.02)
        for t in new:
            for name in feed.NAMES:
                self.assertEqual(new[t]["versions"][name], prior[t]["versions"][name])
        counts, reasons = stats.tally(new, (*feed.NAMES, "s02"))
        self.assertEqual(stats.signs(counts, "s02")["negative"], 1)
        self.assertEqual(stats.breakdown(counts, stats.ANY)["known"], 1)
        self.assertEqual(reasons["s02", "NOT_SUPPLIED", False], 1)

    def test_structural_errors_are_not_missing_answers(self):
        for part in ("base", "history"):
            p, c = sample()
            c[part].append(deepcopy(c[part][0]))
            with self.assertRaisesRegex(ValueError, part):
                examples(p, c, SESSIONS)
        self.c["history"].pop()
        with self.assertRaisesRegex(ValueError, "history"):
            self.rows()
        for key, bad in (("start", E), ("end", S), ("start_seen", False),
                         ("end_status", "SEEN"), ("estimates", {})):
            p, c = sample()
            c["history"][0][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                examples(p, c, SESSIONS)

    def test_bad_values_and_wrong_month(self):
        for value in (float("inf"), float("nan"), True, "0"):
            self.c["history"][1]["estimates"]["s02"] = answer(value)
            with self.assertRaisesRegex(ValueError, "s02"):
                self.rows()
        self.c["day"] = "1992-01-31"
        with self.assertRaisesRegex(ValueError, "месяц"):
            self.rows()

    def test_maturity_and_missing_session(self):
        with self.assertRaises(ValueError):
            examples(self.p, self.c, SESSIONS + [SPAN[1]])
        self.c["span"].pop(2)
        with patch.object(feed, "frames", return_value=iter((self.p, self.c))):
            with self.assertRaisesRegex(ValueError, "календарь"):
                run.lookup(feed.FIRST, S, "A", Path())

    def test_query_reads_exact_pair_and_keeps_raw_inputs(self):
        with patch.object(feed, "frames", return_value=iter((self.p, self.c))) as loader:
            row = run.lookup(feed.FIRST, S, "B", Path())
            loader.assert_called_once_with(E, Path(), first=S, include=("history", "funds", "early"))
        self.assertEqual(row["first_session"], "1990-11-30")
        self.assertEqual(row["feature_inputs"]["base"], self.p["base"][1])
        self.assertIsNone(row["versions"]["s03"])
        with patch.object(feed, "frames", return_value=iter((self.p, self.c))):
            with self.assertRaisesRegex(ValueError, "состав"):
                run.lookup(feed.FIRST, S, "NEW", Path())

    def test_exclude_signal_endpoint_and_block_late_versions(self):
        with patch.object(feed, "frames") as loader:
            with self.assertRaisesRegex(ValueError, "вне окна"):
                run.lookup(feed.FIRST, "1996-11-29", "A", Path())
            loader.assert_not_called()
        cutoff = datetime(1996, 12, 31, 21, tzinfo=timezone.utc)
        late = cutoff + timedelta(seconds=1)
        self.assertTrue(feed.available(cutoff, cutoff, cutoff))
        self.assertFalse(feed.available(cutoff, late, cutoff))
        self.assertFalse(feed.available(cutoff, cutoff, late))
        self.assertFalse(feed.available(cutoff, cutoff, None))
        with self.assertRaises(ValueError):
            feed.available(cutoff, cutoff, cutoff.replace(tzinfo=None))


class Statistics(unittest.TestCase):
    def test_calendar_all_300_windows(self):
        days, sessions = feed.dates(feed.LAST), feed.sessions(feed.LAST)
        starts, count = set(), 0
        for i, t in enumerate(days):
            if t < feed.FIRST:
                continue
            plan = run.schedule(t, days[:i+1], sessions[:sessions.index(t)+1])
            actual = [(p["start"], p["end"]) for p in plan["pairs"]]
            self.assertEqual(actual, list(zip(days[i-61:i-1], days[i-60:i], strict=True)))
            self.assertLess(actual[-1][1], t)
            starts.update(actual)
            count += 1
        self.assertEqual((len(starts), count), (359, 300))

    def test_denominators_and_zero(self):
        counts, _ = stats.tally(examples(*sample(), SESSIONS), feed.NAMES)
        b = stats.breakdown(counts, "snapshot")
        self.assertEqual((b["n"], b["known"], b["no_key"], b["no_answer"], b["missing_both"]),
                         (3, 1, 1, 2, 1))
        bounds = stats.signs(counts, "snapshot")
        self.assertEqual((bounds["lower"], bounds["upper"], bounds["zero"]), ("0", "2/3", 1))
        shift = stats.exit_bias(counts, "snapshot", "members")
        self.assertEqual(shift["gain_pp"], str(Fraction(100, 6)))
        self.assertEqual(stats.signs(counts, "snapshot", "LEAVING")["upper"], "1")
        self.assertIsNone(stats.signs(counts, "snapshot", "LEAVING", "full")["upper"])

    def test_sign_cross_table_and_sharp_endpoints(self):
        original = examples(*sample(), SESSIONS)["A"]
        rows = {}
        for i, (x, y) in enumerate(((0, 0), (0, 1), (-1, 1), (1, -1), (None, 0))):
            r = deepcopy(original)
            r["versions"].update(snapshot=x, s03=y)
            rows[i] = r
        before = stats.tally(rows, feed.NAMES)[0]
        cross = stats.comparison(before, "ALL", "members")
        self.assertEqual([cross[k] for k in ("common", "opposite", "only_one_zero", "zero_zero")],
                         [4, 2, 1, 1])
        for name, value in (("lower", 0), ("upper", 1)):
            rows[4]["versions"]["snapshot"] = value
            after = stats.tally(rows, feed.NAMES)[0]
            self.assertEqual(stats.signs(before, "snapshot")[name], stats.signs(after, "snapshot")["lower"])

    def test_ceiling_subtracts_lost_edges(self):
        p, c = sample()
        p["funds"].append(fund("C", "CUSIP:3"))
        c["history"][1]["estimates"]["snapshot"] = answer(None)
        bound = stats.s02_ceiling(stats.tally(examples(p, c, SESSIONS), feed.NAMES)[0])
        self.assertEqual((bound["no_answer_cusip"], bound["outside"], bound["missing_close"],
                          bound["max_new"], bound["min_still_missing"]), (3, 1, 1, 1, 2))

    def test_an_inner_month_matters_even_if_other_months_have_examples(self):
        rows = examples(*sample(), SESSIONS)
        count = stats.tally(rows, feed.NAMES)[0]
        months: list[dict] = [dict(start=i, end=i+1, counts=count.copy()) for i in range(60)]
        months[29]["counts"]["ALL", "full", "snapshot"] = 0
        plan = dict(asof=61, signal_first_session=1)
        months[0]["first_session"] = 0
        w = run._roll(plan, months)
        change = stats.loss(months, [w], "snapshot", "ALL", False)
        self.assertEqual((change["rows_lost"], change["starts_lost"], change["windows60_lost"]),
                         (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
