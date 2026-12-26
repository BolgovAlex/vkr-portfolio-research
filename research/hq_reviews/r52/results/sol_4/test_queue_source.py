"""Авторские проверки порядка без конечных котировок"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r52.results.sol_4.inputs import FORMS, KEYS, KIT, POSITIONS, SCOPE, Sources
from research.hq_reviews.r52.results.sol_4.queue_source import QUEUES, freeze_queues, position_metrics, queue_rows


def make_rows(sid, anchor, quantities):
    return [dict(security_id=sid, symbol=sid, model=m, close_0203_cents=str(anchor), before=str(q), change=str(n),
                 after=str(q+n), scope=SCOPE) for m, (q,n) in zip(('H','B','M'),quantities, strict=True)]


class QueueTests(unittest.TestCase):
    def test_priority_uses_maxima_and_ascii_ties(self):
        rows = (make_rows('A', 100, [(4, -2), (3, 0), (1, 0)])
                + make_rows('B', 100, [(5, 0), (5, 2), (5, 1)])
                + make_rows('C', 200, [(1, 0), (1, 0), (1, 0)]))
        result = queue_rows(position_metrics(list(reversed(rows))))
        orders = {q:[r['key'] for r in result if r['queue'] == q] for q in QUEUES}
        self.assertEqual(orders['TURNOVER'], ['P:A','P:B','P:C'])
        self.assertEqual(orders['POSITION'], ['P:B','P:A','P:C'])
        self.assertEqual(orders['POSITION_DIFF'], ['P:A','P:B','P:C'])
        self.assertEqual(position_metrics(rows)['P:B']['TURNOVER'], 2_000_000)

    def test_initial_freeze_does_not_open_marks_or_forms(self):
        opened = []
        pinned = Sources.pinned

        def trace(sources, rel):
            opened.append(rel)
            self.assertNotIn(rel, (KEYS, FORMS))
            return pinned(sources, rel)

        with tempfile.TemporaryDirectory() as work, patch.object(Sources, 'pinned', trace):
            metrics, queues = freeze_queues(Sources(ROOT), Path(work))
        self.assertEqual(opened, [KIT, POSITIONS])
        self.assertEqual(len(metrics), 22)
        self.assertTrue(all(set(q) == set(metrics) for q in queues.values()))


if __name__ == '__main__':
    unittest.main()
