import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

from tools.s09 import m05_policy_year_scale as scale


class ScaleTests(unittest.TestCase):
    def test_full_surface_projections_match_active_calculation(self):
        random = np.random.default_rng(812)
        history = np.exp(np.cumsum(random.normal(size=(40, 4)) * .01, axis=0))
        law = history[7:] / history[:-7] - 1
        covariance = np.cov(law, rowvar=False, ddof=0) * 4
        names = tuple('abcd')
        config = {'block_sessions': 7, 'sessions_per_year': 28, 'evaluation_paths': 320}
        profile = {'var_confidence': .95, 'drawdown_limit': .25, 'drawdown_breach_budget': .05}
        stages = [
            {'active': {'weights': {'a': .12, 'd': .2}}, 'cash': {'weights': {}},
             'missing': {'weights': {'unknown': .05}}},
            {'other': {'weights': {'b': .15, 'c': .3}}, 'wider': {'weights': {'c': .12, 'd': .2}}},
        ]
        cache = scale.SharedGateDraws()
        for states in stages:
            args = names, history, law, covariance, states, profile, config, 4291
            assert cache.evaluate(*args) == scale.annual.development.active_independent_assess(*args)
        self.assertEqual(len(cache.samples), 1)

    def test_independent_series_define_one_reproducible_prefix(self):
        source = SimpleNamespace(block_starts=lambda width: np.arange(100))
        plan = {'path_counts': [59, 299], 'block_widths': [21, 63], 'independent_series_seeds': [81, 489]}
        draws = scale.commitments(plan, source, {'horizon': 252}, 21)
        self.assertEqual(len(draws), 299)
        self.assertEqual([task['series'] for task in draws[:4]], [0, 1, 0, 1])
        self.assertEqual([task['series_index'] for task in draws[:4]], [0, 0, 1, 1])
        self.assertEqual(sum(task['series'] == 0 for task in draws[:59]), 30)
        self.assertEqual(draws, scale.commitments(plan, source, {'horizon': 252}, 21))
        self.assertNotEqual(draws[0]['starts'], draws[1]['starts'])

    def test_checkpoint_requires_exact_experiment_identity(self):
        task = {'index': 0, 'starts': [2, 7, 8, 12]}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'path_0000.json.gz'
            path.write_bytes(scale.encode_archive(json.dumps({'task': task, 'experiment': 'frozen'}).encode()))
            self.assertEqual(scale.checkpoint(path, task, 'frozen')['task'], task)
            with self.assertRaisesRegex(ValueError, 'different frozen experiment'):
                scale.checkpoint(path, task, 'other')


if __name__ == '__main__':
    unittest.main()
