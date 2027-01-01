from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r181 import feed
from r181.results.sol_1.api import allocation, study


def signal(size, counts, flat=""):
    return {
        "size": size,
        "books": {
            b: {"positive": n, "prior": "FLAT" if b in flat else "STRICT"}
            for b, n in zip(feed.BOOKS, counts, strict=True)
        },
    }


class TestAllocation(unittest.TestCase):
    def test_full_basket_controls_union_and_one_smaller_book_controls_intersection(self):
        s = signal(8, (8, 5, 8, 8), flat="E")
        with patch.object(feed, "cases", side_effect=AssertionError("Исходы закрыты")):
            hbm = allocation(s, "HBM")
            hbme = allocation(s, "HBME")
        self.assertTrue(hbm["all_strict"])
        self.assertFalse(hbme["all_strict"])
        for report, total in ((hbm, 21), (hbme, 29)):
            self.assertTrue(report["all_active"])
            self.assertEqual(report["total"], total)
            self.assertEqual(report["intersection"], [5, 5])
            self.assertEqual(report["union"], [8, 8])

    def test_equal_counts_allow_zero_common_issues(self):
        s = signal(8, (4, 4, 4, 4))
        first = set(range(4))
        second = set(range(4, 8))
        for group in feed.GROUPS:
            a = allocation(s, group)
            self.assertEqual(a["spread"], 0)
            separated = [first, second, *([first] * (len(group) - 2))]
            nested = [first] * len(group)
            self.assertEqual(a["intersection"], [len(set.intersection(*separated)), 4])
            self.assertEqual(a["union"], [len(set.union(*nested)), len(set.union(*separated))])
        cash = allocation(signal(0, (0, 0, 0, 0)), "HBME")
        self.assertEqual(cash["intersection"], [0, 0])
        self.assertEqual(cash["union"], [0, 0])
        self.assertFalse(cash["all_active"])
        with self.assertRaises(ValueError):
            allocation(signal(3, (4, 0, 0, 0)), "HBM")

    def test_published_denominators_and_phase_boundary(self):
        result = study()
        self.assertEqual(len(result["rows"]), 300)
        for g in feed.GROUPS:
            scopes = result["groups"][g]
            active = scopes["active"]["overall"]
            self.assertEqual(active["calendar"]["count"], 235)
            self.assertEqual(active["intersection_guaranteed"], 221)
            self.assertEqual(active["intersection_zero_possible"], 14)
            nominal = scopes["nominal"]["overall"]
            self.assertEqual(nominal["calendar"]["count"], 137)
            self.assertEqual(nominal["intersection_guaranteed"], 132)
            self.assertEqual((nominal["strict_in"], nominal["strict_out"]), (108, 107))
            self.assertEqual(nominal["first_dependent"], 1)
            self.assertEqual(scopes["nominal"]["FLAT"]["calendar"]["count"], 29)
        hbm = result["groups"]["HBM"]["nominal"]["overall"]
        hbme = result["groups"]["HBME"]["nominal"]["overall"]
        self.assertEqual(hbm["sum_union_bounds"], [1966, 2192])
        self.assertEqual(hbme["sum_union_bounds"], [2192, 2192])
        self.assertEqual(hbm["widest_union"]["day"], "2019-08-30")
