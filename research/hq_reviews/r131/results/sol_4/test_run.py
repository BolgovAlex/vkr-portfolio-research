"""Авторские пробы порядка чтения и прямой связи следующего списка"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130 import feed as previous
from r130.results.sol_2.study import calendar
from r131 import feed
from r131.results.sol_4 import run
from r131.results.sol_4.hold import Holding


class RunTest(unittest.TestCase):
    def test_freezes_both_starts_before_prices_and_never_asks_for_2022(self):
        dates = ("2021-10-29", "2021-11-30", "2021-12-31")
        keys = tuple(f"TEST_{i}" for i in range(8))
        jobs = [
            {"day": day, "end": end, "ready": True, "keys": keys, "links": {}}
            for day, end in zip(dates[:-1], dates[1:], strict=True)
        ]
        visited = []

        def signals(root, *, first, through):
            self.assertEqual(first, through)
            visited.append(first)
            return iter(({
                "day": first,
                "members": {
                    key: {"permno": key, "cusip": key, "values": dict.fromkeys(previous.FIELDS, 1)}
                    for key in keys
                },
            },))

        def accounts(root, *, first, through):
            self.assertEqual(visited, list(dates[:-1]))
            self.assertEqual(first, through)
            self.assertIn(first, dates[1:])
            start = dates[dates.index(first) - 1]
            sessions = feed.sessions(first)
            return iter(({
                "start": start, "day": first, "span": sessions[sessions.index(start):],
                "nominal": [], "actions": [],
            },))

        with (
            patch.object(feed, "jobs", return_value=iter(jobs)),
            patch.object(feed, "signals", side_effect=signals),
            patch.object(feed, "accounts", side_effect=accounts) as opened,
        ):
            study = run.analyze(Path(), dates[0], dates[1])
        self.assertEqual([row["unpriced"] for row in study.sizes], [8, 8])
        self.assertEqual([call.kwargs["first"] for call in opened.call_args_list], list(dates[1:]))

    def test_next_list_requires_links_even_if_name_is_the_same(self):
        day, end = "2021-10-29", "2021-11-30"
        old = run.Plan({"day": day, "end": end}, {"members": {"A": {"cusip": "C"}}})
        for links, expected in (({"RENAMED": "A"}, 1), ({}, 0)):
            with self.subTest(links=links):
                new = run.Plan({"keys": ("A", "RENAMED"), "links": links}, None)
                study = run.Study(money=[{}])
                args = (["2021-12-01"], {}, {}, [])
                with (
                    patch.object(run, "holding_input", return_value=(args, "OK")),
                    patch.object(run, "assess_holding", return_value=Holding("UNCHANGED", "OK", old_value=Fraction(25))),
                ):
                    run._path_row(
                        study, old, new, {}, {}, calendar(feed.END),
                        {"quantities": {"A": 1}, "unpriced": 0},
                    )
                self.assertEqual(study.old[0]["unchanged_linked"], expected)
                self.assertEqual(study.old[0]["unchanged_unlinked"], 1 - expected)
                self.assertEqual(study.money[0]["old_common_known_sum"], 25)


if __name__ == "__main__":
    unittest.main()
