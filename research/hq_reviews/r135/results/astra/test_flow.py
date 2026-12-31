"""Две искусственные даты. Будущее закрытие не меняет прогноз и покупку"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135 import feed
from r135.results.astra import aggregate, run
from r135.results.astra.test_api import artificial


class Flow(unittest.TestCase):
    def simulate(self, close):
        dates = ("2019-05-31","2019-06-28")
        issued = []
        order: dict = dict(x=(.03, .04, .02, .02), c=(0.,)*4, e=0., turnover=.11, fee=.000033)

        def fake(root, predict):
            for day, end in zip(dates, ("2019-06-28", "2021-12-31"), strict=True):
                s = dict(artificial(), day=day)
                p = predict(s)
                scores = dict(p, reversal=np.arange(4), historical=np.arange(4), boost=np.zeros(4))
                moves = {k:feed.propose(order, v) for k,v in scores.items()}
                weights = {k:feed.allocation(order, m) for k,m in moves.items()}
                weights.update(keep=order["x"])
                issued.append(({k:tuple(v) for k,v in p.items()}, moves))
                yield dict(day=day, end=end, order=order, rank_ok=True, link_ok=False, ready=True,
                           scores=scores, moves=moves, weights=weights, actual=close,
                           lost=None, next_ready=None)

        rows = []
        with patch.object(feed, "DAYS", dates), patch.object(feed, "walk", fake):
            run.stream(None, rows, dict(fits_per_depth=0))
        return issued, rows

    def test_isolation_and_publication(self):
        fixed, rows = self.simulate((-.1,.02,.1,.05))
        changed, other = self.simulate((None,.02,.1,.05))
        self.assertEqual(fixed, changed)
        self.assertEqual(rows[0]["moves"], other[0]["moves"])
        self.assertTrue(rows[0]["complete"])
        self.assertFalse(other[0]["complete"])
        with patch.object(aggregate, "DRAWS", 40):
            tables = aggregate.tables(rows)
        self.assertTrue(all(r["lost_value_n"] == 0 for r in tables["decisions"]))
        with tempfile.TemporaryDirectory() as path:
            summary = dict(status="COMPLETE", scope=run.metrics.scopes(rows),
                           training=tables["training"], paired=tables["paired"],
                           decisions=tables["decisions"])
            run.publish(Path(path), summary, tables)
            result = json.loads((Path(path)/"summary.json").read_text())
            self.assertEqual(result["scope"]["signals"], 2)
