from itertools import combinations, product
import unittest

from research.completion.s01_boundary_evidence_gap.audit import minimum_gap


class BoundaryEvidenceGapTest(unittest.TestCase):
    def test_equal_issue_can_reuse_one_boundary_receipt(self):
        optimum, by_date = minimum_gap([{'A'}, {'A'}], ['first', 'inner', 'last'], {}, 1)
        self.assertEqual(optimum, 3)
        self.assertEqual(by_date, {'first': 1, 'inner': 1, 'last': 1})

    def test_separate_date_minima_can_conflict(self):
        optimum, _ = minimum_gap(
            [{'A', 'B'}, {'A', 'B'}], ['first', 'inner', 'last'],
            {'first': {'A'}, 'last': {'B'}}, 1,
        )
        self.assertEqual(optimum, 2)

    def test_matches_exhaustive_allocation(self):
        pools = [{'A', 'B', 'C'}, {'A', 'B', 'D'}, {'A', 'D', 'E'}, {'C', 'D', 'E'}]
        dates = ['d1', 'd2', 'd3', 'd4', 'd5']
        known = {'d1': {'A'}, 'd2': {'A', 'B'}, 'd3': {'D', 'Q'}, 'd5': {'C'}}
        width = 2
        exhaustive = []
        for choice in product(*(combinations(sorted(issues), width) for issues in pools)):
            sets = [set(selected) for selected in choice]
            candidates = [sets[0], *(l | r for l, r in zip(sets[:-1], sets[1:], strict=True)), sets[-1]]
            exhaustive.append(sum(len(candidates[i] - known.get(day, set())) for i, day in enumerate(dates)))
        optimum, by_date = minimum_gap(pools, dates, known, width)
        self.assertEqual(optimum, min(exhaustive))
        self.assertEqual(sum(by_date.values()), optimum)


if __name__ == '__main__':
    unittest.main()
