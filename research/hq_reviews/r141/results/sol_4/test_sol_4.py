import sys
import unittest
from math import inf, nan, nextafter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r141.results.sol_4.api import clusters, month_counts
from r141.results.sol_4.run import check_main, pair_counts


def losses(*starts):
    """Вымышленные потери с заданными началами превышений"""
    return tuple(0.30 if i in starts else 0.25 for i in range(max(starts) + 1))


class ClustersTest(unittest.TestCase):
    def test_strict_threshold_and_unknown(self):
        zeros = dict(above=0, groups=0, disjoint=0, union_months=0, peak=0, longest=0)
        self.assertEqual(clusters(()), zeros)
        self.assertEqual(clusters((0.25, 0.24, -0.5)), zeros)
        self.assertEqual(clusters((0.25, nextafter(0.25, inf)))["above"], 1)
        for missing in (nan, inf, -inf):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "NONFINITE_LOSS"):
                clusters((0.25, missing))

    def test_neighboring_windows_reuse_eleven_months(self):
        self.assertEqual(clusters(losses(0, 1)), {
            "above": 2, "groups": 1, "disjoint": 1, "union_months": 13, "peak": 2, "longest": 2,
        })

    def test_distance_twelve_shares_no_month(self):
        self.assertEqual(clusters(losses(0, 12)), {
            "above": 2, "groups": 2, "disjoint": 2, "union_months": 24, "peak": 1, "longest": 1,
        })

    def test_chain_can_contain_two_disjoint_windows(self):
        self.assertEqual(clusters(losses(0, 11, 22, 33)), {
            "above": 4, "groups": 1, "disjoint": 2, "union_months": 45, "peak": 2, "longest": 4,
        })

    def test_pair_shared_months_without_shared_window_start(self):
        x, y = {0, 12}, {11}
        self.assertEqual(pair_counts(x, y, set(month_counts(x)), set(month_counts(y))), {
            "both_windows": 0, "candidate_only_windows": 2, "control_only_windows": 1,
            "union_windows": 3, "shared_months": 12, "union_months": 24, "union_groups": 1,
        })

    def test_prefix_check_rejects_wrong_packing(self):
        starts = {0, 11, 22}
        result = clusters(losses(*starts))
        check_main(starts, result, 34)
        with self.assertRaisesRegex(ValueError, "CLUSTER_CHECK"):
            check_main(starts, result | {"disjoint": 1}, 34)


if __name__ == "__main__":
    unittest.main()
