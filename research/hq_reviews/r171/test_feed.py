"""Опасные края на вымышленных потерях и состояниях счета"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r171 import feed, prepare


class Rules(unittest.TestCase):
    def test_tail(self):
        # В первом законе малая вероятность большой потери
        a = (160,) + (0,) * 79
        b = (40,) * 80
        self.assertTrue(feed.intersect((a, a), 40))
        self.assertTrue(feed.intersect((b, b), 40))
        self.assertFalse(feed.intersect((a, b), 50))
        for n in (1, 19, 20, 21, 40, 47, 80):
            x = tuple((17 * i + 5) % 81 - 20 for i in range(n))
            y = tuple((31 * i + 3) % 67 - 15 for i in range(n))
            r = feed.previous.previous.risks(x, y)[0]["ROBUST"]
            for t in (int(r) - 1, int(r), int(r) + 1):
                self.assertEqual(feed.intersect((x, y), t), r <= t)

    def test_route(self):
        b = feed.previous.frame((Q(0), Q(0)), Q(".9"), (Q(".08"), Q(".06")))
        b.update(chosen=b["prop"], status="PROP")
        paths = {k: ((Q(-1), Q(1)),) * 20 for k in feed.LAWS}
        for leg in range(2):
            s = feed.Stage(b, paths, leg)
            for mask in range(4):
                step = feed.previous.partial(b, s.purchases(mask))
                ref = feed.previous.risk(paths, step["y"]) + step["fee"]
                self.assertEqual(s.safe(mask), ref <= feed.BUDGET)
                self.assertEqual(Q(s.losses(mask)[0][0], s.scale), ref)
        a = feed.Stage(b, paths, 0)
        self.assertEqual(prepare.search(a, limit=0)["status"], "UNKNOWN")
        self.assertEqual(prepare.solve(b, paths)["status"], "ROUTE")
        self.assertEqual(prepare.search(a)["order"], [1, 0])

    def test_blocked(self):
        class Graph:
            order = (0, 1, 2)
            safe = staticmethod(lambda m: m in {0, 7})

        self.assertEqual(prepare.search(Graph())["status"], "STOP")
        Graph.safe = staticmethod(lambda m: m in {0, 1, 5, 7})
        self.assertEqual(prepare.search(Graph())["order"], [0, 2, 1])
        Graph.safe = staticmethod(lambda m: m in {0, 1, 2, 6, 7})
        self.assertEqual(prepare.search(Graph())["order"], [1, 2, 0])
        self.assertEqual(feed.resolve(["UNKNOWN", "STOP"]), "STOP")
        self.assertEqual(feed.ordered([Q(0), Q(1), Q(1)]), (1, 2))
        Graph.order = ()
        self.assertEqual(prepare.search(Graph())["order"], [])


if __name__ == "__main__":
    unittest.main()
