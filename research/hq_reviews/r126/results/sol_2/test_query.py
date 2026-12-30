import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from query import FIELDS, decision, feed, final_state, snapshot
from study import cut_effect, holding_calendar
from test_api import synthetic_calendar


TICKER = "X-201212"
FIRST_SESSION = "1996-01-03"
ASOF = "1996-12-31"


def frame(day, ticker=TICKER, observed=True):
    return {
        "day": day,
        "base": [{"day": day, "ticker": ticker, "observed": observed, "values": dict.fromkeys(FIELDS, 0)}],
        "extra": [], "events": [], "early": [], "funds": [],
    }


def early(ticker=TICKER, **changes):
    return dict(
        dict(ticker=ticker, source="kibot", permno="PRIVATE-PERMNO", symbol="PRIVATE-SYMBOL",
             first_session=FIRST_SESSION, agrees=True, count=253), **changes,
    )


def fund(ticker=TICKER, **changes):
    return dict(
        dict(ticker=ticker, provider_ticker="PRIVATE-SYMBOL", security_id="PRIVATE-CUSIP",
             first_session=FIRST_SESSION, count=253), **changes,
    )


def extra(source, **changes):
    return dict(
        dict(day=ASOF, ticker=TICKER, source=source, id="PRIVATE-PERMNO", ok64=False, ok253=False,
             values=dict.fromkeys(FIELDS, 99999)), **changes,
    )


class SnapshotTests(unittest.TestCase):
    def test_zero_field_and_observed_are_independent(self):
        status = snapshot(frame(ASOF, observed=False), TICKER, FIRST_SESSION)
        self.assertEqual(status["membership"], "PRESENT")
        self.assertFalse(status["observed"])
        self.assertEqual(status["base_fields"], list(FIELDS))
        self.assertEqual(status["available_fields"], list(FIELDS))

    def test_fields_on_exact_date_and_distinct_candidate_versions(self):
        f = frame(ASOF)
        f["base"][0]["values"] = dict.fromkeys(FIELDS)
        f["extra"] = [extra("verified", ok253=True), extra("early")]
        f["early"] = [early(), early(source="yahoo", first_session="1996-01-04")]
        f["funds"] = [fund()]
        before = copy.deepcopy(f)
        status = snapshot(f, TICKER, FIRST_SESSION)
        self.assertEqual(status["base_fields"], [])
        self.assertEqual(status["available_fields"], list(FIELDS))
        self.assertEqual(status["early"]["status"], "OK")
        self.assertEqual(status["early"]["candidates"], [
            {"source": "kibot", "status": "OK", "reason": "OK"},
            {"source": "yahoo", "status": "UNKNOWN", "reason": "WRONG_START"},
        ])
        self.assertEqual(status["funds"]["status"], "OK")
        self.assertEqual(f, before)
        published = json.dumps(status)
        self.assertNotIn("PRIVATE-", published)
        self.assertNotIn("99999", published)

    def test_differing_id_and_failed_common_field_checks_leave_gaps(self):
        f = frame(ASOF)
        f["base"][0]["values"] = dict.fromkeys(FIELDS)
        f["extra"] = [extra("verified")]
        f["early"] = [early(agrees=False)]
        status = snapshot(f, TICKER, FIRST_SESSION)
        self.assertEqual(status["available_fields"], list(FIELDS[-3:-1]))
        self.assertEqual(status["early"]["candidates"][0]["reason"], "INCOMPLETE_OR_UNVERIFIED")
        f["extra"].append(extra("yahoo", id="OTHER-PERMNO"))
        blocked = snapshot(f, TICKER, FIRST_SESSION)
        self.assertEqual(blocked["available_fields"], [])
        self.assertEqual(blocked["early"]["candidates"][0]["reason"], "NO_DATED_MATCH")

    def test_fund_exact_ticker_and_unique_key_are_required(self):
        f = frame(ASOF)
        f["funds"] = [fund("OTHER", provider_ticker=TICKER)]
        self.assertEqual(snapshot(f, TICKER, FIRST_SESSION)["funds"]["reason"], "NO_EXACT_TICKER")
        f["funds"].append(fund())
        self.assertEqual(snapshot(f, TICKER, FIRST_SESSION)["funds"]["reason"], "AMBIGUOUS_SECURITY")
        f["funds"] = [fund(first_session="1996-01-04")]
        self.assertEqual(snapshot(f, TICKER, FIRST_SESSION)["funds"]["reason"], "WRONG_START")

    def test_outside_is_not_filled_by_current_or_fund_data(self):
        f = frame(ASOF, "X")
        f["funds"] = [fund()]
        f["early"] = [early()]
        status = snapshot(f, TICKER, FIRST_SESSION)
        self.assertEqual(status["membership"], "OUTSIDE")
        self.assertIsNone(status["observed"])
        self.assertEqual(status["available_fields"], [])
        self.assertEqual(status["funds"]["reason"], "OUTSIDE")

    def test_future_event_is_rejected(self):
        f = frame(ASOF)
        f["events"] = [{"day": "1997-01-02", "ticker": TICKER, "kind": "TEST", "state": "PENDING"}]
        with self.assertRaisesRegex(ValueError, "позже закрытия"):
            snapshot(f, TICKER, FIRST_SESSION)


