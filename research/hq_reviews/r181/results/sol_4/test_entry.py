"""Авторские проверки общего календаря целых входов R181"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r181 import feed
from r181.results.sol_4.api import entry, study


def _lots(*, missing=0, zero=0):
    return dict(
        targets=1 + missing + zero, positive=1, missing=missing, zero=zero,
        transferred=1, common_session="2019-04-01",
        priced_all=missing == 0, all_whole=missing == zero == 0,
        transfer_all=True, all_three=missing == zero == 0,
    )


def _row(day, **lots):
    return dict(day=day, after={book: {"lots": item} for book, item in lots.items()})


class TestEntry(unittest.TestCase):
    def test_book_successes_on_different_dates_do_not_intersect(self):
        positive, blocked = _lots(), _lots(zero=1)
        rows = [
            _row("2019-01-31", H=positive, B=blocked, M=blocked),
            _row("2019-02-28", H=blocked, B=positive, M=blocked),
            _row("2019-03-29", H=blocked, B=blocked, M=positive),
        ]
        self.assertTrue(all(any(r["after"][b]["lots"]["all_three"] for r in rows) for b in "HBM"))
        before = deepcopy(rows)
        reports = [entry(r, "HBM") for r in rows]
        self.assertTrue(all(r["covered"] and r["priced"] and r["transfer"] for r in reports))
        self.assertFalse(any(r["whole"] or r["passed"] for r in reports))
        self.assertEqual(rows, before)

    def test_missing_price_does_not_count_as_known_zero_or_whole(self):
        row = _row("2019-03-29", H=_lots(missing=1), B=_lots(), M=_lots())
        self.assertEqual(
            entry(row, "HBM"),
            dict(covered=True, priced=False, no_zero=True, whole=False, transfer=True, passed=False),
        )

    def test_censorship_at_right_edge_differs_from_outside_scope(self):
        rows = feed.cases()
        self.assertEqual(
            entry(rows[0], "HBME"),
            dict(covered=False, priced=None, no_zero=None, whole=None, transfer=None, passed=None),
        )
        final = entry(rows[-1], "HBME")
        self.assertTrue(final["covered"])
        self.assertFalse(final["transfer"])
        lots = [rows[-1]["after"][b]["lots"] for b in feed.BOOKS]
        self.assertTrue(all(x["censored"] > 0 and x["transfer_unknown"] == 0 for x in lots))

    def test_archive_counts_phases_and_closest_miss(self):
        result = study()
        self.assertEqual(
            [result[k] for k in ("calendar_signals", "nominal_signals", "nominal_slices", "passing_slices")],
            [300, 137, 548, 17],
        )
        self.assertEqual(result["prior_flat_slices"], 116)
        self.assertEqual([result["books"][b]["stages"]["passed"]["count"] for b in feed.BOOKS],
                         [2, 2, 2, 11])
        for group, priced, union in (("HBM", 12, 6), ("HBME", 11, 15)):
            row = result["groups"][group]
            self.assertEqual(row["denominator_signals"], 137)
            self.assertEqual([x["count"] for x in row["stages"].values()], [137, priced, 0, 0])
            self.assertEqual(row["union_passed"]["count"], union)
            self.assertEqual([x["count"] for x in row["without"].values()], [0, priced, 0])
            self.assertEqual(row["phase"]["first_dependent_dates"], ["2019-06-28"])
            self.assertEqual(list(row["phase"]["strict_in"].values()), [108, 6, 0, 0])
            self.assertEqual(list(row["phase"]["strict_out"].values()), [107, 6, 0, 0])
            closest = row["nearest_miss"]
            self.assertEqual((closest["day"], closest["zero_targets"]), ("2016-05-31", 6))
            self.assertEqual([x["zero"] for x in closest["books"].values()], [4, 0, 2, 0][:len(group)])
        self.assertEqual(result["lost_when_adding_e"]["priced"], ["2019-07-31"])


if __name__ == "__main__":
    unittest.main()
