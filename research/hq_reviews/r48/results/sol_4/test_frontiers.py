"""Авторские проверки порога, граней и фиксированных заявок"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r48.results.sol_4.frontiers import CONDITIONS, analyze_frontiers, capped_cost, endpoint_costs
from research.hq_reviews.r48.results.sol_4.inputs import (ALLOCATE, BUYS, HEADROOM, KIT, SHOCKS, TICK_WITH_FEE, Experiment,
                                                          Shock, Sources, Stop, read_inputs)
from research.hq_reviews.r48.results.sol_4.run import load_allocator, scenario


class FrontierTests(unittest.TestCase):
    def test_strict_deficit_at_next_cent_and_capped_cost(self):
        shock = Shock('A', 50, 53, (1, 0, 0))
        room = (2 * TICK_WITH_FEE, 0, 0)
        rows = analyze_frontiers((shock,), {'PLAN': room})
        h, = [row for row in rows if row['condition'] == 'H']
        self.assertEqual((h['k_cents'], h['mask'], h['h_balance_micro']), (3, 1, -TICK_WITH_FEE))
        self.assertEqual(h['previous_best_margin_micro'], 0)
        self.assertEqual(capped_cost((shock,), 1, 10), (3 * TICK_WITH_FEE, 0, 0))
        self.assertFalse(any(row['condition'] in ('B', 'M', 'AT_LEAST_2', 'ALL_3') for row in rows))

    def test_pareto_frontier_matches_every_small_mask_and_cap(self):
        items = (Shock('A', 25, 29, (1, 2, 0)), Shock('B', 19, 21, (2, 0, 2)), Shock('C', 30, 34, (0, 1, 1)))
        room = (5 * TICK_WITH_FEE, 4 * TICK_WITH_FEE, 2 * TICK_WITH_FEE)
        rows = analyze_frontiers(items, {'PLAN': room})
        scores = {}

        for mask in range(8):
            for cap in range(5):
                h, b, m = [
                    sum(min(cap, item.gap_cents) * item.quantities[i] * TICK_WITH_FEE
                        for bit, item in enumerate(items) if mask & 1 << bit) - room[i]
                    for i in range(3)
                ]
                by_condition = (h, b, m, max(h, b, m), sorted([h, b, m])[1], min(h, b, m))
                for condition, margin in zip(CONDITIONS, by_condition, strict=True):
                    key = (condition, mask.bit_count(), cap)
                    scores[key] = max(scores.get(key, margin), margin)

        for condition in CONDITIONS:
            positive = {(count, cap) for (case, count, cap), score in scores.items() if case == condition and score > 0}
            expected = {(count, cap) for count, cap in positive
                        if not any(n <= count and k <= cap and (n, k) != (count, cap) for n, k in positive)}
            group = [row for row in rows if row['condition'] == condition]
            self.assertEqual({(row['changed_count'], row['k_cents']) for row in group}, expected)
            for row in group:
                key = condition, row['changed_count'], row['k_cents']
                self.assertEqual(row['margin_micro'], scores[key])
                self.assertEqual(row['previous_best_margin_micro'], scores[(*key[:2], key[-1] - 1)])

    def test_endpoint_mask_is_capped_mask_at_full_limits(self):
        items = (Shock('A', 100, 103, (3, 2, 1)), Shock('B', 40, 45, (2, 0, 2)))
        self.assertEqual(endpoint_costs(items), [capped_cost(items, mask, 5) for mask in range(4)])
        with self.assertRaises(Stop):
            capped_cost(items, 4, 5)

    def test_only_pre_reserve_sources_and_hq_function_are_read(self):
        read_bytes = Path.read_bytes
        accesses = []
        allowed = {KIT, SHOCKS, BUYS, HEADROOM, ALLOCATE}

        def trace(path):
            relative = str(path.relative_to(ROOT))
            self.assertIn(relative, allowed)
            accesses.append(relative)
            return read_bytes(path)

        with patch.object(Path, 'read_bytes', trace):
            inputs = Sources(ROOT)
            data = read_inputs(inputs)
            allocate = load_allocator(inputs)
        self.assertEqual(set(accesses), allowed)
        self.assertEqual(set(inputs.hashes), allowed)
        self.assertEqual(len(data.shocks), 14)
        self.assertTrue(callable(allocate))

    def test_scenario_passes_cash_and_fixed_demands_to_allocator(self):
        unit = TICK_WITH_FEE
        orders = {model: [('BUY-' + model, 1, 1)] for model in ('H', 'B', 'M')}
        data = Experiment((Shock('A', 50, 52, (1, 0, 0)),), orders, {'PLAN': (unit, 0, 0)}, (unit, unit, unit))
        allocate = load_allocator(Sources(ROOT))
        at = scenario(data, allocate, 'PLAN', 1, 1)['books']['H']
        after = scenario(data, allocate, 'PLAN', 1, 2)['books']['H']
        self.assertEqual((at['full_second_balance_micro'], at['full_second_status']), (0, 'FUNDED'))
        self.assertEqual((after['full_second_shortfall_micro'], after['full_second_status']), (unit, 'STOP'))
        self.assertEqual(at['rules']['FLOOR']['removed_shares'], 0)
        self.assertEqual(after['rules']['REMAINDER']['removed_shares'], 1)


if __name__ == '__main__':
    unittest.main()