class RequestTests(unittest.TestCase):
    def test_isolated_cli_imports_before_accessing_data(self):
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("query.py")), "--help"]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertIn("{decision,state}", result.stdout)

    def test_first_signal_repeats_with_no_future_frames(self):
        days, sessions = synthetic_calendar()
        asof = days[-2]
        prefix_days = days[:-1]
        prefix_sessions = [day for day in sessions if day <= asof]
        future = frame(days[-1], "WRONG")
        prefix = {day: frame(day) for day in prefix_days}
        prefix[prefix_days[-2]] = frame(prefix_days[-2], observed=False)
        prefix[asof] = frame(asof, "X")

        def load(table):
            def frames(bound, root, *, include, first):
                self.assertEqual(bound, asof)
                self.assertEqual(include, ("early", "funds"))
                self.assertEqual(first, prefix_days[-62])
                return (table[day] for day in list(table) if first <= day <= bound)
            return frames

        with (
            patch.object(feed, "dates", return_value=prefix_days),
            patch.object(feed, "sessions", return_value=prefix_sessions),
            patch.object(feed, "frames", side_effect=load(prefix | {future["day"]: future})),
        ):
            full = decision(asof, Path("TEST"), TICKER)
        with (
            patch.object(feed, "dates", return_value=prefix_days),
            patch.object(feed, "sessions", return_value=prefix_sessions),
            patch.object(feed, "frames", side_effect=load(prefix)),
        ):
            isolated = decision(asof, Path("TEST"), TICKER)
        self.assertEqual(full, isolated)
        self.assertEqual(isolated["signal_transition"], "EXITED")
        self.assertEqual(isolated["pairs"][-1]["end_membership"], "PRESENT")
        self.assertFalse(isolated["pairs"][-1]["end_observed"])
        self.assertTrue(all(pair["end"] < asof for pair in isolated["pairs"]))

    def test_december_rejected_as_decision_and_read_as_explicit_state(self):
        with patch.object(feed, "frames") as source:
            with self.assertRaisesRegex(ValueError, "вне 300"):
                decision(feed.END, Path("TEST"), TICKER)
            source.assert_not_called()
        days = [feed.LAST, feed.END]
        sessions = [feed.LAST, "2021-12-01", feed.END]
        with (
            patch.object(feed, "dates", return_value=days),
            patch.object(feed, "sessions", return_value=sessions),
            patch.object(feed, "frames", return_value=iter([frame(feed.LAST), frame(feed.END)])) as source,
        ):
            result = final_state(feed.END, Path("TEST"), TICKER)
            source.assert_called_once_with(feed.END, Path("TEST"), include=("early", "funds"), first=feed.LAST)
        self.assertEqual(result["mode"], "EVALUATION_ONLY")
        self.assertEqual(result["account_valuation"], "STOP")
        self.assertEqual(result["sessions_after_last_signal"], 2)


class HoldingTests(unittest.TestCase):
    def test_boundary_pairs_never_recount_the_opening_close(self):
        sessions = ["1996-12-31", "1997-01-02", "1997-12-31", "1998-01-02", "1998-12-31"]
        years, boundaries = holding_calendar(sessions, sessions[0], sessions[-1])
        self.assertEqual([row["sessions"] for row in years], [2, 2])
        self.assertEqual(boundaries[0]["last_session"], sessions[2])
        self.assertEqual(boundaries[0]["next_session"], sessions[3])
        self.assertEqual((boundaries[0]["missed"], boundaries[0]["duplicated"]), (0, 0))
        with self.assertRaisesRegex(ValueError, "Дублирование"):
            holding_calendar([sessions[0], *sessions], sessions[0], sessions[-1])

    def test_cutoff_keeps_pair_separate_from_prehistory(self):
        results = cut_effect([{
            "asof": "1997-05-30", "signal_first_session": "1996-06-03",
            "pairs": [
                {"start": "1996-12-31", "end": "1997-01-31", "first_session": "1996-01-03"},
                {"start": "1997-01-31", "end": "1997-02-28", "first_session": "1996-02-01"},
            ],
        }], "1997-01-01")
        self.assertEqual(results, [{
            "asof": "1997-05-30", "pairs_retained": 1, "pairs_with_253_retained": 0,
            "signal_calendar_retained": True, "signal_253_retained": False,
        }])
