import unittest
from unittest.mock import patch

from api import _scan, episodes, feed, study


def _case(**levels):
    rows = {}
    for name in feed.BOOKS:
        prefix = levels.get(name, [0])
        rows[name] = [*prefix, *([max(prefix)] * (feed.MONTHS + 1 - len(prefix)))]
    return {"id": "STRICT", "months": feed.MONTHS, "net": rows}


class EpisodesTest(unittest.TestCase):
    def test_equal_level_closes_an_episode_and_open_length_stays_observed(self):
        counts, marks = _scan([4, 4, 3, 2, 4, 3, 2, 1])
        self.assertEqual(marks, [False, True, True, False, True, True, True])
        self.assertEqual(
            counts,
            {
                "below": 5, "closed_below": 2, "longest": 3, "open": 1, "episodes": 2,
                "closed": 1, "open_length": 3, "completed_longest": 2, "longest_recovery": 3,
                "at_least_12": 0,
            },
        )

    def test_twelve_observations_in_censored_and_completed_episodes(self):
        row = [2, *([1] * 12)]
        censored, _ = _scan(row)
        self.assertEqual(censored["at_least_12"], 1)
        self.assertEqual(censored["open_length"], 12)
        self.assertEqual(censored["completed_longest"], 0)
        self.assertEqual(censored["longest_recovery"], "UNKNOWN")
        self.assertIn("longest_recovery_reason", censored)
        closed, _ = _scan([*row, 2])
        self.assertEqual(closed["at_least_12"], 1)
        self.assertEqual(closed["open_length"], 0)
        self.assertEqual(closed["completed_longest"], 12)
        self.assertEqual(closed["longest_recovery"], 13)

    def test_flat_maximum_is_never_an_episode(self):
        counts, marks = _scan([0, 0, 1, 1, 2])
        self.assertFalse(any(marks))
        self.assertEqual(counts["episodes"], 0)
        self.assertEqual(counts["open"], 0)
        self.assertEqual(counts["longest_recovery"], "UNKNOWN")

    def test_joint_counts_compare_own_peaks(self):
        c = _case(B=[3, 2, 3, 1, 3], M=[2, 1, 1, 2, 2])
        result = episodes(c)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(set(result["pairs"]), set(feed.PAIRS))
        self.assertEqual(
            result["pairs"]["B-M"],
            {
                "left_only": 1, "right_only": 1, "both": 1, "neither": 267,
                "below_sign": 0, "longest_sign": -1, "r215_depth_sign": 1,
            },
        )
        self.assertEqual(c["net"]["B"][:5], [3, 2, 3, 1, 3])
        self.assertEqual(result["orders"]["below"], [["H", "E"], ["B", "M"]])
        self.assertIn("B-M", result["pairs"])

    def test_study_and_sanitized_input_failures(self):
        c = _case(H=[2, 1, 2])
        with patch.object(feed, "cases", return_value=[c]):
            result = study()
        self.assertEqual(set(result), {"cases", "summary", "panel"})
        self.assertEqual(set(result["cases"]), {"STRICT"})
        self.assertEqual(result["summary"]["below"], {"H": 1, "M": 0})
        self.assertEqual(len(result["panel"]["rows"]), 4)
        c["net"]["H"].pop()
        self.assertEqual(episodes(c)["status"], "STOP")
        del c["net"]["H"]
        missing = episodes(c)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(set(missing), {"status", "reason", "n"})


if __name__ == "__main__":
    unittest.main()
