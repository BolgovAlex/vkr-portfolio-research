"""Авторские проверки потокового префикса и отдельных знаменателей"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

from audit import audit
from run import feed, queue_rows
from test_api import KEY, entry, path


class TinyFeed:
    FIRST = "1996-12-31"
    LAST = "2021-11-30"
    closes = ["2011-02-28", "2011-03-31", "2011-04-29"]
    sessions_all = ["2011-02-28", "2011-03-01", "2011-03-31", "2011-04-01", "2011-04-29"]

    def __init__(self):
        a, b = self.closes[:2]
        by_month = [[],
                    [entry("2011-03-01", anchor=a), path("2011-03-01", anchor=a),
                     path("2011-03-31", anchor=a, cash_failure=True)],
                    [path("2011-04-01", anchor=a, price=19),
                     entry("2011-04-01", anchor=b), path("2011-04-01", anchor=b),
                     path("2011-04-29", anchor=b, quote="invalid_or_missing_archive_bar", price=None)]]
        self.records = [dict(day=d, start=self.closes[i-1] if i else None, nominal=by_month[i])
                        for i, d in enumerate(self.closes)]

    def dates(self, asof):
        return [d for d in self.closes if d <= asof]

    def sessions(self, asof):
        return [d for d in self.sessions_all if d <= asof]

    def frames(self, asof, root, *, include):
        assert include == ("nominal",)
        return (row for row in self.records if row["day"] <= asof)


class AuditTests(unittest.TestCase):
    def test_rolling_archive_late_value_never_changes_previous_units(self):
        full = audit(TinyFeed(), Path("unused-synthetic"), "2011-04-29")
        prefix = audit(TinyFeed(), Path("unused-synthetic"), "2011-03-31")
        self.assertEqual(full["prefix_hash"], prefix["prefix_hash"])
        self.assertEqual((full["prefix_paths"], full["prefix_sessions"]), (1, 2))
        result = full["totals"]
        self.assertEqual((result["paths"], result["path_rows"], result["expected_sessions"]), (2, 5, 5))
        self.assertEqual((result["cash_and_quote_sessions"], result["paths_with_quote_refusal"],
                          result["new_refused_paths"]), (2, 1, 1))
        self.assertEqual(full["chronology"]["extra_refusal_dates"], 2)
        with_cash = next(row for row in queue_rows(full) if row["obstacle"] == "CASH")
        self.assertEqual((with_cash["paths"], with_cash["first_session"]), (1, "2011-03-31"))
        self.assertNotIn(KEY, str(queue_rows(full)))

    def test_historical_availability_requires_both_times_within_cutoff(self):
        cutoff = datetime(2011, 3, 31, 16, tzinfo=timezone.utc)
        before, after = cutoff - timedelta(minutes=1), cutoff + timedelta(minutes=1)
        self.assertTrue(feed.available(cutoff, before, cutoff))
        self.assertFalse(feed.available(cutoff, before, after))
        self.assertFalse(feed.available(cutoff, after, before))
        self.assertFalse(feed.available(cutoff, before, None))
